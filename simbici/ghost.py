"""Ghost rider: replay an earlier ride on the same route and race it.

A ghost is the (elapsed time, distance) track of a saved activity. During a ride the session
asks it where the ghost is now, and how far ahead or behind you are in seconds: the time the
ghost needed to reach your current distance, compared with your own elapsed time.

A route imported from a recorded ride (a GPX, TCX or FIT file with times: someone's outdoor
ride, a pro's stage) keeps that ride as an *imported ghost*: ``route["ghosts"]``, one entry
``{"name", "date", "t": [seconds at each route point]}``. It is raced without its stops
(moving time, like Strava's) or, as a second choice, with them. Ghost ids: an activity id
(``20240714-100203``) for your own rides, ``imported`` / ``imported-stops`` for that one.
"""
from __future__ import annotations

import bisect
import json
import re
import time
from pathlib import Path
from typing import Optional


class Ghost:
    def __init__(self, track: list[tuple[float, float]], label: str = "", activity_id: str = ""):
        # keep distance non-decreasing (GPS-free sim data already is; be safe with old files)
        t_out, d_out, best = [0.0], [0.0], 0.0
        for t, d in sorted(track):
            if t <= t_out[-1]:
                continue
            best = max(best, d)
            t_out.append(t); d_out.append(best)
        self.t, self.d = t_out, d_out
        self.label = label
        self.activity_id = activity_id

    @property
    def finish_time(self) -> float:
        return self.t[-1]

    @property
    def length(self) -> float:
        return self.d[-1]

    def distance_at(self, elapsed: float) -> float:
        """Where the ghost was after `elapsed` seconds."""
        t, d = self.t, self.d
        if elapsed <= 0:
            return 0.0
        if elapsed >= t[-1]:
            return d[-1]
        i = bisect.bisect_right(t, elapsed)
        f = (elapsed - t[i - 1]) / (t[i] - t[i - 1])
        return d[i - 1] + (d[i] - d[i - 1]) * f

    def time_at(self, distance: float) -> Optional[float]:
        """When the ghost reached `distance`, or None if it never got that far."""
        t, d = self.t, self.d
        if distance > d[-1]:
            return None
        if distance <= 0:
            return 0.0
        i = bisect.bisect_left(d, distance)
        if d[i] == d[i - 1]:
            return t[i]
        f = (distance - d[i - 1]) / (d[i] - d[i - 1])
        return t[i - 1] + (t[i] - t[i - 1]) * f

    def gap(self, elapsed: float, distance: float) -> Optional[float]:
        """Seconds you are behind the ghost (negative: ahead). None once you pass where the
        ghost's ride ended."""
        tg = self.time_at(distance)
        return None if tg is None else elapsed - tg

    def state(self, elapsed: float, distance: float) -> dict:
        gap = self.gap(elapsed, distance)
        return {"distance": round(self.distance_at(elapsed), 1),
                "gap_s": None if gap is None else round(gap, 1),
                "label": self.label, "activity_id": self.activity_id}

    def paced(self, pct: float) -> "Ghost":
        """The same ride at ``pct`` % of its speed (80: every split takes 1/0.8 as long)."""
        f = max(0.3, min(2.0, float(pct) / 100.0))
        if f == 1.0:
            return self
        g = Ghost([], f"{self.label} at {f * 100:.0f}%", self.activity_id)
        g.t, g.d = [t / f for t in self.t], list(self.d)
        return g

    @classmethod
    def from_activity(cls, doc: dict) -> "Ghost":
        s = doc.get("summary", {})
        track = [(x["el"], x["dist"]) for x in doc.get("samples", []) if "el" in x and "dist" in x]
        return cls(track, label=_label(s), activity_id=s.get("id", ""))


def _label(s: dict, elapsed: Optional[float] = None) -> str:
    sec = round(s.get("elapsed_s", 0) if elapsed is None else elapsed)
    h, m, x = sec // 3600, sec // 60 % 60, sec % 60
    t = f"{h}:{m:02d}:{x:02d}" if h else f"{m}:{x:02d}"
    aid = s.get("id", "")
    day = f"{aid[6:8]}/{aid[4:6]}/{aid[:4]}" if len(aid) >= 8 else ""
    return f"{t} on {day}".strip()


def is_out_and_back(summary: dict) -> bool:
    return bool(summary.get("out_and_back")) or str(summary.get("route_name", "")).endswith(" (out and back)")


def candidates(activities_dir: Path, route_id: str, out_and_back: bool, route_length: float) -> list[dict]:
    """Earlier rides on this route (same direction/variant). Rides that reached the end come
    first, fastest first; then unfinished ones, furthest first. A ride that went further (more
    laps or repeats than this one) is timed, and labelled, at this ride's end."""
    out = []
    for p in activities_dir.glob("*.json"):
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
            s = doc["summary"]
        except (ValueError, KeyError, OSError, TypeError):
            continue
        if s.get("route_id") != route_id or is_out_and_back(s) != out_and_back or s.get("turned_at_m"):
            continue
        slack = max(50.0, route_length * 0.005)
        done = s.get("distance_m", 0) >= route_length - slack
        elapsed = s.get("elapsed_s", 0)
        if done and s.get("distance_m", 0) > route_length + slack:
            try:
                t = Ghost.from_activity(doc).time_at(route_length)
            except (KeyError, TypeError, ValueError):
                t = None
            if t is not None:
                elapsed = t
        out.append({"id": s["id"], "label": _label(s, elapsed), "elapsed_s": round(elapsed, 1),
                    "distance_m": s.get("distance_m", 0), "finished": done})
    out.sort(key=lambda c: (not c["finished"], c["elapsed_s"] if c["finished"] else -c["distance_m"]))
    return out


