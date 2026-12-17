"""The rider's look: jersey, kit, helmet, body and bike, as one small JSON object.

It is stored in settings.json (``look``) and shared with the other riders in a group ride, so
it is validated strictly wherever it comes in: only known keys, colours as ``#rrggbb``, choices
from fixed lists, numbers in range. Anything else falls back to the default. The browser
mirrors this in ``simbici/web/look.js`` (normalizeLook).

The track look (``track``, track mode) sits in its own sub-object: the skinsuit's sleeves, the
track helmets' colour, a visor, overshoes, and the helmet and wheels for timed events and for
bunch rides (behind the derny, free rides). The skinsuit takes the jersey's colours and design,
the track bike the frame colour, finish and bar tape, so they are not repeated here. A look
without ``track`` (older ones) gets defaults from the road look's colours; an older simbici
drops the key it does not know, so the look stays compatible both ways. The browser mirrors it
in ``simbici/web/track-kit.js`` (normalizeTrack).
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
# simbici, which drops keys it doesn't know, simply shows the plain version.
HELMET_DESIGNS = ("classic", "stripe", "checker", "dots", "gold")
FINISHES = ("gloss", "matte", "pearl", "chrome", "gold")
BADGES = ("", "first", "century", "everest", "climber", "podium", "winner", "streak", "power", "globe")
HEIGHT_MIN, HEIGHT_MAX = 1.5, 2.05
# track mode (track-kit.js): skinsuit sleeves, overshoes, helmets, wheel sets (front + rear)
TRACK_SUITS = ("short", "long")
OVERSHOES = ("none", "matched", "white", "black")
TRACK_HELMETS = ("aero", "road")
TRACK_WHEELS = ("disc", "disc_deep", "deep", "spoked")      # tri-spoke + disc, deep + disc, deep pair, spoked pair
TRACK_GROUPS = {"timed": {"helmet": "aero", "wheels": "disc"},       # pursuit, kilo, hour, flying 200, 500 m
                "bunch": {"helmet": "road", "wheels": "spoked"}}     # derny, free ride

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
    except (TypeError, ValueError, OverflowError):
        return default
    if f != f or f in (float("inf"), float("-inf")):
        return default
    return min(hi, max(lo, f))


def default_track(helmet_color: str = "#f4f4f4") -> dict:
    """The track look of a look that has none: the road helmet's colour, short sleeves, the
    usual equipment per event type."""
    return {"suit": "short", "helmet_color": helmet_color, "visor": False, "overshoes": "none",
            **{g: dict(v) for g, v in TRACK_GROUPS.items()}}


def clean_track(d: Any, helmet_color: str = "#f4f4f4") -> dict:
    """A complete, valid track look; ``helmet_color`` is the (clean) road helmet's colour."""
    t, D = _obj(d), default_track(helmet_color)
    out = {"suit": _pick(t.get("suit"), TRACK_SUITS, D["suit"]),
           "helmet_color": _col(t.get("helmet_color"), D["helmet_color"]),
           "visor": t.get("visor") is True,
           "overshoes": _pick(t.get("overshoes"), OVERSHOES, D["overshoes"])}
    for g in TRACK_GROUPS:
        o = _obj(t.get(g))
        out[g] = {"helmet": _pick(o.get("helmet"), TRACK_HELMETS, D[g]["helmet"]),
                  "wheels": _pick(o.get("wheels"), TRACK_WHEELS, D[g]["wheels"])}
    return out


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
    out["track"] = clean_track(L.get("track"), out["helmet"]["color"])
    # the optional extras: present only when not the plain default
    if (design := _pick(h.get("design"), HELMET_DESIGNS, "classic")) != "classic":
        out["helmet"]["design"] = design
    if (finish := _pick(k.get("finish"), FINISHES, "gloss")) != "gloss":
        out["bike"]["finish"] = finish
    if (badge := _pick(L.get("badge"), BADGES, "")):
        out["badge"] = badge
    return out


DEFAULT_LOOK["track"] = default_track(DEFAULT_LOOK["helmet"]["color"])
