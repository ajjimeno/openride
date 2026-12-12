"""Route import (GPX / TCX), resampling, elevation smoothing and grade lookup.

A route is stored as JSON with points resampled every ``STEP_M`` metres:
``{"id", "name", "distance_m", "ascent_m", "loop", "points": [[lat, lon, ele, dist], ...],
   "ele_gpx": [...]|None, "ele_dem": [...]|None, "place": {"country", "region"}}``
(``place`` is added by :mod:`openride.places`).
``ele`` is the elevation actually used for riding (picked from GPX/DEM by
the ``elevation_source`` setting); ``ele_dem`` (if available) is what the 3D
renderer uses so the road sits exactly on the terrain mesh.
"""
from __future__ import annotations

import bisect
import json
import math
import os
import re
import uuid
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional, Sequence

from .geo import haversine

STEP_M = 10.0
GRADE_WINDOW_M = 60.0   # grade is measured over this distance (smooths DEM/GPS noise)
MAX_GRADE = 30.0


class RouteError(ValueError):
    pass


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def parse_track(data: bytes | str) -> tuple[str, list[tuple[float, float, Optional[float]]]]:
    """Parse GPX (trk/rte/wpt) or TCX into (name, [(lat, lon, ele|None), ...])."""
    if isinstance(data, (bytes, bytearray, memoryview)):  # aiohttp uploads are bytearray
        data = bytes(data).decode("utf-8", errors="replace")
    data = data.lstrip("﻿").strip()
    try:
        root = ET.fromstring(data)
    except ET.ParseError as e:
        raise RouteError(f"Not a valid GPX/TCX file: {e}") from None

    name = ""
    pts: list[tuple[float, float, Optional[float]]] = []
    kind = _local(root.tag).lower()

    if kind == "gpx":
        # Prefer track points, then route points, then waypoints.
        for wanted in ("trkpt", "rtept", "wpt"):
            for el in root.iter():
                if _local(el.tag) == wanted:
                    try:
                        lat = float(el.get("lat"))
                        lon = float(el.get("lon"))
                    except (TypeError, ValueError):
                        continue
                    ele = None
                    for ch in el:
                        if _local(ch.tag) == "ele" and ch.text:
                            try:
                                ele = float(ch.text)
                            except ValueError:
                                pass
                    pts.append((lat, lon, ele))
            if len(pts) >= 2:
                break
            pts = []
        for el in root.iter():
            if _local(el.tag) == "name" and el.text and el.text.strip():
                name = el.text.strip()
                break
    elif kind == "trainingcenterdatabase":
        for el in root.iter():
            if _local(el.tag) != "Trackpoint":
                continue
            lat = lon = ele = None
            for ch in el.iter():
                t = _local(ch.tag)
                if t == "LatitudeDegrees":
                    lat = float(ch.text)
                elif t == "LongitudeDegrees":
                    lon = float(ch.text)
                elif t == "AltitudeMeters":
                    ele = float(ch.text)
            if lat is not None and lon is not None:
                pts.append((lat, lon, ele))
        for el in root.iter():
            if _local(el.tag) in ("Name", "Id") and el.text and el.text.strip():
                name = el.text.strip()
                break
    else:
        raise RouteError(f"Unsupported file type <{kind}>; use GPX or TCX")

    if len(pts) < 2:
        raise RouteError("The file has fewer than two track points")
    return name, pts


def _cumulative(pts) -> list[float]:
    d = [0.0]
    for (a, b) in zip(pts, pts[1:]):
        d.append(d[-1] + haversine(a[0], a[1], b[0], b[1]))
    return d


