"""What lies along a route, from OpenStreetMap: buildings, the road itself (width, bridges,
surface) and guardrails.

Fetched once per route from an Overpass API server and cached; everything is expressed
relative to the route (distance along it, side of the road) so the 3D view and the ride
physics can use it directly. Where the terrain drops away steeply beside the road, a
guardrail is added even when OpenStreetMap has none mapped (mountain roads have them).
"""
from __future__ import annotations

import json
import logging
import math
import re
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable, Optional

log = logging.getLogger("openride.osm")

OVERPASS = [
    "https://overpass-api.de/api/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
]
USER_AGENT = "openride/0.1 (open-source indoor cycling; route scenery)"
VERSION = 1                 # bump when the cached format changes
BUILDING_RADIUS = 250       # m either side of the route
MAX_BUILDINGS = 12000
RETRY_FAILED_S = 600        # after a failed download, try again this much later

# metres per degree of latitude
M_LAT = 111_320.0


# ----------------------------------------------------------- local frame --
class Frame:
    """Flat metres around the route's start: plenty accurate over a ride."""

    def __init__(self, lat0: float, lon0: float):
        self.lat0, self.lon0 = lat0, lon0
        self.kx = M_LAT * math.cos(math.radians(lat0))

    def xy(self, lat: float, lon: float) -> tuple[float, float]:
        return (lon - self.lon0) * self.kx, (lat - self.lat0) * M_LAT


class RouteIndex:
    """Nearest point on the route polyline: (distance along, signed lateral offset, segment)."""

    CELL = 50.0

    def __init__(self, points: list, frame: Frame):
        self.f = frame
        self.p = [frame.xy(p[0], p[1]) for p in points]
        self.d = [p[3] for p in points]
        self.grid: dict[tuple[int, int], list[int]] = {}
        for i in range(len(self.p) - 1):
            (ax, ay), (bx, by) = self.p[i], self.p[i + 1]
            for cx in range(int(math.floor(min(ax, bx) / self.CELL)), int(math.floor(max(ax, bx) / self.CELL)) + 1):
                for cy in range(int(math.floor(min(ay, by) / self.CELL)), int(math.floor(max(ay, by) / self.CELL)) + 1):
                    self.grid.setdefault((cx, cy), []).append(i)

    def nearest(self, x: float, y: float, max_d: float) -> Optional[tuple[float, float, int]]:
        r = int(math.ceil(max_d / self.CELL))
        cx, cy = int(math.floor(x / self.CELL)), int(math.floor(y / self.CELL))
        best, best_d = None, max_d
        seen = set()
        for a in range(-r, r + 1):
            for b in range(-r, r + 1):
                for i in self.grid.get((cx + a, cy + b), ()):
                    if i in seen:
                        continue
                    seen.add(i)
                    (ax, ay), (bx, by) = self.p[i], self.p[i + 1]
                    dx, dy = bx - ax, by - ay
                    L = dx * dx + dy * dy
                    t = 0.0 if L == 0 else max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / L))
                    px, py = ax + dx * t, ay + dy * t
                    dist = math.hypot(x - px, y - py)
                    if dist < best_d:
                        side = dx * (y - ay) - dy * (x - ax)          # > 0: left of the direction of travel
                        best_d = dist
                        best = (self.d[i] + (self.d[i + 1] - self.d[i]) * t, math.copysign(dist, side), i)
        return best

    def heading(self, i: int) -> tuple[float, float]:
        (ax, ay), (bx, by) = self.p[i], self.p[min(i + 1, len(self.p) - 1)]
        L = math.hypot(bx - ax, by - ay) or 1.0
        return (bx - ax) / L, (by - ay) / L


# -------------------------------------------------------------- download --
def _corridor(points: list, step: float = 120.0) -> list[tuple[float, float]]:
    out, last = [], -1e9
    for p in points:
        if p[3] - last >= step:
            out.append((p[0], p[1]))
            last = p[3]
    out.append((points[-1][0], points[-1][1]))
    return out


def query_text(points: list) -> str:
    poly = ",".join(f"{lat:.6f},{lon:.6f}" for lat, lon in _corridor(points))
    return (f"[out:json][timeout:120];("
            f"way[building](around:{BUILDING_RADIUS},{poly});"
            f"way[barrier=guard_rail](around:30,{poly});"
            f"way[highway](around:20,{poly});"
            f");out tags geom;")


