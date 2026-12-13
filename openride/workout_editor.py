"""The workout editor's model: a .zwo workout as a list of blocks, validated, and back to .zwo.

A model is plain JSON (what the browser editor edits)::

    {"name": "...", "description": "...", "author": "...", "tags": ["Sweet spot"],
     "blocks": [{"type": "warmup", "duration": 600, "power_low": 0.45, "power_high": 0.75, "cadence": None},
                {"type": "intervals", "repeat": 5, "on_duration": 180, "on_power": 1.1,
                 "off_duration": 180, "off_power": 0.5, "cadence": 100, "cadence_resting": None}, ...]}

Block types map one to one onto the .zwo elements the parser in ``workout.py`` understands
(``SolidState`` is written back as its synonym ``SteadyState``), so
``parse_zwo(to_zwo(from_zwo(x))) == parse_zwo(x)`` for any workout the parser accepts.
Powers are fractions of FTP, durations seconds. Text events and unknown elements are not
kept: the parser ignores them too.
"""
from __future__ import annotations

import asyncio
import json
import math
import re
import xml.etree.ElementTree as ET
from typing import Any, Optional

from aiohttp import web

from .i18n import api_error
from .workout import WorkoutError, _cad, _f, parse_zwo

# block type -> .zwo element
ELEMENTS = {"warmup": "Warmup", "steady": "SteadyState", "ramp": "Ramp", "intervals": "IntervalsT",
            "cooldown": "Cooldown", "free": "FreeRide", "max": "MaxEffort"}
LABELS = {"warmup": "Warm-up", "steady": "Steady", "ramp": "Ramp", "intervals": "Intervals",
          "cooldown": "Cool-down", "free": "Free ride", "max": "Max effort"}
RAMPS = ("warmup", "ramp", "cooldown")

# limits (the browser checks the same; this is the one that counts)
MAX_BODY = 256 * 1024          # bytes of JSON per request
NAME_MAX, AUTHOR_MAX, DESC_MAX = 80, 80, 4000
TAGS_MAX, TAG_MAX = 10, 40
BLOCKS_MAX = 500
SEGMENTS_MAX = 2000            # after expanding intervals
BLOCK_S_MAX = 6 * 3600
TOTAL_S_MAX = 12 * 3600
REPEAT_MAX = 100
POWER_MAX = 3.0                # 300% FTP
CADENCE_MIN, CADENCE_MAX = 30, 200

_CTRL = re.compile(r"[\x00-\x1f\x7f]")
_CTRL_MULTILINE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


# ---------------------------------------------------------------- .zwo -> model --

def from_zwo(data: bytes | str) -> dict:
    """Editor model of a .zwo file (raises WorkoutError when the parser would)."""
    w = parse_zwo(data)   # same acceptance rules as everywhere else
    if isinstance(data, (bytes, bytearray, memoryview)):
        data = bytes(data).decode("utf-8", errors="replace")
    root = ET.fromstring(data.lstrip("﻿").strip())
    body = next(el for el in root if el.tag.lower() == "workout")
    tags = [t.get("name", "").strip() for el in root if el.tag.lower() == "tags"
            for t in el if t.tag.lower() == "tag" and t.get("name", "").strip()]
    blocks = []
    for el in body:
        tag = el.tag.lower()
        dur = _f(el, "Duration", default=0.0) or 0.0
        if tag in ("warmup", "cooldown", "ramp"):
            lo = _f(el, "PowerLow", "Power", default=0.5)
            hi = _f(el, "PowerHigh", "Power", default=lo)
            b = {"type": tag, "duration": dur, "power_low": lo, "power_high": hi, "cadence": _cad(el)}
        elif tag in ("steadystate", "solidstate"):
            b = {"type": "steady", "duration": dur, "power": _f(el, "Power", "PowerLow", default=0.6), "cadence": _cad(el)}
        elif tag == "intervalst":
            reps = int(_f(el, "Repeat", default=1) or 1)
            on_d, off_d = _f(el, "OnDuration", default=60), _f(el, "OffDuration", default=60)
            if reps < 1 or (on_d <= 0 and off_d <= 0):
                continue
            on_c, off_c = _f(el, "Cadence"), _f(el, "CadenceResting")
            blocks.append({"type": "intervals", "repeat": reps, "on_duration": on_d, "off_duration": off_d,
                           "on_power": _f(el, "OnPower", "PowerHigh", default=1.0),
                           "off_power": _f(el, "OffPower", "PowerLow", default=0.5),
                           "cadence": int(on_c) if on_c else None, "cadence_resting": int(off_c) if off_c else None})
            continue
        elif tag in ("freeride", "maxeffort"):
            b = {"type": "free" if tag == "freeride" else "max", "duration": dur, "cadence": _cad(el)}
        else:
            continue
        if dur > 0:
            blocks.append(b)
    return {"name": w["name"], "description": w["description"], "author": w["author"], "tags": tags, "blocks": blocks}


