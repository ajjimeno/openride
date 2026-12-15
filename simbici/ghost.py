"""Ghost rider: replay an earlier ride on the same route and race it.

A ghost is the (elapsed time, distance) track of a saved activity. During a ride the session
asks it where the ghost is now, and how far ahead or behind you are in seconds: the time the
ghost needed to reach your current distance, compared with your own elapsed time.
"""
from __future__ import annotations

import bisect
import json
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
        if s.get("route_id") != route_id or is_out_and_back(s) != out_and_back:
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