def overpass(q: str, urls: list[str] = OVERPASS) -> dict:
    data = urllib.parse.urlencode({"data": q}).encode()
    err: Exception = RuntimeError("no Overpass server")
    for url in urls:
        try:
            req = urllib.request.Request(url, data=data, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=150) as r:
                body = r.read()
            return json.loads(body)
        except Exception as e:     # busy, down, or an HTML error page: try the next mirror
            log.info("overpass %s failed: %s", url, e)
            err = e
    raise err


# ------------------------------------------------------------- buildings --
_SMALL = {"garage", "garages", "shed", "hut", "cabin", "roof", "carport", "kiosk", "toilets", "shelter"}
_HOUSE = {"house", "detached", "semidetached_house", "terrace", "residential", "bungalow", "farm", "yes"}
_DEFAULT_H = {"apartments": 12.0, "church": 14.0, "cathedral": 20.0, "chapel": 7.0, "commercial": 8.0,
              "retail": 7.0, "industrial": 8.0, "warehouse": 8.0, "school": 9.0, "hotel": 12.0, "hospital": 14.0,
              "barn": 7.0, "farm_auxiliary": 5.0, "bungalow": 4.5, "office": 12.0, "civic": 9.0,
              "public": 9.0, "train_station": 8.0, "stable": 5.0, "greenhouse": 3.5, "service": 3.5}
_COLOUR = re.compile(r"^(#[0-9a-fA-F]{3}|#[0-9a-fA-F]{6}|[a-z]{3,20})$")


def _num(v) -> Optional[float]:
    m = re.match(r"^\s*([0-9]+(?:\.[0-9]+)?)", str(v or ""))
    return float(m.group(1)) if m else None


def building_height(tags: dict) -> tuple[float, str]:
    """(wall height in m, roof: 'flat' | 'pitched')."""
    kind = tags.get("building", "yes")
    h = _num(tags.get("height"))
    lv = _num(tags.get("building:levels"))
    roof = tags.get("roof:shape", "")
    if h is None:
        if lv is not None:
            h = lv * 3.0 + 0.6
        elif kind in _SMALL:
            h = 2.8
        else:
            h = _DEFAULT_H.get(kind, 5.5)
    elif roof not in ("", "flat"):
        h *= 0.78        # a tagged height includes the roof: walls are lower
    pitched = roof in ("gabled", "hipped", "pyramidal", "half-hipped", "gambrel", "mansard") or \
        (roof == "" and kind in _HOUSE | {"church", "chapel", "barn", "farm_auxiliary", "stable"} and h < 10)
    return round(min(150.0, max(2.5, h)), 1), "pitched" if pitched else "flat"


def _colour(tags: dict, key: str) -> Optional[str]:
    c = str(tags.get(key, "")).strip().lower()
    return c if _COLOUR.match(c) else None


# ----------------------------------------------------------------- roads --
_ROAD_W = {"motorway": 7.5, "trunk": 7.5, "primary": 7.0, "secondary": 6.6, "tertiary": 6.2,
           "unclassified": 5.4, "residential": 5.6, "living_street": 4.5, "service": 3.8, "track": 3.2,
           "cycleway": 2.8, "path": 2.2, "road": 6.0}
_GRAVEL = {"gravel", "fine_gravel", "compacted", "unpaved", "dirt", "ground", "earth", "pebblestone", "rock", "mud", "sand", "grass"}
_COBBLES = {"cobblestone", "sett", "unhewn_cobblestone", "paving_stones", "grass_paver"}


def road_width(tags: dict) -> float:
    w = _num(tags.get("width")) or _num(tags.get("est_width"))
    if w is None:
        lanes = _num(tags.get("lanes"))
        base = _ROAD_W.get(tags.get("highway", ""), 0)
        w = lanes * 3.1 + 0.4 if lanes else base or 6.0
        if tags.get("oneway") == "yes" and not lanes:
            w *= 0.65
    return max(2.4, min(10.0, w))


def surface_of(tags: dict) -> str:
    s = tags.get("surface", "")
    if s in _GRAVEL or (tags.get("highway") == "track" and s == ""):
        return "gravel"
    if s in _COBBLES:
        return "cobbles"
    return "paved"


def _ranges(values: list, d: list, min_len: float = 0.0) -> list:
    """Per-point values -> [[d0, d1, value], ...] for runs of equal value."""
    out = []
    i = 0
    while i < len(values):
        j = i
        while j + 1 < len(values) and values[j + 1] == values[i]:
            j += 1
        if values[i] is not None and d[j] - d[i] >= min_len:
            out.append([round(d[i], 1), round(d[j], 1), values[i]])
        i = j + 1
    return out


