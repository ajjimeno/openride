"""Structured workouts in Zwift's open .zwo format.

Supported elements: Warmup, Cooldown, Ramp, SteadyState, IntervalsT, FreeRide,
MaxEffort, SolidState. Power values are fractions of FTP. During FreeRide /
MaxEffort the trainer follows the route grade instead of ERG.
"""
from __future__ import annotations

import json
import math
import os
import re
import uuid
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Optional


class WorkoutError(ValueError):
    pass


@dataclass
class Segment:
    kind: str            # steady | ramp | free
    duration: float      # seconds
    start: float = 0.0   # fraction of FTP at segment start
    end: float = 0.0     # fraction of FTP at segment end
    cadence: Optional[int] = None
    label: str = ""

    def target(self, t: float) -> Optional[float]:
        """Target as FTP fraction at t seconds into the segment (None = free ride)."""
        if self.kind == "free":
            return None
        if self.kind == "steady" or self.duration <= 0:
            return self.start
        f = max(0.0, min(1.0, t / self.duration))
        return self.start + (self.end - self.start) * f


def _f(el, *names, default=None):
    for n in names:
        for k, v in el.attrib.items():
            if k.lower() == n.lower():
                try:
                    x = float(v)
                except ValueError:
                    continue
                if math.isfinite(x):        # NaN / inf would blow up TSS and durations
                    return x
    return default


def _cad(el) -> Optional[int]:
    c = _f(el, "Cadence", "CadenceLow")
    return int(c) if c else None


def parse_zwo(data: bytes | str) -> dict:
    """A Zwift .zwo as a workout dict. Anything wrong with the file is a WorkoutError (an
    absurd number must not stop a folder import half-way or turn an upload into a 500)."""
    try:
        return _parse_zwo(data)
    except WorkoutError:
        raise
    except (ValueError, OverflowError, TypeError, ArithmeticError) as e:
        raise WorkoutError(f"Not a usable .zwo file: {e}") from None


def _parse_zwo(data: bytes | str) -> dict:
    if isinstance(data, (bytes, bytearray, memoryview)):  # aiohttp uploads are bytearray
        data = bytes(data).decode("utf-8", errors="replace")
    try:
        root = ET.fromstring(data.lstrip("﻿").strip())
    except ET.ParseError as e:
        raise WorkoutError(f"Not a valid .zwo file: {e}") from None
    if root.tag.lower() != "workout_file":
        raise WorkoutError("Not a .zwo workout (missing <workout_file>)")

    def text(tag: str) -> str:
        for el in root:
            if el.tag.lower() == tag.lower() and el.text:
                return el.text.strip()
        return ""

    sport = text("sportType").lower()
    if sport and sport != "bike":
        raise WorkoutError(f"Only bike workouts are supported (this one is '{sport}')")

    body = next((el for el in root if el.tag.lower() == "workout"), None)
    if body is None:
        raise WorkoutError("The file has no <workout> section")

    segs: list[Segment] = []
    for el in body:
        tag = el.tag.lower()
        dur = _f(el, "Duration", default=0.0) or 0.0
        cad = _cad(el)
        if tag in ("warmup", "cooldown", "ramp"):
            lo = _f(el, "PowerLow", "Power", default=0.5)
            hi = _f(el, "PowerHigh", "Power", default=lo)
            segs.append(Segment("ramp", dur, lo, hi, cad, {"warmup": "Warm up", "cooldown": "Cool down"}.get(tag, "Ramp")))
        elif tag in ("steadystate", "solidstate"):
            p = _f(el, "Power", "PowerLow", default=0.6)
            segs.append(Segment("steady", dur, p, p, cad))
        elif tag == "intervalst":
            reps = int(_f(el, "Repeat", default=1) or 1)
            on_d, off_d = _f(el, "OnDuration", default=60), _f(el, "OffDuration", default=60)
            on_p, off_p = _f(el, "OnPower", "PowerHigh", default=1.0), _f(el, "OffPower", "PowerLow", default=0.5)
            on_c = _f(el, "Cadence"); off_c = _f(el, "CadenceResting")
            for i in range(reps):
                segs.append(Segment("steady", on_d, on_p, on_p, int(on_c) if on_c else None, f"Interval {i + 1}/{reps}"))
                off_label = "Recover" if off_p < on_p else f"Surge {i + 1}/{reps}"
                segs.append(Segment("steady", off_d, off_p, off_p, int(off_c) if off_c else None, off_label))
        elif tag in ("freeride", "maxeffort"):
            segs.append(Segment("free", dur, 0, 0, cad, "Free ride" if tag == "freeride" else "Max effort"))
        # textevent and unknown tags are ignored
    segs = [s for s in segs if s.duration > 0]
    if not segs:
        raise WorkoutError("The workout has no segments")
    tags = [t.get("name", "").strip() for el in root if el.tag.lower() == "tags"
            for t in el if t.tag.lower() == "tag" and t.get("name")]
    return {
        "name": text("name") or "Workout",
        "category": tags[0] if tags else "",
        "tss": estimate_tss(segs),
        "description": text("description"),
        "author": text("author"),
        "duration_s": sum(s.duration for s in segs),
        "segments": [asdict(s) for s in segs],
    }


def estimate_tss(segs) -> int:
    """Planned training stress: sum of time x intensity^2 (TSS = 100 for an hour at FTP).
    Free-ride segments count as 0.75 FTP, max efforts as FTP."""
    total = 0.0
    for s in segs:
        if s.kind == "free":
            i2 = 1.0 if s.label == "Max effort" else 0.75 ** 2
        else:   # mean of p^2 over a linear ramp (steady: lo == hi)
            i2 = (s.start * s.start + s.start * s.end + s.end * s.end) / 3
        total += s.duration * i2
    return round(total / 3600 * 100)