def resample(pts, step: float = STEP_M):
    """Drop duplicate points and resample to a uniform spacing.

    Returns (lat[], lon[], ele[] (None entries allowed), dist[])."""
    clean = [pts[0]]
    for p in pts[1:]:
        if haversine(clean[-1][0], clean[-1][1], p[0], p[1]) > 0.5:
            clean.append(p)
    if len(clean) < 2:
        raise RouteError("Route is too short")
    cum = _cumulative(clean)
    total = cum[-1]
    n = max(2, int(total // step) + 1)
    targets = [min(total, i * step) for i in range(n)]
    if total - targets[-1] > 1.0:
        targets.append(total)

    has_ele = all(p[2] is not None for p in clean)
    lat, lon, ele = [], [], []
    j = 0
    for t in targets:
        while j < len(cum) - 2 and cum[j + 1] < t:
            j += 1
        seg = cum[j + 1] - cum[j]
        f = 0.0 if seg <= 0 else (t - cum[j]) / seg
        a, b = clean[j], clean[j + 1]
        lat.append(a[0] + (b[0] - a[0]) * f)
        lon.append(a[1] + (b[1] - a[1]) * f)
        ele.append(a[2] + (b[2] - a[2]) * f if has_ele else None)
    return lat, lon, (ele if has_ele else None), targets


def smooth(values: Sequence[float], window: int) -> list[float]:
    """Centered moving average (window in samples)."""
    n = len(values)
    if n == 0 or window <= 1:
        return list(values)
    half = window // 2
    pref = [0.0]
    for v in values:
        pref.append(pref[-1] + v)
    out = []
    for i in range(n):
        a, b = max(0, i - half), min(n, i + half + 1)
        out.append((pref[b] - pref[a]) / (b - a))
    return out


def gaussian(values: Sequence[float], sigma: float) -> list[float]:
    """Gaussian smoothing (sigma in samples), normalised at the ends."""
    n = len(values)
    if n == 0 or sigma <= 0:
        return list(values)
    r = int(3 * sigma)
    w = [math.exp(-0.5 * (k / sigma) ** 2) for k in range(-r, r + 1)]
    out = []
    for i in range(n):
        a = max(0, i - r)
        b = min(n, i + r + 1)
        acc = wsum = 0.0
        for j in range(a, b):
            wj = w[j - i + r]
            acc += wj * values[j]
            wsum += wj
        out.append(acc / wsum)
    return out


def median_filter(values: Sequence[float], window: int) -> list[float]:
    """Removes spikes, e.g. where the DEM sees the gully under a bridge or the
    slope above a road cut. Window in samples."""
    import statistics
    half = window // 2
    n = len(values)
    return [statistics.median(values[max(0, i - half):min(n, i + half + 1)]) for i in range(n)]


def ascent(ele: Sequence[float], threshold: float = 2.0) -> float:
    """Total climbing with a small hysteresis to ignore noise."""
    if not ele:
        return 0.0
    total, ref = 0.0, ele[0]
    for e in ele[1:]:
        if e > ref + threshold:
            total += e - ref
            ref = e
        elif e < ref:
            ref = e
    return total


ElevationSampler = Callable[[list[float], list[float]], Optional[list[float]]]


def build_route(data: bytes | str, name: str = "", elevation_source: str = "auto",
                dem_sampler: Optional[ElevationSampler] = None, fallback_name: str = "") -> dict:
    """Parse a GPX/TCX file into a stored route. ``name`` overrides the file's own
    name; ``fallback_name`` (e.g. the file name) is used when the file has none."""
    parsed_name, pts = parse_track(data)
    lat, lon, ele_gpx, dist = resample(pts)

    ele_dem = None
    if dem_sampler is not None:
        try:
            ele_dem = dem_sampler(lat, lon)
        except Exception:  # offline, tile server down... fall back to GPX
            ele_dem = None

    if ele_gpx is not None:
        ele_gpx = smooth(median_filter(ele_gpx, 5), 5)
    if ele_dem is not None:
        # A ~30 m DEM sampled along a mountain road is noisy (road cuts, bridges,
        # hairpins). A 300 m median then a sigma=200 m Gaussian gives realistic
        # gradients: checked against Falls Creek, Mt Hotham and Mt Buffalo.
        ele_dem = gaussian(median_filter(ele_dem, 31), 20)

    if elevation_source == "dem" and ele_dem is not None:
        ele = ele_dem
    elif elevation_source == "gpx" and ele_gpx is not None:
        ele = ele_gpx
    else:
        ele = ele_gpx if ele_gpx is not None else ele_dem
    if ele is None:
        ele = [0.0] * len(lat)

    loop = haversine(lat[0], lon[0], lat[-1], lon[-1]) < 60.0
    route = {
        "id": uuid.uuid4().hex[:10],
        "name": (name or parsed_name or fallback_name or "Untitled route").strip()[:120],
        "distance_m": round(dist[-1], 1),
        "ascent_m": round(ascent(ele), 1),
        "loop": loop,
        "has_gpx_elevation": ele_gpx is not None,
        "points": [[round(a, 7), round(b, 7), round(e, 2), round(d, 1)]
                   for a, b, e, d in zip(lat, lon, ele, dist)],
        "ele_dem": [round(e, 2) for e in ele_dem] if ele_dem is not None else None,
    }
    return route


# --------------------------------------------------------------------------
# Runtime lookup


@dataclass
class Position:
    lat: float
    lon: float
    ele: float
    grade: float       # percent
    heading: float     # degrees from north


def out_and_back(data: dict) -> dict:
    """The route followed by the same road back to the start: ride the climb, then the
    descent. Distances keep counting up after the turnaround."""
    pts = data["points"]
    if data.get("loop") or len(pts) < 2:
        return data
    length = pts[-1][3]
    back = [[p[0], p[1], p[2], round(2 * length - p[3], 1)] for p in reversed(pts[:-1])]
    out = dict(data)
    out.update(points=[list(p) for p in pts] + back, distance_m=2 * length, turnaround_m=length,
               name=f"{data['name']} (out and back)", out_and_back=True)
    return out


class Route:
    """Fast distance-based lookup over a stored route."""

    def __init__(self, data: dict):
        self.data = data
        self.id = data["id"]
        self.name = data["name"]
        pts = data["points"]
        self.lat = [p[0] for p in pts]
        self.lon = [p[1] for p in pts]
        self.ele = [p[2] for p in pts]
        self.dist = [p[3] for p in pts]
        self.length = self.dist[-1]
        self.loop = bool(data.get("loop"))
        self.grade = self._grades()

    def _grades(self) -> list[float]:
        n = len(self.dist)
        g = []
        for i in range(n):
            a = bisect.bisect_left(self.dist, self.dist[i] - GRADE_WINDOW_M / 2)
            b = min(n - 1, bisect.bisect_right(self.dist, self.dist[i] + GRADE_WINDOW_M / 2) - 1)
            a = min(a, i)
            b = max(b, i)
            run = self.dist[b] - self.dist[a]
            gr = 0.0 if run <= 0 else (self.ele[b] - self.ele[a]) / run * 100.0
            g.append(max(-MAX_GRADE, min(MAX_GRADE, gr)))
        return g

    def at(self, d: float) -> Position:
        if self.loop and self.length > 0:
            d = d % self.length
        d = max(0.0, min(self.length, d))
        i = max(0, min(len(self.dist) - 2, bisect.bisect_right(self.dist, d) - 1))
        seg = self.dist[i + 1] - self.dist[i]
        f = 0.0 if seg <= 0 else (d - self.dist[i]) / seg

        def lerp(arr):
            return arr[i] + (arr[i + 1] - arr[i]) * f

        lat, lon = lerp(self.lat), lerp(self.lon)
        dy = self.lat[i + 1] - self.lat[i]
        dx = (self.lon[i + 1] - self.lon[i]) * math.cos(math.radians(lat))
        heading = (math.degrees(math.atan2(dx, dy)) + 360.0) % 360.0
        return Position(lat, lon, lerp(self.ele), lerp(self.grade), heading)


# --------------------------------------------------------------------------
# Storage


_ID_RE = re.compile(r"^[a-f0-9]{6,32}$")


class RouteStore:
    def __init__(self, directory: Path):
        self.dir = directory

    def _path(self, rid: str) -> Path:
        if not _ID_RE.match(rid):
            raise KeyError(rid)
        return self.dir / f"{rid}.json"

    def save(self, route: dict, keep_time: bool = False) -> None:
        """``keep_time`` keeps the file's date, so a route updated in place stays where it
        was in the list (newest first)."""
        p = self._path(route["id"])
        st = p.stat() if keep_time and p.exists() else None
        p.write_text(json.dumps(route, separators=(",", ":")))
        if st:
            os.utime(p, (st.st_atime, st.st_mtime))

    def get(self, rid: str) -> dict:
        p = self._path(rid)
        if not p.exists():
            raise KeyError(rid)
        return json.loads(p.read_text())

    def delete(self, rid: str) -> None:
        p = self._path(rid)
        if p.exists():
            p.unlink()

    def list(self) -> list[dict]:
        out = []
        for p in sorted(self.dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
            try:
                r = json.loads(p.read_text())
            except ValueError:
                continue
            pts = r["points"]
            step = max(1, len(pts) // 150)  # small preview for list thumbnails
            place = r.get("place") if isinstance(r.get("place"), dict) else None
            out.append({
                "id": r["id"], "name": r["name"], "distance_m": r["distance_m"],
                "ascent_m": r["ascent_m"], "loop": r.get("loop", False),
                "start": pts[0][:2],
                "country": (place or {}).get("country", ""), "region": (place or {}).get("region", ""),
                "located": place is not None,
                "preview": [[p[0], p[1], p[2]] for p in pts[::step]],
            })
        return out
