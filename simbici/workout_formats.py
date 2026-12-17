"""Workout files other than .zwo: .erg / .mrc (import and export) and FIT workouts (import).

Every import becomes an editor model (workout_editor.py), validated like one made in the
editor, and is stored as .zwo, so it can be edited, ridden and exported like any other.

* .erg / .mrc: a [COURSE DATA] list of (minutes, power) points; .erg in watts (converted with
  the file's ``FTP =`` header, else the rider's FTP), .mrc in % FTP. Between two points at
  different times the power goes linearly from one to the other (a ramp, or steady when both
  are equal); two points at the same time are a step. [COURSE TEXT] cues are ignored.
* FIT workouts (``workout`` / ``workout_step`` messages, read by the small decoder below; no
  dependency): timed steps with a power target (% FTP or watts, a power zone, or a range,
  ridden at its middle), "repeat steps" (a two-step repeat becomes an interval block, any
  other is written out), warm-up / cool-down intensities. Steps without a time (open, distance,
  heart-rate or calorie ends) are left out; steps without a power target are free rides.

Exports write the blocks out point by point; free-ride and max-effort blocks have no power
target, which .erg / .mrc cannot express, so a workout with them is refused (export .zwo).
"""
from __future__ import annotations

import re
import struct
from pathlib import PurePath
from typing import Iterator, Optional

from .workout import WorkoutError
from .workout_editor import REPEAT_MAX, check, to_zwo

FILE_MAX = 1024 * 1024          # bytes per imported workout file (any format)
FIT_MESSAGES_MAX = 20000
EXTENSIONS = (".zwo", ".erg", ".mrc", ".fit")


# ---------------------------------------------------------------- helpers --

def _text(data) -> str:
    if isinstance(data, (bytes, bytearray, memoryview)):
        data = bytes(data).decode("utf-8", errors="replace")
    return data.lstrip("﻿")


def _secs(minutes_a: float, minutes_b: float) -> float:
    s = round((minutes_b - minutes_a) * 60, 2)
    return float(round(s)) if abs(s - round(s)) < 0.02 else s


def _frac(v: float) -> float:
    return round(v, 4)


def _validated(model: dict) -> dict:
    """The model checked like one from the editor (WorkoutError with every problem)."""
    try:
        return check(model)
    except WorkoutError as e:
        raise WorkoutError(f"Can't import this workout: {e}") from None


def _block(lo: float, hi: float, dur: float) -> dict:
    if lo == hi:
        return {"type": "steady", "duration": dur, "power": lo, "cadence": None}
    return {"type": "ramp", "duration": dur, "power_low": lo, "power_high": hi, "cadence": None}


def _name_from(filename: str) -> str:
    stem = PurePath(filename or "").stem.replace("_", " ").strip()
    return stem[:80] or "Workout"


# ---------------------------------------------------------------- .erg / .mrc --

_SECTION = re.compile(r"^\s*\[\s*(end\s+)?([a-z ]+?)\s*\]\s*$", re.I)