def _interval_run(segs: list[dict], i: int) -> int:
    """n when segs[i:] starts with the 2n segments the parser makes of an n-repeat IntervalsT."""
    m = re.fullmatch(r"Interval 1/(\d+)", segs[i].get("label", ""))
    if not m:
        return 0
    n = int(m.group(1))
    if i + 2 * n > len(segs):
        return 0
    on, off = segs[i], segs[i + 1]
    for k in range(n):
        a, b = segs[i + 2 * k], segs[i + 2 * k + 1]
        off_label = "Recover" if off["start"] < on["start"] else f"Surge {k + 1}/{n}"
        if (a.get("label") != f"Interval {k + 1}/{n}" or b.get("label") != off_label
                or any(a.get(f) != on.get(f) or b.get(f) != off.get(f) for f in ("kind", "duration", "start", "end", "cadence"))):
            return 0
    return n


def from_segments(w: dict) -> dict:
    """Editor model of a workout saved without its .zwo (imported by older versions):
    one block per segment, which plays exactly the same."""
    blocks = []
    segs = w.get("segments", [])
    i = 0
    while i < len(segs):
        s = segs[i]
        cad = s.get("cadence")
        reps = _interval_run(segs, i)
        if reps:
            on, off = segs[i], segs[i + 1]
            blocks.append({"type": "intervals", "repeat": reps, "on_duration": on["duration"], "off_duration": off["duration"],
                           "on_power": on["start"], "off_power": off["start"],
                           "cadence": on.get("cadence"), "cadence_resting": off.get("cadence")})
            i += 2 * reps
            continue
        i += 1
        if s["kind"] == "free":
            blocks.append({"type": "max" if s.get("label") == "Max effort" else "free", "duration": s["duration"], "cadence": cad})
        elif s["kind"] == "ramp":
            kind = {"Warm up": "warmup", "Cool down": "cooldown"}.get(s.get("label"), "ramp")
            blocks.append({"type": kind, "duration": s["duration"], "power_low": s["start"], "power_high": s["end"], "cadence": cad})
        else:
            blocks.append({"type": "steady", "duration": s["duration"], "power": s["start"], "cadence": cad})
    cat = w.get("category") or ""
    return {"name": w.get("name", ""), "description": w.get("description", ""), "author": w.get("author", ""),
            "tags": [cat] if cat else [], "blocks": blocks}


# ---------------------------------------------------------------- model -> .zwo --

def _num(v: float) -> str:
    v = float(v)
    return str(int(v)) if v.is_integer() else repr(v)


