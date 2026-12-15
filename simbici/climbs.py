"""The famous-climb library: a curated list bundled with openride (climbs.json).

Each climb has a name, where it starts (``from``), country and region, the start and
summit as [lat, lon] (``via`` points pick the right road where there are several), and
its published length and height gain. Only those few points are stored: the road itself
is routed on demand by the routing service when a rider adds the climb (and cached), then
imported exactly like a GPX file. ``scripts/check_climbs.py`` checks every entry against
the road: the routed length must be within 15 % of the published one.
"""
from __future__ import annotations

import functools
import json
import re
from pathlib import Path

DATA = Path(__file__).with_name("climbs.json")
ID = re.compile(r"^[a-z0-9][a-z0-9-]{1,48}$")
FIELDS = ("id", "name", "from", "country", "region", "start", "end", "length_km", "gain_m")


@functools.lru_cache(maxsize=1)
def _load() -> tuple:
    return tuple(json.loads(DATA.read_text(encoding="utf-8")))


def load() -> list[dict]:
    return [dict(c) for c in _load()]


def get(cid: str) -> dict:
    for c in _load():
        if c["id"] == cid:
            return dict(c)
    raise KeyError(cid)


def waypoints(c: dict) -> list[list[float]]:
    return [c["start"], *c.get("via", []), c["end"]]


def avg_grade(c: dict) -> float:
    return round(c["gain_m"] / (c["length_km"] * 10), 1)


def public(c: dict) -> dict:
    """What the climb list in the browser shows."""
    return {k: c[k] for k in FIELDS} | {"avg_grade": avg_grade(c)}
