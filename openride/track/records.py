"""Personal bests on the track, from the saved rides.

A track ride is saved like any other ride (session.py), with ``summary.activity_type`` set to
"track" and the result in ``summary.track``: the event key (``kilo``, ``f200``, ``hour-60``...),
the time or distance, the splits and a trace of the effort (seconds, metres) that the next
ride's live comparison and ghost use. A bunch race keeps its result in ``summary.track.race``
(bunch.py Bunch.result): your place of how many, and everyone's; race_stats counts them.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

MARK = '"activity_type":"track"'      # cheap test before parsing a whole ride


def _results(activities_dir: Path, exclude: str = ""):
    for p in activities_dir.glob("*.json"):
        if p.stem == exclude:
            continue
        try:
            text = p.read_text(encoding="utf-8")
            if MARK not in text:
                continue
            s = json.loads(text)["summary"]
        except (OSError, ValueError, KeyError, TypeError):
            continue
        tr = s.get("track") if isinstance(s, dict) else None
        if not isinstance(tr, dict) or not isinstance(tr.get("result"), dict) or not tr.get("key"):
            continue
        yield s, tr


def better(key: str, a: dict, b: Optional[dict]) -> bool:
    """Is result `a` better than `b` (None: no best yet)? The hour by distance, the rest by time."""
    if b is None:
        return True
    if key.startswith("hour"):
        return a["distance_m"] > b["distance_m"]
    return a["time_s"] < b["time_s"]


def personal_bests(activities_dir: Path, exclude: str = "", with_trace: bool = False) -> dict:
    """{event key: best result} with the activity id and date; `exclude` leaves out one ride
    (the one just saved, to say whether it beat the earlier best)."""
    best: dict[str, dict] = {}
    for s, tr in _results(activities_dir, exclude):
        key, r = tr["key"], tr["result"]
        try:
            if not better(key, r, best.get(key)):
                continue
        except (KeyError, TypeError):
            continue
        best[key] = {"time_s": r.get("time_s"), "distance_m": r.get("distance_m"), "avg_kmh": r.get("avg_kmh"),
                     "activity_id": s.get("id"), "start": s.get("start"),
                     "gear": tr.get("gear"), "splits": r.get("splits") or [],
                     **({"trace": r.get("trace") or []} if with_trace else {})}
    return best


def best_for(activities_dir: Path, key: str) -> Optional[dict]:
    """The best result for one event key, with its trace (for the live comparison)."""
    return personal_bests(activities_dir, with_trace=True).get(key)


def race_stats(activities_dir: Path) -> dict:
    """{race kind: {"races", "wins", "podiums", "best" (place), "last" (date)}} from the saved
    bunch races (an abandoned race counts as raced, not placed)."""
    out: dict[str, dict] = {}
    for p in activities_dir.glob("*.json"):
        try:
            text = p.read_text(encoding="utf-8")
            if MARK not in text:
                continue
            s = json.loads(text)["summary"]
        except (OSError, ValueError, KeyError, TypeError):
            continue
        tr = s.get("track") if isinstance(s, dict) else None
        race = tr.get("race") if isinstance(tr, dict) else None
        if not isinstance(race, dict) or not isinstance(race.get("kind"), str):
            continue
        st = out.setdefault(race["kind"], {"races": 0, "wins": 0, "podiums": 0, "best": None, "last": None})
        st["races"] += 1
        place = race.get("place")
        if race.get("status") in ("fin", "out", "rel") and isinstance(place, int):
            st["wins"] += place == 1
            st["podiums"] += place <= 3
            st["best"] = place if st["best"] is None else min(st["best"], place)
        start = s.get("start")
        if isinstance(start, (int, float)) and (st["last"] is None or start > st["last"]):
            st["last"] = start
    return out