def to_zwo(model: dict) -> str:
    """The .zwo text of a (validated) model."""
    root = ET.Element("workout_file")
    ET.SubElement(root, "author").text = model.get("author", "")
    ET.SubElement(root, "name").text = model["name"]
    ET.SubElement(root, "description").text = model.get("description", "")
    ET.SubElement(root, "sportType").text = "bike"
    tags = ET.SubElement(root, "tags")
    for t in model.get("tags", []):
        ET.SubElement(tags, "tag", name=t)
    body = ET.SubElement(root, "workout")
    for b in model["blocks"]:
        a: dict[str, str] = {}
        t = b["type"]
        if t == "intervals":
            a = {"Repeat": str(int(b["repeat"])), "OnDuration": _num(b["on_duration"]), "OffDuration": _num(b["off_duration"]),
                 "OnPower": _num(b["on_power"]), "OffPower": _num(b["off_power"])}
            if b.get("cadence"):
                a["Cadence"] = str(int(b["cadence"]))
            if b.get("cadence_resting"):
                a["CadenceResting"] = str(int(b["cadence_resting"]))
        else:
            a["Duration"] = _num(b["duration"])
            if t in RAMPS:
                a["PowerLow"], a["PowerHigh"] = _num(b["power_low"]), _num(b["power_high"])
            elif t == "steady":
                a["Power"] = _num(b["power"])
            if b.get("cadence"):
                a["Cadence"] = str(int(b["cadence"]))
        ET.SubElement(body, ELEMENTS[t], a)
    ET.indent(root, space="    ")
    return ET.tostring(root, encoding="unicode") + "\n"


# ---------------------------------------------------------------- validation --

def _is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _fmt_s(s: float) -> str:
    return f"{int(s // 3600)} h" if s >= 3600 else f"{int(s // 60)} min" if s >= 60 else f"{int(s)} s"


def validate(data: Any) -> tuple[Optional[dict], list[dict]]:
    """(clean model, []) or (None, [{"field", "message"}, ...]). Never trusts its input."""
    errs: list[dict] = []

    def err(field: str, msg: str, code: str = "", **params) -> None:
        # code / params: errors.<code> in the browser's locale files (openride/i18n.py)
        if len(errs) < 50:
            errs.append({"field": field, "message": msg, **({"code": code, "params": params} if code else {})})

    if not isinstance(data, dict):
        return None, [{"field": "", "message": "Expected a workout object", "code": "workout_expected_object", "params": {}}]

    def text(key: str, limit: int, multiline: bool = False) -> str:
        v = data.get(key, "")
        if v is None:
            v = ""
        if not isinstance(v, str):
            err(key, f"{key.capitalize()} must be text")
            return ""
        v = v.strip()
        if len(v) > limit:
            err(key, f"{key.capitalize()} is too long (at most {limit} characters)", f"workout_{key}_too_long", max=limit)
        if (_CTRL_MULTILINE if multiline else _CTRL).search(v):
            err(key, f"{key.capitalize()} contains control characters")
        return v

    name = text("name", NAME_MAX)
    if not name and not any(e["field"] == "name" for e in errs):
        err("name", "Give the workout a name", "workout_name_missing")
    author = text("author", AUTHOR_MAX)
    description = text("description", DESC_MAX, multiline=True).replace("\r\n", "\n")

    tags_in = data.get("tags", [])
    tags: list[str] = []
    if tags_in is None:
        tags_in = []
    if not isinstance(tags_in, list) or len(tags_in) > TAGS_MAX:
        err("tags", f"Tags must be a list of at most {TAGS_MAX}")
    else:
        for t in tags_in:
            if not isinstance(t, str) or len(t.strip()) > TAG_MAX or _CTRL.search(t):
                err("tags", f"Tags must be text of at most {TAG_MAX} characters")
                break
            if t.strip():
                tags.append(t.strip())

    blocks_in = data.get("blocks")
    if not isinstance(blocks_in, list) or not blocks_in:
        err("blocks", "Add at least one block", "workout_no_blocks")
        return None, errs
    if len(blocks_in) > BLOCKS_MAX:
        err("blocks", f"Too many blocks (at most {BLOCKS_MAX})", "workout_too_many_blocks", max=BLOCKS_MAX)
        return None, errs

    blocks: list[dict] = []
    total, nseg = 0.0, 0
    for i, b in enumerate(blocks_in):
        where = f"blocks.{i}"
        if not isinstance(b, dict) or b.get("type") not in ELEMENTS:
            err(where, f"Block {i + 1}: unknown block type")
            continue
        t = b["type"]
        what = f"Block {i + 1} ({LABELS[t]})"

        def dur(key: str, lo: float, label: str) -> float:
            v = b.get(key)
            if not _is_num(v) or not lo <= v <= BLOCK_S_MAX:
                err(f"{where}.{key}", f"{what}: {label} must be between {_fmt_s(lo) if lo else '0 s'} and {_fmt_s(BLOCK_S_MAX)}")
                return 0.0
            return float(v)

        def power(key: str, label: str) -> float:
            v = b.get(key)
            if not _is_num(v) or not 0 <= v <= POWER_MAX:
                err(f"{where}.{key}", f"{what}: {label} must be between 0 and {round(POWER_MAX * 100)}% FTP")
                return 0.0
            return float(v)

        def cadence(key: str, label: str) -> Optional[int]:
            v = b.get(key)
            if v is None or v == 0:
                return None
            if not _is_num(v) or not CADENCE_MIN <= v <= CADENCE_MAX:
                err(f"{where}.{key}", f"{what}: {label} must be {CADENCE_MIN}–{CADENCE_MAX} rpm, or empty")
                return None
            return int(v)

        if t == "intervals":
            r = b.get("repeat")
            if not _is_num(r) or r != int(r) or not 1 <= r <= REPEAT_MAX:
                err(f"{where}.repeat", f"{what}: repeats must be a whole number from 1 to {REPEAT_MAX}")
                r = 1
            c = {"type": t, "repeat": int(r), "on_duration": dur("on_duration", 1, "on time"),
                 "on_power": power("on_power", "on power"), "off_duration": dur("off_duration", 0, "off time"),
                 "off_power": power("off_power", "off power"), "cadence": cadence("cadence", "on cadence"),
                 "cadence_resting": cadence("cadence_resting", "off cadence")}
            total += c["repeat"] * (c["on_duration"] + c["off_duration"])
            nseg += c["repeat"] * 2
        else:
            c = {"type": t, "duration": dur("duration", 1, "duration")}
            if t in RAMPS:
                c["power_low"] = power("power_low", "start power")
                c["power_high"] = power("power_high", "end power")
            elif t == "steady":
                c["power"] = power("power", "power")
            c["cadence"] = cadence("cadence", "cadence")
            total += c["duration"]
            nseg += 1
        blocks.append(c)
    if total > TOTAL_S_MAX:
        err("blocks", f"The workout is too long ({_fmt_s(total)}; at most {_fmt_s(TOTAL_S_MAX)})", "workout_too_long",
            total=_fmt_s(total), max=_fmt_s(TOTAL_S_MAX))
    if nseg > SEGMENTS_MAX:
        err("blocks", f"Too many intervals ({nseg} segments; at most {SEGMENTS_MAX})", "workout_too_many_intervals",
            count=nseg, max=SEGMENTS_MAX)
    if errs:
        return None, errs
    return {"name": name, "description": description, "author": author, "tags": tags, "blocks": blocks}, []