def parse_course(data, ftp: float, filename: str = "") -> dict:
    """Editor model of an .erg or .mrc file (which one: the MINUTES WATTS / PERCENT line,
    else the file extension)."""
    text = _text(data)
    header: dict[str, str] = {}
    unit = {".erg": "watts", ".mrc": "percent"}.get(PurePath(filename or "").suffix.lower())
    points: list[tuple[float, float]] = []
    section = None
    seen_data = False
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith(";"):
            continue
        m = _SECTION.match(line)
        if m:
            section = None if m.group(1) else m.group(2).lower()
            seen_data = seen_data or section == "course data"
            continue
        if section == "course header":
            cols = line.upper().split()
            if len(cols) == 2 and cols[0] == "MINUTES" and cols[1] in ("WATTS", "PERCENT"):
                unit = cols[1].lower()
            elif "=" in line:
                k, v = line.split("=", 1)
                header[k.strip().upper()] = v.strip()
        elif section == "course data":
            parts = line.split()
            try:
                t, p = float(parts[0]), float(parts[1])
            except (IndexError, ValueError):
                raise WorkoutError(f"Line {n}: expected minutes and power, got “{line[:40]}”") from None
            if not (0 <= t <= 24 * 60 and 0 <= p <= 5000):
                raise WorkoutError(f"Line {n}: minutes or power out of range")
            if points and t < points[-1][0]:
                raise WorkoutError(f"Line {n}: the times go backwards")
            points.append((t, p))
            if len(points) > 5000:
                raise WorkoutError("Too many points in the course data")
    if not seen_data:
        raise WorkoutError("Not an .erg / .mrc workout (no [COURSE DATA] section)")
    if unit is None:
        raise WorkoutError("Can't tell whether the powers are watts or % FTP (no MINUTES WATTS / PERCENT line)")
    if unit == "watts":
        try:
            ftp = float(header.get("FTP") or ftp)
        except ValueError:
            pass
        if not ftp or ftp <= 0:
            raise WorkoutError("This .erg file is in watts and there is no FTP to convert them")
        frac = lambda p: _frac(p / ftp)   # noqa: E731
    else:
        frac = lambda p: _frac(p / 100)   # noqa: E731
    blocks = []
    for (t0, p0), (t1, p1) in zip(points, points[1:]):
        dur = _secs(t0, t1)
        if dur < 1:          # a step (or a sliver of one): no time at that power
            continue
        blocks.append(_block(frac(p0), frac(p1), dur))
    if not blocks:
        raise WorkoutError("The workout has no segments")
    if blocks[0]["type"] == "ramp" and blocks[0]["power_high"] > blocks[0]["power_low"]:
        blocks[0]["type"] = "warmup"
    if len(blocks) > 1 and blocks[-1]["type"] == "ramp" and blocks[-1]["power_high"] < blocks[-1]["power_low"]:
        blocks[-1]["type"] = "cooldown"
    name = header.get("FILE NAME") or _name_from(filename)
    name = PurePath(name).stem if re.search(r"\.(erg|mrc)$", name, re.I) else name
    return _validated({"name": name[:80].strip() or "Workout", "description": header.get("DESCRIPTION", "")[:4000],
                       "author": "", "tags": [], "blocks": blocks})


def _segments(model: dict) -> list[tuple[float, float, float]]:
    """(seconds, start, end) of every segment the blocks play, intervals written out."""
    out = []
    for b in model["blocks"]:
        t = b["type"]
        if t in ("free", "max"):
            raise WorkoutError(".erg and .mrc files can't hold free-ride or max-effort blocks: export as .zwo instead")
        if t == "intervals":
            for _ in range(b["repeat"]):
                out.append((b["on_duration"], b["on_power"], b["on_power"]))
                if b["off_duration"] > 0:
                    out.append((b["off_duration"], b["off_power"], b["off_power"]))
        elif t == "steady":
            out.append((b["duration"], b["power"], b["power"]))
        else:
            out.append((b["duration"], b["power_low"], b["power_high"]))
    return out


def _minutes(s: float) -> str:
    v = f"{s / 60:.5f}".rstrip("0")
    return v + "0" if v.endswith(".") else v