def _with_derived(w: dict) -> dict:
    """Fill in fields that workouts saved by older versions don't have."""
    if "tss" not in w or "category" not in w:
        segs = [Segment(**s) for s in w.get("segments", [])]
        w.setdefault("tss", estimate_tss(segs))
        w.setdefault("category", "")
    return w


class Workout:
    def __init__(self, data: dict):
        self.data = data
        self.id = data.get("id", "")
        self.name = data["name"]
        self.segments = [Segment(**s) for s in data["segments"]]
        self.duration = sum(s.duration for s in self.segments)

    def at(self, t: float) -> tuple[int, Optional[Segment], float]:
        """(index, segment, seconds into segment) at workout time t; index -1 when done."""
        acc = 0.0
        for i, s in enumerate(self.segments):
            if t < acc + s.duration:
                return i, s, t - acc
            acc += s.duration
        return -1, None, 0.0


# ---------------------------------------------------------------- storage --

_ID_RE = re.compile(r"^[a-z0-9_-]{3,64}$")
BUILTIN_DIR = Path(__file__).parent / "workouts"


class WorkoutStore:
    """User workouts (``~/.openride/workouts``) plus the bundled ones."""

    def __init__(self, directory: Path):
        self.dir = directory

    def _path(self, wid: str) -> Path:
        if not _ID_RE.match(wid):
            raise KeyError(wid)
        return self.dir / f"{wid}.json"

    def add(self, data: bytes | str, source: str = "") -> dict:
        """Import a .zwo; its text is kept next to the parsed workout for the editor."""
        return self.save(data, source=source)

    def save(self, zwo: bytes | str, wid: Optional[str] = None, source: str = "") -> dict:
        """Store a .zwo as a new user workout, or replace user workout ``wid``."""
        w = parse_zwo(zwo)
        if wid is not None and (wid.startswith("builtin-") or not self._path(wid).exists()):
            raise KeyError(wid)
        w["id"] = wid or uuid.uuid4().hex[:10]
        w["source"] = source
        raw = zwo.encode("utf-8") if isinstance(zwo, str) else bytes(zwo)
        for path, payload in ((self._path(w["id"]).with_suffix(".zwo"), raw),
                              (self._path(w["id"]), json.dumps(w).encode("utf-8"))):
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_bytes(payload)
            os.replace(tmp, path)
        return w

    def zwo(self, wid: str) -> Optional[bytes]:
        """The .zwo text a workout was made from (None for imports saved by older versions)."""
        if wid.startswith("builtin-"):
            stem = wid[len("builtin-"):]
            p = BUILTIN_DIR / f"{stem}.zwo"
            if not _ID_RE.match(stem) or not p.is_file():
                raise KeyError(wid)
            return p.read_bytes()
        p = self._path(wid)
        if not p.exists():
            raise KeyError(wid)
        z = p.with_suffix(".zwo")
        return z.read_bytes() if z.exists() else None

    def _builtin(self) -> list[dict]:
        out = []
        for p in sorted(BUILTIN_DIR.glob("*.zwo")):
            try:
                w = parse_zwo(p.read_bytes())
            except WorkoutError:
                continue
            w["id"] = "builtin-" + p.stem
            w["builtin"] = True
            out.append(w)
        return out

    def get(self, wid: str) -> dict:
        for w in self._builtin():
            if w["id"] == wid:
                return w
        p = self._path(wid)
        if not p.exists():
            raise KeyError(wid)
        return _with_derived(json.loads(p.read_text(encoding="utf-8")))

    def delete(self, wid: str) -> None:
        if wid.startswith("builtin-"):
            raise KeyError(wid)
        p = self._path(wid)
        for f in (p, p.with_suffix(".zwo")):
            if f.exists():
                f.unlink()

    def list(self) -> list[dict]:
        user = []
        for p in sorted(self.dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
            try:
                user.append(_with_derived(json.loads(p.read_text(encoding="utf-8"))))
            except ValueError:
                continue
        return user + self._builtin()

    def sources(self) -> set[str]:
        return {w.get("source", "") for w in self.list()}


def zwift_workout_dirs() -> list[Path]:
    """Where Zwift keeps the user's custom workouts (Documents/Zwift/Workouts/<id>/*.zwo)."""
    cands = [Path.home() / "Documents" / "Zwift" / "Workouts",
             Path.home() / "OneDrive" / "Documents" / "Zwift" / "Workouts"]
    up = os.environ.get("USERPROFILE")
    if up:
        cands.append(Path(up) / "Documents" / "Zwift" / "Workouts")
    # WSL: look at the Windows user folders as well
    for base in Path("/mnt/c/Users").glob("*") if Path("/mnt/c/Users").exists() else []:
        cands.append(base / "Documents" / "Zwift" / "Workouts")
        cands.append(base / "OneDrive" / "Documents" / "Zwift" / "Workouts")
    seen, out = set(), []
    for c in cands:
        try:
            if c.is_dir() and c.resolve() not in seen:
                seen.add(c.resolve())
                out.append(c)
        except OSError:
            continue
    return out


def import_zwift_folder(store: WorkoutStore, extra: Optional[Path] = None) -> list[tuple[str, str]]:
    """Import every .zwo not already imported. Returns [(file, result)]."""
    dirs = ([extra] if extra else []) + zwift_workout_dirs()
    done = store.sources()
    results = []
    for d in dirs:
        for f in sorted(d.rglob("*.zwo")):
            key = str(f)
            if key in done:
                continue
            try:
                w = store.add(f.read_bytes(), source=key)
                results.append((key, f"imported '{w['name']}'"))
            except (OSError, WorkoutError) as e:
                results.append((key, f"skipped: {e}"))
    return results
