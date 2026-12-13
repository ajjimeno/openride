"""Power and heart-rate zones: the rider's boundaries, validation and time in zone.

Boundaries are kept as the *upper* edges of every zone but the last, as fractions:

* power: of FTP. Default: Coggan's 7 zones (Z1 up to 55 %, Z2 to 75 %, Z3 to 90 %,
  Z4 to 105 %, Z5 to 120 %, Z6 to 150 %, Z7 above).
* heart rate: of max HR or of lactate-threshold HR (``hr_zone_basis``). Defaults: 5 zones,
  60/70/80/90 % of max HR, or 81/90/94/100 % of LTHR (Friel).

A value exactly on an edge belongs to the lower zone. Time in zone is computed from a
ride's samples once, when the ride is saved, and kept in its summary with the edges (in
watts / bpm) it was computed with, so changing the zones later does not rewrite history.
Rides saved before zones existed get theirs the first time the activity list is read.
"""
from __future__ import annotations

import math
from bisect import bisect_left
from typing import Any, Optional

POWER_DEFAULT = [0.55, 0.75, 0.90, 1.05, 1.20, 1.50]
HR_DEFAULT = {"max": [0.60, 0.70, 0.80, 0.90], "lthr": [0.81, 0.90, 0.94, 1.00]}
HR_BASES = ("max", "lthr")
ZONES_MIN, ZONES_MAX = 2, 7          # the colour palette has 7 validated steps
POWER_RANGE = (0.2, 3.0)
HR_RANGE = (0.3, 1.2)
MAX_HR_RANGE = (100, 240)
LTHR_RANGE = (80, 230)


def _num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def check_edges(v: Any, what: str, lo: float, hi: float) -> Optional[str]:
    """None, or why these zone edges are not acceptable."""
    if not isinstance(v, list) or not ZONES_MIN - 1 <= len(v) <= ZONES_MAX - 1:
        return f"{what}: between {ZONES_MIN} and {ZONES_MAX} zones"
    if not all(_num(x) and lo <= x <= hi for x in v):
        return f"{what}: every boundary must be between {round(lo * 100)} and {round(hi * 100)} %"
    if any(b - a < 0.01 for a, b in zip(v, v[1:])):
        return f"{what}: each boundary must be higher than the one before"
    return None


def check_settings(data: dict) -> Optional[str]:
    """Validate the zone settings in a settings update (only the keys present)."""
    if "power_zones" in data:
        e = check_edges(data["power_zones"], "Power zones", *POWER_RANGE)
        if e:
            return e
    if "hr_zones" in data:
        e = check_edges(data["hr_zones"], "Heart-rate zones", *HR_RANGE)
        if e:
            return e
    if "hr_zone_basis" in data and data["hr_zone_basis"] not in HR_BASES:
        return "Heart-rate zones: base them on max HR or threshold HR"
    for key, label, (lo, hi) in (("max_hr", "Max HR", MAX_HR_RANGE), ("lthr", "Threshold HR", LTHR_RANGE)):
        if key in data:
            try:
                v = float(data[key] or 0)
            except (TypeError, ValueError):
                return f"{label} must be a number"
            if v and not lo <= v <= hi:
                return f"{label} must be between {lo} and {hi} bpm (or empty)"
    return None


def clean_edges(v: Any, default: list[float], lo: float, hi: float) -> list[float]:
    """The edges if valid, else the default (settings.json edited by hand)."""
    if check_edges(v, "", lo, hi) is None:
        return [round(float(x), 4) for x in v]
    return list(default)


# ------------------------------------------------------------- edges in W / bpm --

def power_edges(settings, ftp: Optional[float] = None) -> list[float]:
    ftp = ftp or settings.ftp_w
    edges = clean_edges(getattr(settings, "power_zones", None), POWER_DEFAULT, *POWER_RANGE)
    return [round(f * ftp, 1) for f in edges]


def hr_edges(settings) -> Optional[list[float]]:
    """Edges in bpm, or None when the rider hasn't given the max / threshold HR they're based on."""
    basis = getattr(settings, "hr_zone_basis", "max")
    ref = getattr(settings, "lthr" if basis == "lthr" else "max_hr", 0) or 0
    if not ref:
        return None
    edges = clean_edges(getattr(settings, "hr_zones", None), HR_DEFAULT.get(basis, HR_DEFAULT["max"]), *HR_RANGE)
    return [round(f * ref, 1) for f in edges]


def zone_of(value: float, edges: list[float]) -> int:
    """0-based zone of a value (a value on an edge is in the lower zone)."""
    return bisect_left(edges, value)


def time_in_zones(samples: list[dict], key: str, edges: list[float], skip_zero: bool = False) -> list[int]:
    """Seconds in each zone. Each sample counts for the riding time since the one before
    ("el"; one second for recordings without it), so pauses don't count."""
    out = [0.0] * (len(edges) + 1)
    prev = None
    for s in samples:
        el = s.get("el")
        dt = el - prev if _num(el) and _num(prev) and 0 < el - prev <= 5 else 1.0
        prev = el
        v = s.get(key)
        if not _num(v) or (skip_zero and v <= 0):
            continue
        out[zone_of(v, edges)] += dt
    return [round(x) for x in out]


def compute(samples: list[dict], settings, ftp: Optional[float] = None) -> dict:
    """The summary's "zones" block: time in power zones and, with HR data, in HR zones."""
    pe = power_edges(settings, ftp)
    out: dict = {"power": {"edges": pe, "s": time_in_zones(samples, "power", pe)}, "hr": None}
    he = hr_edges(settings)
    if he is not None and any(_num(s.get("hr")) and s["hr"] > 0 for s in samples):
        out["hr"] = {"edges": he, "basis": settings.hr_zone_basis, "s": time_in_zones(samples, "hr", he, skip_zero=True)}
    return out


def backfill(doc: dict, settings) -> bool:
    """Give a ride saved before zones existed its time in zone (with the FTP it was ridden at).
    True when the document changed and should be written back."""
    s = doc.get("summary")
    if not isinstance(s, dict) or "zones" in s:
        return False
    samples = doc.get("samples")
    if not isinstance(samples, list):
        return False
    ftp = s.get("ftp") if _num(s.get("ftp")) and s.get("ftp") > 0 else None
    s["zones"] = compute([x for x in samples if isinstance(x, dict)], settings, ftp)
    return True