def check(data: Any) -> dict:
    """Validated model, or WorkoutError with every problem (``.errors``)."""
    model, errs = validate(data)
    if errs:
        e = WorkoutError(errs[0]["message"])
        e.errors = errs   # type: ignore[attr-defined]
        raise e
    return model


# ---------------------------------------------------------------- HTTP API --
# POST /api/workouts (JSON)   create          PUT    /api/workouts/{id}   update a user workout
# GET  /api/workouts/{id}/edit  editor model  GET    /api/workouts/{id}.zwo  download
# POST /api/workouts/zwo        model -> .zwo (export what is in the editor, saved or not);
#      /api/workouts/erg, /mrc  the same as .erg (watts at the rider's FTP) or .mrc (% FTP)

def model_of(store, wid: str) -> dict:
    """Editor model of a stored workout (KeyError if there is none)."""
    raw = store.zwo(wid)
    if raw is not None:
        try:
            return from_zwo(raw)
        except WorkoutError:
            pass
    return from_segments(store.get(wid))


def file_name(name: str, ext: str = "zwo") -> str:
    return (re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-.")[:60] or "workout") + "." + ext


async def _read_model(request):
    """(model, None) or (None, error response). Bounded read: never more than MAX_BODY bytes."""
    too_big = api_error("workout_too_large", f"Workout too large (at most {MAX_BODY // 1024} KB)", 413, kb=MAX_BODY // 1024)
    if request.content_length is not None and request.content_length > MAX_BODY:
        return None, too_big
    raw = bytearray()
    while True:
        chunk = await request.content.read(65536)
        if not chunk:
            break
        raw += chunk
        if len(raw) > MAX_BODY:
            return None, too_big
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None, api_error("workout_expected_json", "Expected a JSON workout", 400)
    model, errs = validate(data)
    if errs:
        return None, web.json_response({"error": errs[0]["message"], "errors": errs,
                                        **({"code": errs[0]["code"], "params": errs[0]["params"]} if errs[0].get("code") else {})},
                                       status=400)
    return model, None


def _name_taken(store, name: str, wid: Optional[str]) -> bool:
    key = name.casefold()
    return any(not w.get("builtin") and w.get("id") != wid and str(w.get("name", "")).casefold() == key
               for w in store.list())


async def save(store, request, wid: Optional[str] = None):
    if wid is not None:
        if wid.startswith("builtin-"):
            try:
                store.zwo(wid)
            except KeyError:
                raise web.HTTPNotFound()
            return api_error("workout_builtin_read_only", "Built-in workouts are read-only: duplicate it to make your own", 403)
        try:
            store.get(wid)
        except (KeyError, ValueError, OSError):
            raise web.HTTPNotFound()
    model, bad = await _read_model(request)
    if bad is not None:
        return bad
    if _name_taken(store, model["name"], wid):
        msg = f"You already have a workout called “{model['name']}”"
        return web.json_response({"error": msg, "code": "workout_name_taken", "params": {"name": model["name"]},
                                  "errors": [{"field": "name", "message": msg, "code": "workout_name_taken",
                                              "params": {"name": model["name"]}}]}, status=400)
    try:
        w = await asyncio.to_thread(store.save, to_zwo(model), wid, "editor")
    except KeyError:
        raise web.HTTPNotFound()
    except WorkoutError as e:   # cannot happen for a validated model; never write a bad file
        return web.json_response({"error": str(e)}, status=400)
    return web.json_response(w, status=200 if wid else 201)


def add_routes(router, store, ftp=lambda: 200) -> None:
    """``ftp``: the rider's FTP now (an .erg export is in watts)."""
    async def edit(request):
        wid = request.match_info["id"]
        try:
            model = await asyncio.to_thread(model_of, store, wid)
        except (KeyError, OSError):
            raise web.HTTPNotFound()
        w = store.get(wid)
        return web.json_response({"id": wid, "builtin": bool(w.get("builtin")), "source": w.get("source", ""), **model})

    async def update(request):
        return await save(store, request, request.match_info["id"])

    async def download(request):
        wid = request.match_info["id"]
        try:
            raw = store.zwo(wid)
            if raw is None:
                raw = to_zwo(from_segments(store.get(wid))).encode("utf-8")
            name = store.get(wid)["name"]
        except (KeyError, OSError, ValueError):
            raise web.HTTPNotFound()
        return web.Response(body=raw, content_type="application/xml",
                            headers={"Content-Disposition": f'attachment; filename="{file_name(name)}"'})

    async def export(request):
        model, bad = await _read_model(request)
        if bad is not None:
            return bad
        fmt = request.match_info.get("fmt", "zwo")
        if fmt == "zwo":
            text, ctype = to_zwo(model), "application/xml"
        else:
            from . import workout_formats   # imports this module
            try:
                text = workout_formats.to_erg(model, ftp()) if fmt == "erg" else workout_formats.to_mrc(model)
            except WorkoutError as e:
                return web.json_response({"error": str(e)}, status=400)
            ctype = "text/plain"
        return web.Response(text=text, content_type=ctype,
                            headers={"Content-Disposition": f'attachment; filename="{file_name(model["name"], fmt)}"'})

    router.add_get("/api/workouts/{id}/edit", edit)
    router.add_put("/api/workouts/{id}", update)
    router.add_get("/api/workouts/{id}.zwo", download)
    router.add_post("/api/workouts/{fmt:zwo|erg|mrc}", export)

