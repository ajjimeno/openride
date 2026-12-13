"""The rider's look: jersey, kit, helmet, body and bike, as one small JSON object.

It is stored in settings.json (``look``) and shared with the other riders in a group ride, so
it is validated strictly wherever it comes in: only known keys, colours as ``#rrggbb``, choices
from fixed lists, numbers in range. Anything else falls back to the default. The browser
mirrors this in ``openride/web/look.js`` (normalizeLook).
"""
from __future__ import annotations

import re
from typing import Any

PATTERNS = ("plain", "sash", "hoops", "chevron", "panels", "gradient",
            "polka", "pinstripe", "split", "stars", "rainbow")   # the last five: unlockables (motivation.py)
SHORTS = ("black", "matched", "bib")
HELMETS = ("road", "aero")
GLASSES = ("dark", "mirror", "gold", "clear", "none")
SOCKS = ("low", "mid", "high")
SKIN = ("light", "fair", "medium", "tan", "brown", "dark")
BUILDS = ("slim", "regular", "strong")
WHEELS = ("shallow", "deep", "disc", "ultradeep")       # ultradeep: an unlockable
# Optional extras unlocked by achievements (motivation.py). They are only written when set to
# something other than the first value, so a look without them is unchanged and an older
# openride, which drops keys it doesn't know, simply shows the plain version.
HELMET_DESIGNS = ("classic", "stripe", "checker", "dots", "gold")
FINISHES = ("gloss", "matte", "pearl", "chrome", "gold")
BADGES = ("", "first", "century", "everest", "climber", "podium", "winner", "streak", "power", "globe")
HEIGHT_MIN, HEIGHT_MAX = 1.5, 2.05

DEFAULT_LOOK = {
    "jersey": {"pattern": "panels", "colors": ["#ff6a13", "#1d3557", "#ffffff"], "number": 0, "name": ""},
    "shorts": "black",
    "helmet": {"color": "#f4f4f4", "shape": "road"},
    "glasses": "dark",
    "socks": {"color": "#f1f1f1", "height": "mid"},
    "shoes": "#f5f5f5",
    "skin": "medium",
    "ponytail": False,
    "body": {"height": 1.78, "build": "regular"},
    "bike": {"frame": "#d11f2f", "wheels": "deep", "tape": "#111111"},
}

_HEX = re.compile(r"^#[0-9a-f]{6}$")
_NAME_DROP = re.compile(r"[^A-Z0-9 .'-]")


def _col(v: Any, default: str) -> str:
    return v.lower() if isinstance(v, str) and _HEX.match(v.lower()) else default


def _pick(v: Any, choices, default: str) -> str:
    return v if isinstance(v, str) and v in choices else default


def _obj(v: Any) -> dict:
    return v if isinstance(v, dict) else {}


def _num(v: Any, lo: float, hi: float, default: float) -> float:
    if isinstance(v, bool):
        return default
    try:
        f = float(v)
    except (TypeError, ValueError):
        return default
    if f != f or f in (float("inf"), float("-inf")):
        return default
    return min(hi, max(lo, f))


def clean_look(d: Any) -> dict:
    """A complete, valid look from anything: unknown keys dropped, bad values defaulted."""
    L, D = _obj(d), DEFAULT_LOOK
    j, h, s, b, k = (_obj(L.get(x)) for x in ("jersey", "helmet", "socks", "body", "bike"))
    colors = j.get("colors") if isinstance(j.get("colors"), list) else []
    colors = [_col(colors[i] if i < len(colors) else None, D["jersey"]["colors"][i]) for i in range(3)]
    number = _num(j.get("number"), 0, 999, 0)
    name = _NAME_DROP.sub("", str(j.get("name") or "")[:40].upper())[:12] if isinstance(j.get("name"), (str, type(None))) else ""
    out = {
        "jersey": {"pattern": _pick(j.get("pattern"), PATTERNS, D["jersey"]["pattern"]), "colors": colors,
                   "number": int(round(number)), "name": name},
        "shorts": _pick(L.get("shorts"), SHORTS, D["shorts"]),
        "helmet": {"color": _col(h.get("color"), D["helmet"]["color"]), "shape": _pick(h.get("shape"), HELMETS, D["helmet"]["shape"])},
        "glasses": _pick(L.get("glasses"), GLASSES, D["glasses"]),
        "socks": {"color": _col(s.get("color"), D["socks"]["color"]), "height": _pick(s.get("height"), SOCKS, D["socks"]["height"])},
        "shoes": _col(L.get("shoes"), D["shoes"]),
        "skin": _pick(L.get("skin"), SKIN, D["skin"]),
        "ponytail": L.get("ponytail") is True,
        "body": {"height": round(_num(b.get("height"), HEIGHT_MIN, HEIGHT_MAX, D["body"]["height"]), 2),
                 "build": _pick(b.get("build"), BUILDS, D["body"]["build"])},
        "bike": {"frame": _col(k.get("frame"), D["bike"]["frame"]), "wheels": _pick(k.get("wheels"), WHEELS, D["bike"]["wheels"]),
                 "tape": _col(k.get("tape"), D["bike"]["tape"])},
    }
    # the optional extras: present only when not the plain default
    if (design := _pick(h.get("design"), HELMET_DESIGNS, "classic")) != "classic":
        out["helmet"]["design"] = design
    if (finish := _pick(k.get("finish"), FINISHES, "gloss")) != "gloss":
        out["bike"]["finish"] = finish
    if (badge := _pick(L.get("badge"), BADGES, "")):
        out["badge"] = badge
    return out