def load(activities_dir: Path, activity_id: str) -> Optional[Ghost]:
    p = activities_dir / f"{activity_id}.json"
    try:
        return Ghost.from_activity(json.loads(p.read_text(encoding="utf-8")))
    except (ValueError, KeyError, OSError):
        return None


# ------------------------------------------------------------- imported rides --
IMPORTED = "imported"
IMPORTED_STOPS = "imported-stops"
ACTIVITY_ID = re.compile(r"^[0-9]{8}-[0-9]{6}$")
STOP_SPEED = 1.0          # m/s: slower than this between two route points counts as stopped
MIN_STOPS_S = 30.0        # offer "with stops" when the ride stood still at least this long
MIN_RIDE_S = 60.0


def from_import(times: list, raw_d: list, route_d: list, name: str) -> Optional[dict]:
    """The ``route["ghosts"]`` entry for a file's recorded ride, or None when the file has
    no usable times (a planned route, a hand-drawn track, scrambled or missing times).
    ``raw_d``: how far along the route each file point is (route.raw_distances), so the
    ghost's distance is the route's own; ``route_d``: the route's point distances."""
    pairs = [(t, d) for t, d in zip(times, raw_d) if t is not None]
    if len(pairs) < 2 or len(pairs) * 3 < len(times) * 2:
        return None
    back = sum(1 for a, b in zip(pairs, pairs[1:]) if b[0] < a[0])
    if back > len(pairs) * 0.02:           # laps of several rides merged, or junk times
        return None
    t0 = pairs[0][0]
    g = Ghost([(t - t0, d) for t, d in pairs])
    if g.finish_time < MIN_RIDE_S or g.length < route_d[-1] * 0.9:
        return None
    t = [g.time_at(min(d, g.length)) or 0.0 for d in route_d]
    return {"name": str(name)[:120], "date": time.strftime("%Y-%m-%d", time.gmtime(t0)),
            "t": [round(x, 1) for x in t]}


def _moving(t: list[float], d: list[float]) -> list[float]:
    """Times with the stops taken out: a step between two route points slower than
    STOP_SPEED takes no time."""
    out = [0.0]
    for i in range(1, len(t)):
        dt, dd = t[i] - t[i - 1], d[i] - d[i - 1]
        out.append(out[-1] + (0.0 if dt > 0 and dd / dt < STOP_SPEED else max(0.0, dt)))
    return out


def _clock(sec: float) -> str:
    sec = round(sec)
    h, m, x = sec // 3600, sec // 60 % 60, sec % 60
    return f"{h}:{m:02d}:{x:02d}" if h else f"{m}:{x:02d}"


def imported(route: dict, ref: str) -> Optional[Ghost]:
    """The route's imported ghost: ``imported`` (moving time) or ``imported-stops``."""
    gs = route.get("ghosts")
    if ref not in (IMPORTED, IMPORTED_STOPS) or not isinstance(gs, list) or not gs or not isinstance(gs[0], dict):
        return None
    g, pts = gs[0], route.get("points") or []
    try:
        t = [float(x) for x in g["t"]]
        d = [float(p[3]) for p in pts]
    except (KeyError, TypeError, ValueError, IndexError):
        return None
    if len(t) != len(d) or len(t) < 2:
        return None
    if ref == IMPORTED:
        t = _moving(t, d)
    out = Ghost(list(zip(t, d)), activity_id=ref)
    out.label = f"{g.get('name') or 'Imported ride'} {_clock(out.finish_time)}"
    return out


def imported_candidates(route: dict) -> list[dict]:
    """The imported ghost as /api/ghosts lists it: moving time, then with stops if it stopped."""
    out = []
    for ref in (IMPORTED, IMPORTED_STOPS):
        g = imported(route, ref)
        if g is None:
            continue
        if ref == IMPORTED_STOPS and out and g.finish_time - out[0]["elapsed_s"] < MIN_STOPS_S:
            continue
        meta = route["ghosts"][0]
        out.append({"id": ref, "imported": True, "stops": ref == IMPORTED_STOPS,
                    "name": str(meta.get("name") or ""), "date": str(meta.get("date") or ""),
                    "label": _clock(g.finish_time), "elapsed_s": round(g.finish_time, 1),
                    "distance_m": round(g.length, 1), "finished": True})
    return out


def find(activities_dir: Path, route: dict, ref: str, out_and_back: bool = False,
         length: Optional[float] = None) -> Optional[Ghost]:
    """A ghost by its id: ``best`` (your fastest ride on this route), an activity id, or the
    route's imported ride. None when there is no such ghost."""
    ref = str(ref or "")
    if ref == "best":
        rl = length if length is not None else (route.get("points") or [[0, 0, 0, 0]])[-1][3]
        c = candidates(activities_dir, route.get("id", ""), out_and_back, rl)
        ref = c[0]["id"] if c else ""
    if ACTIVITY_ID.match(ref):
        return load(activities_dir, ref)
    if not out_and_back:
        return imported(route, ref)
    return None