def _one_line(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


def to_course(model: dict, unit: str, ftp: float = 0) -> str:
    """.erg (unit "watts", needs the FTP) or .mrc (unit "percent") text of a validated model."""
    segs = _segments(model)
    head = ["[COURSE HEADER]", "VERSION = 2", "UNITS = ENGLISH",
            f"DESCRIPTION = {_one_line(model.get('description', ''))}", f"FILE NAME = {_one_line(model['name'])}"]
    if unit == "watts":
        head.append(f"FTP = {round(ftp)}")
    head += [f"MINUTES {unit.upper()}", "[END COURSE HEADER]", "[COURSE DATA]"]
    val = (lambda f: f"{f * ftp:.2f}") if unit == "watts" else (lambda f: f"{f * 100:.2f}")
    rows, t = [], 0.0
    for dur, a, b in segs:
        rows.append(f"{_minutes(t)}\t{val(a)}")
        t += dur
        rows.append(f"{_minutes(t)}\t{val(b)}")
    return "\n".join(head + rows + ["[END COURSE DATA]", ""])


def to_erg(model: dict, ftp: float) -> str:
    return to_course(model, "watts", ftp)


def to_mrc(model: dict) -> str:
    return to_course(model, "percent")


# ---------------------------------------------------------------- FIT --

_CRC = [0x0000, 0xCC01, 0xD801, 0x1400, 0xF001, 0x3C00, 0x2800, 0xE401,
        0xA001, 0x6C00, 0x7800, 0xB401, 0x5000, 0x9C01, 0x8801, 0x4400]


def fit_crc(data: bytes, crc: int = 0) -> int:
    for byte in data:
        tmp = _CRC[crc & 0xF]
        crc = ((crc >> 4) & 0x0FFF) ^ tmp ^ _CRC[byte & 0xF]
        tmp = _CRC[crc & 0xF]
        crc = ((crc >> 4) & 0x0FFF) ^ tmp ^ _CRC[(byte >> 4) & 0xF]
    return crc


# base type -> (size, signed, invalid value); strings (0x07) and floats are handled apart
_INT_TYPES = {0x00: (1, False, 0xFF), 0x01: (1, True, 0x7F), 0x02: (1, False, 0xFF),
              0x83: (2, True, 0x7FFF), 0x84: (2, False, 0xFFFF), 0x85: (4, True, 0x7FFFFFFF),
              0x86: (4, False, 0xFFFFFFFF), 0x0A: (1, False, 0), 0x8B: (2, False, 0), 0x8C: (4, False, 0),
              0x0D: (1, False, 0xFF), 0x8E: (8, True, 0x7FFFFFFFFFFFFFFF), 0x8F: (8, False, 0xFFFFFFFFFFFFFFFF),
              0x90: (8, False, 0)}


def fit_messages(data: bytes, max_messages: int = 0) -> Iterator[tuple[int, dict]]:
    """(global message number, {field number: value}) for every data message of a FIT file.
    Integers and strings only (arrays and floats come back as None); raises WorkoutError
    on anything malformed, never reads past the end. A message with a compressed timestamp
    header has its 5-bit offset under ``"time_offset"``. At most ``max_messages`` (default
    FIT_MESSAGES_MAX, plenty for a workout)."""
    max_messages = max_messages or FIT_MESSAGES_MAX
    data = bytes(data)
    if len(data) < 14 or data[0] not in (12, 14) or data[8:12] != b".FIT":
        raise WorkoutError("Not a FIT file")
    hsize = data[0]
    end = hsize + struct.unpack_from("<I", data, 4)[0]
    if end + 2 > len(data):
        raise WorkoutError("The FIT file is cut short")
    if fit_crc(data[:end]) != struct.unpack_from("<H", data, end)[0]:
        raise WorkoutError("The FIT file is damaged (checksum mismatch)")
    defs: dict[int, tuple] = {}
    pos, count = hsize, 0

    def need(n: int) -> None:
        if pos + n > end:
            raise WorkoutError("The FIT file is damaged (a record runs past the end)")

    while pos < end:
        h = data[pos]
        pos += 1
        toff = None
        if h & 0x80:                      # compressed-timestamp data message
            local = (h >> 5) & 0x3
            toff = h & 0x1F
        elif h & 0x40:                    # definition message
            need(5)
            big = data[pos + 1] == 1
            gnum = struct.unpack_from(">H" if big else "<H", data, pos + 2)[0]
            nf = data[pos + 4]
            pos += 5
            need(nf * 3)
            fields = [tuple(data[pos + 3 * i: pos + 3 * i + 3]) for i in range(nf)]
            pos += nf * 3
            dev = 0
            if h & 0x20:
                need(1)
                nd = data[pos]
                pos += 1
                need(nd * 3)
                dev = sum(data[pos + 3 * i + 1] for i in range(nd))
                pos += nd * 3
            defs[h & 0x0F] = (gnum, big, fields, dev)
            continue
        else:
            local = h & 0x0F
        if local not in defs:
            raise WorkoutError("The FIT file is damaged (data before its definition)")
        gnum, big, fields, dev = defs[local]
        need(sum(f[1] for f in fields) + dev)
        msg = {} if toff is None else {"time_offset": toff}
        for num, size, base in fields:
            raw = data[pos: pos + size]
            pos += size
            if base == 0x07:
                msg[num] = raw.split(b"\0", 1)[0].decode("utf-8", errors="replace")
                continue
            t = _INT_TYPES.get(base)
            if t is None or t[0] != size:
                msg[num] = None
                continue
            v = int.from_bytes(raw, "big" if big else "little", signed=t[1])
            msg[num] = None if v == t[2] else v
        pos += dev
        count += 1
        if count > max_messages:
            raise WorkoutError("The FIT file has too many messages")
        yield gnum, msg


# FIT profile numbers used here
_FILE_ID, _WORKOUT, _STEP = 0, 26, 27
_TIME, _REPEAT_STEPS = 0, 6
_POWER, _CADENCE = 4, 3
_WARMUP, _COOLDOWN = 2, 3
_ZONE_MIDDLE = [0.50, 0.65, 0.83, 0.98, 1.13, 1.35, 1.60]   # power zones 1-7 (Coggan) ridden at


def parse_fit(data, ftp: float, filename: str = "") -> dict:
    """Editor model of a FIT workout file."""
    name, steps, ftype, sport = "", [], None, None
    for gnum, m in fit_messages(data):
        if gnum == _FILE_ID:
            ftype = m.get(0)
        elif gnum == _WORKOUT:
            name = m.get(8) or name
            sport = m.get(4)
        elif gnum == _STEP:
            steps.append(m)
    if ftype is not None and ftype != 5:
        raise WorkoutError("This FIT file is not a workout (an activity or course?)")
    if sport not in (None, 0, 2):
        raise WorkoutError("Only bike workouts are supported")
    if not steps:
        raise WorkoutError("The FIT file has no workout steps")

    def power(v: Optional[int]) -> Optional[float]:
        if v is None:
            return None
        if v > 1000:
            if not ftp or ftp <= 0:
                raise WorkoutError("This workout is in watts and there is no FTP to convert them")
            return _frac((v - 1000) / ftp)
        return _frac(v / 100)

    blocks: list[dict] = []
    start_of: dict[int, int] = {}            # step index -> where its blocks start
    for i, st in enumerate(steps):
        idx = st.get(254) if isinstance(st.get(254), int) else i
        start_of[idx] = len(blocks)
        dtype, dval = st.get(1), st.get(2)
        if dtype == _REPEAT_STEPS:
            n = st.get(4) or 1
            if n > REPEAT_MAX:
                raise WorkoutError(f"Step {i + 1}: at most {REPEAT_MAX} repeats")
            first = start_of.get(dval) if isinstance(dval, int) else None
            if first is None or n < 2:
                continue
            span = blocks[first:]
            if not span:
                continue
            if len(span) == 2 and all(b["type"] == "steady" for b in span):
                on, off = span
                blocks[first:] = [{"type": "intervals", "repeat": n, "on_duration": on["duration"], "on_power": on["power"],
                                   "off_duration": off["duration"], "off_power": off["power"],
                                   "cadence": on["cadence"], "cadence_resting": off["cadence"]}]
            else:
                if len(blocks) + len(span) * (n - 1) > 2000:
                    raise WorkoutError("The workout has too many steps once its repeats are written out")
                for _ in range(n - 1):
                    blocks.extend(dict(b) for b in span)
            continue
        if dtype != _TIME or not dval:
            continue                          # open / distance / HR / calorie ends: no time to ride
        dur = round(dval / 1000, 2)
        if dur < 1:
            continue
        ttype, tval = st.get(3), st.get(4)
        lo, hi = st.get(5), st.get(6)
        cad = None
        if ttype == _POWER:
            if tval and 1 <= tval <= 7:
                p = _ZONE_MIDDLE[tval - 1]
            else:
                a, b = power(lo), power(hi)
                if a is None and b is None:
                    p = None
                else:
                    p = _frac(((a if a is not None else b) + (b if b is not None else a)) / 2)
        else:
            p = None
            if ttype == _CADENCE and lo and hi:
                c = round((lo + hi) / 2)
                cad = c if 30 <= c <= 200 else None
        if p is None:
            blocks.append({"type": "free", "duration": dur, "cadence": cad})
            continue
        kind = {_WARMUP: "warmup", _COOLDOWN: "cooldown"}.get(st.get(7), "steady")
        blocks.append({"type": "steady", "duration": dur, "power": p, "cadence": cad} if kind == "steady" else
                      {"type": kind, "duration": dur, "power_low": p, "power_high": p, "cadence": cad})
    if not blocks:
        raise WorkoutError("The FIT workout has no timed steps")
    return _validated({"name": (name or _name_from(filename))[:80].strip() or "Workout", "description": "",
                       "author": "", "tags": [], "blocks": blocks})


# ---------------------------------------------------------------- any file --

def kind_of(filename: str, data: bytes) -> str:
    """zwo | erg | mrc | fit, from the content first, then the extension."""
    head = bytes(data[:64])
    if len(head) >= 12 and head[8:12] == b".FIT":
        return "fit"
    ext = PurePath(filename or "").suffix.lower()
    if ext in (".erg", ".mrc", ".fit"):
        return ext[1:]
    text = _text(head.decode("utf-8", errors="replace")).lstrip()
    if text.startswith("["):
        return "erg"   # the MINUTES line says which it is
    return "zwo"


def to_zwo_bytes(filename: str, data: bytes, ftp: float) -> bytes:
    """The .zwo of any workout file we read (a .zwo is passed through as it is)."""
    if len(data) > FILE_MAX:
        raise WorkoutError(f"Workout file too large (at most {FILE_MAX // 1024} KB)")
    kind = kind_of(filename, data)
    if kind == "zwo":
        return bytes(data)
    model = parse_fit(data, ftp, filename) if kind == "fit" else parse_course(data, ftp, filename)
    return to_zwo(model).encode("utf-8")