# ------------------------------------------------------------- assemble --
def build(route: dict, osm: dict, dem: Optional[Callable] = None) -> dict:
    """Turn raw Overpass data into route-relative scenery."""
    pts = route["points"]
    frame = Frame(pts[0][0], pts[0][1])
    idx = RouteIndex(pts, frame)
    d = [p[3] for p in pts]
    n = len(pts)
    ways = [e for e in osm.get("elements", []) if e.get("type") == "way" and e.get("geometry")]

    # --- the road under the route: nearest well-aligned highway segment at each point
    roads = []
    for w in ways:
        t = w.get("tags", {})
        if "highway" in t and t["highway"] not in ("footway", "steps", "pedestrian", "bridleway", "corridor", "proposed", "construction"):
            roads.append((t, [frame.xy(g["lat"], g["lon"]) for g in w["geometry"]]))
    grid: dict[tuple[int, int], list] = {}
    for ri, (_, xy) in enumerate(roads):
        for k in range(len(xy) - 1):
            (ax, ay), (bx, by) = xy[k], xy[k + 1]
            steps = max(1, int(math.hypot(bx - ax, by - ay) // 20))   # every cell the segment crosses
            cells = {(int((ax + (bx - ax) * f / steps) // 40), int((ay + (by - ay) * f / steps) // 40)) for f in range(steps + 1)}
            for c in cells:
                grid.setdefault(c, []).append((ri, k))
    width, bridge, surface = [None] * n, [None] * n, [None] * n
    for i in range(n):
        x, y = idx.p[i]
        hx, hy = idx.heading(min(i, n - 2))
        best, bd = None, 14.0
        cx, cy = int(x // 40), int(y // 40)
        for a in (-1, 0, 1):
            for b in (-1, 0, 1):
                for ri, k in grid.get((cx + a, cy + b), ()):
                    (ax, ay), (bx, by) = roads[ri][1][k], roads[ri][1][k + 1]
                    dx, dy = bx - ax, by - ay
                    L = math.hypot(dx, dy)
                    if L < 0.5 or abs((dx * hx + dy * hy) / L) < 0.8:    # must run along the route
                        continue
                    tt = max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / (L * L)))
                    dist = math.hypot(x - ax - dx * tt, y - ay - dy * tt)
                    if dist < bd:
                        bd, best = dist, ri
        if best is not None:
            t = roads[best][0]
            width[i] = round(road_width(t) * 2) / 2          # half-metre steps keep the ranges few
            bridge[i] = True if t.get("bridge", "no") not in ("no", "") else None
            surface[i] = surface_of(t)
    # fill short gaps (junctions, mapping seams) from the neighbours
    for arr in (width, surface):
        last = None
        for i in range(n):
            if arr[i] is None:
                arr[i] = last
            else:
                last = arr[i]
    bridges = [[a, b] for a, b, _ in _ranges(bridge, d, min_len=8)]

    # --- buildings: footprints in route-relative metres, ground height from the terrain
    blds = []
    for w in ways:
        t = w.get("tags", {})
        if "building" not in t or t.get("building") in ("no", "construction", "ruins"):
            continue
        g = w["geometry"]
        if len(g) < 4:
            continue
        ring = [[round(gg["lat"], 7), round(gg["lon"], 7)] for gg in g[:-1]] if g[0] == g[-1] else \
            [[round(gg["lat"], 7), round(gg["lon"], 7)] for gg in g]
        xy = [frame.xy(a, b) for a, b in ring]
        near = None
        for x, y in xy:
            r = idx.nearest(x, y, BUILDING_RADIUS + 50)
            if r and (near is None or abs(r[1]) < abs(near[1])):
                near = r
        if near is None:
            continue
        h, roof = building_height(t)
        b = {"p": ring, "h": h, "r": roof, "k": t.get("building", "yes"), "_n": abs(near[1])}
        for key, out in (("building:colour", "wc"), ("roof:colour", "rc")):
            c = _colour(t, key)
            if c:
                b[out] = c
        blds.append(b)
    blds.sort(key=lambda b: b["_n"])
    blds = blds[:MAX_BUILDINGS]
    if dem is not None and blds:
        lats = [b["p"][k % len(b["p"])][0] for b in blds for k in range(0, len(b["p"]), max(1, len(b["p"]) // 4))]
        lons = [b["p"][k % len(b["p"])][1] for b in blds for k in range(0, len(b["p"]), max(1, len(b["p"]) // 4))]
        try:
            hs = dem(lats, lons)
        except Exception:
            hs = None
        if hs:
            j = 0
            for b in blds:
                m = len(range(0, len(b["p"]), max(1, len(b["p"]) // 4)))
                b["g"] = round(min(hs[j:j + m]), 1)
                j += m
    for b in blds:
        del b["_n"]

    # --- guardrails: mapped ones, plus the drop side of steep mountainsides
    rails = []
    for w in ways:
        t = w.get("tags", {})
        if t.get("barrier") != "guard_rail":
            continue
        proj = [idx.nearest(*frame.xy(g["lat"], g["lon"]), 30.0) for g in w["geometry"]]
        proj = [p for p in proj if p]
        if len(proj) >= 2:
            side = 1 if sum(p[1] for p in proj) > 0 else -1
            a, b = min(p[0] for p in proj), max(p[0] for p in proj)
            if b - a > 5:
                rails.append([round(a, 1), round(b, 1), side])
    if dem is not None:
        rails += steep_side_rails(pts, idx, dem, rails)
    rails.sort()

    return {
        "version": VERSION,
        "width": _ranges(width, d, min_len=0),
        "bridges": bridges,
        "surface": [r for r in _ranges(surface, d) if r[2] != "paved"],
        "rails": rails,
        "buildings": blds,
    }


def steep_side_rails(pts: list, idx: RouteIndex, dem: Callable, mapped: list) -> list:
    """Where the ground beside the road falls away steeply (a mountainside), put a rail
    on that side, as on real mountain roads."""
    step = 3                      # every 30 m
    sample = list(range(0, len(pts) - 1, step))
    lats, lons = [], []
    for i in sample:
        hx, hy = idx.heading(i)
        nx, ny = -hy, hx          # left
        for off in (10.0, -10.0):
            lats.append(pts[i][0] + ny * off / M_LAT)
            lons.append(pts[i][1] + nx * off / idx.f.kx)
    try:
        hs = dem(lats, lons)
    except Exception:
        return []
    if not hs:
        return []
    side_at = []
    for k, i in enumerate(sample):
        road = pts[i][2]
        left, right = hs[2 * k] - road, hs[2 * k + 1] - road
        # a drop of 4 m within 10 m of the centreline (40%), with the other side not lower
        s = None
        if left < -4 and left < right - 2:
            s = 1
        elif right < -4 and right < left - 2:
            s = -1
        side_at.append(s)
    out = []
    i = 0
    while i < len(sample):
        s = side_at[i]
        if s is None:
            i += 1
            continue
        j = i
        while j + 1 < len(sample) and side_at[j + 1] == s:
            j += 1
        a, b = pts[sample[i]][3] - 10, pts[min(len(pts) - 1, sample[j] + step)][3]
        if b - a >= 40 and not any(m[2] == s and m[0] < b and m[1] > a for m in mapped):
            out.append([round(max(0.0, a), 1), round(b, 1), s])
        i = j + 1
    return out


# ----------------------------------------------------------------- cache --
_failed: dict[str, float] = {}


def cache_path(cache_dir: Path, rid: str) -> Path:
    return cache_dir / "osm" / f"{rid}.json"


def load(cache_dir: Path, rid: str) -> Optional[dict]:
    p = cache_path(cache_dir, rid)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if data.get("version") == VERSION else None
    except (OSError, ValueError):
        return None


def fetch(route: dict, cache_dir: Path, dem: Optional[Callable] = None,
          urls: list[str] = OVERPASS) -> Optional[dict]:
    """Cached scenery for a route, downloading it the first time (blocking: run in a thread)."""
    rid = route["id"]
    got = load(cache_dir, rid)
    if got is not None:
        return got
    if time.time() - _failed.get(rid, 0) < RETRY_FAILED_S:
        return None
    try:
        raw = overpass(query_text(route["points"]), urls)
        data = build(route, raw, dem)
    except Exception as e:
        log.warning("no OpenStreetMap scenery for %s: %s", route.get("name", rid), e)
        _failed[rid] = time.time()
        return None
    p = cache_path(cache_dir, rid)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
    log.info("scenery for %s: %d buildings, %d rails, %d bridges", route.get("name", rid),
             len(data["buildings"]), len(data["rails"]), len(data["bridges"]))
    return data


def surface_at(scenery: Optional[dict], d: float) -> str:
    if not scenery:
        return "paved"
    for a, b, s in scenery.get("surface", ()):
        if a <= d <= b:
            return s
    return "paved"
