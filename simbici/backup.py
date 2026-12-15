"""Backup and restore of everything in the simbici home folder, as one .zip file.

A backup holds ``manifest.json`` (format, simbici version, when, and every file with its size,
modification time and sha256) and the files themselves under ``data/``, by their path in the
home folder. What goes in is a fixed list (``USER_FILES`` / ``USER_DIRS``): settings, rides,
routes, workouts, the training plan and FTP history, goals & achievements, rider profiles and
your own rider model. Caches (map tiles, elevation, OpenStreetMap, routing, the training
index) are left out: simbici fetches or rebuilds them. API keys and sign-ins (``SECRET_*``)
are left out too unless asked for.

Restoring checks the whole file first (format version, paths, sizes, file count, symlinks,
hashes) and only ever writes the paths of that same list. Two modes:

* ``merge``: what is here stays; what the backup has and this home lacks is added. A file
  present on both sides with a different content is a conflict: ``newer`` keeps the newer one
  (by modification time), ``both`` keeps this one and adds the backup's route or workout under
  a new id (other files can't be doubled: this one is kept). Settings merge field by field
  (fields still at their default take the backup's), FTP history and earned achievements are
  united.
* ``replace``: the current data is first moved to ``before-restore-<time>/`` in the home
  folder (never deleted), then the backup is written. API keys and sign-ins that the backup
  doesn't carry are kept from this computer.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import tempfile
import time
import uuid
import zipfile
import zlib
from dataclasses import asdict
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Iterable, Optional

from . import __version__, config, names

FORMAT = names.NAME + "-backup"
# The manifest's "format" is written with the name from before the rename (names.wire), so an
# older version can still restore a new backup; both spellings are read.
FORMATS = names.both(FORMAT)
VERSION_KEY = names.NAME + "_version"         # the old manifests' key is read too (names.first)
FORMAT_VERSION = 1
MANIFEST = "manifest.json"
PREFIX = "data/"

# limits on a backup being restored (module level so tests can lower them)
MAX_ZIP_BYTES = 4 << 30          # the uploaded file
MAX_TOTAL_BYTES = 8 << 30        # everything in it, uncompressed
MAX_FILE_BYTES = 2 << 30         # one file, uncompressed
MAX_FILES = 100_000
MAX_MANIFEST_BYTES = 64 << 20
MAX_RATIO = 250                  # uncompressed / compressed, for entries over RATIO_FLOOR
RATIO_FLOOR = 1 << 20

USER_FILES = ("settings.json", "plan.json", "motivation.json", "profiles.json", "training/ftp.json")
USER_DIRS = ("routes", "activities", "workouts", "models")
# API tokens and sign-ins: Strava OAuth, simbici accounts, race server keys, paired phones
SECRET_FILES = ("strava_token.json", "account.json", "race_tokens.json", "companion.json")
SECRET_SETTINGS = ("strava_client_secret", "intervals_api_key", "mapillary_token", "google_maps_key",
                   "cesium_ion_token", "network_pin", "network_secret", "race_create_key", "group_code",
                   "join_code")
# routes and workouts with a conflicting id can be kept twice (under a new id)
RENAMEABLE = ("routes", "workouts")
_PART = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.\- ]{0,127}$")
_SKIP = re.compile(r"\.(part|tmp)$")
AUTO_NAME = re.compile(r"^(?:%s)-backup-\d{8}-\d{6}\.zip$" % "|".join(names.both(names.NAME)))   # older ones keep rotating
AUTO_EVERY_S = 7 * 86400


class BackupError(Exception):
    pass


def _home(home: Optional[Path]) -> Path:
    return Path(home) if home is not None else config.home()


def allowed(rel: str, secrets: bool = True) -> bool:
    """May ``rel`` (a home-relative POSIX path) be written by a restore?"""
    parts = rel.split("/")
    if not parts or any(not _PART.match(p) or p in (".", "..") or _windows_unsafe(p) for p in parts):
        return False
    if rel in USER_FILES or (secrets and rel in SECRET_FILES):
        return True
    if parts[0] in USER_DIRS and len(parts) >= 2:
        return parts[0] == "models" or len(parts) == 2     # models may have texture folders
    return False


_WINDOWS_DEVICES = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$",
                    *(f"{d}{n}" for d in ("COM", "LPT") for n in "123456789")}


def _windows_unsafe(part: str) -> bool:
    """A name Windows would treat as a device (NUL, COM1.json) or silently change (a trailing
    dot or space), so the file written would not be the one the backup meant."""
    return part.endswith((".", " ")) or part.split(".")[0].rstrip(" ").upper() in _WINDOWS_DEVICES


def _kind(rel: str) -> str:
    return rel.split("/")[0] if "/" in rel else rel


# ----------------------------------------------------------------- making --

def collect(home: Optional[Path] = None, include_secrets: bool = False) -> list[str]:
    """The home-relative paths a backup takes, sorted."""
    h = _home(home)
    out = []
    names = list(USER_FILES) + (list(SECRET_FILES) if include_secrets else [])
    for n in names:
        p = h / n
        if p.is_file() and not p.is_symlink():
            out.append(n)
    for d in USER_DIRS:
        root = h / d
        if not root.is_dir() or root.is_symlink():
            continue
        for p in root.rglob("*"):
            if p.is_symlink() or not p.is_file() or _SKIP.search(p.name):
                continue
            rel = p.relative_to(h).as_posix()
            if allowed(rel):
                out.append(rel)
    return sorted(out)


def _settings_bytes(path: Path, include_secrets: bool) -> bytes:
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    if not isinstance(d, dict):
        d = {}
    if not include_secrets:
        for k in SECRET_SETTINGS:
            d.pop(k, None)
    return json.dumps(d, indent=2).encode()


def counts(paths: Iterable[str]) -> dict:
    """What a list of home-relative paths amounts to, for people."""
    c = {"activities": 0, "routes": 0, "workouts": 0, "models": 0, "settings": False, "plan": False,
         "goals": False, "ftp_history": False, "profiles": False, "tokens": 0}
    for rel in paths:
        k = _kind(rel)
        if k in ("activities", "routes", "workouts") and rel.endswith(".json"):
            c[k] += 1
        elif k == "models":
            c["models"] += 1
        elif rel == "settings.json":
            c["settings"] = True
        elif rel == "plan.json":
            c["plan"] = True
        elif rel == "motivation.json":
            c["goals"] = True
        elif rel == "training/ftp.json":
            c["ftp_history"] = True
        elif rel == "profiles.json":
            c["profiles"] = True
        elif rel in SECRET_FILES:
            c["tokens"] += 1
    return c


def create(dest: Path, include_secrets: bool = False, home: Optional[Path] = None) -> dict:
    """Write a backup of ``home`` to ``dest`` (via a .part file). Returns the manifest."""
    h = _home(home)
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    files = []
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as zf:
            for rel in collect(h, include_secrets):
                p = h / rel
                try:
                    st = p.stat()
                except OSError:
                    continue      # removed meanwhile
                info = zipfile.ZipInfo(PREFIX + rel, time.localtime(max(st.st_mtime, 315532800))[:6])
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = (stat.S_IFREG | 0o600) << 16
                sha, size = hashlib.sha256(), 0
                with zf.open(info, "w", force_zip64=True) as out:
                    if rel == "settings.json":
                        data = _settings_bytes(p, include_secrets)
                        out.write(data)
                        sha.update(data)
                        size = len(data)
                    else:
                        try:
                            with open(p, "rb") as f:
                                while chunk := f.read(1 << 20):
                                    out.write(chunk)
                                    sha.update(chunk)
                                    size += len(chunk)
                        except OSError:
                            pass   # unreadable: an empty entry, listed as such
                files.append({"path": rel, "size": size, "sha256": sha.hexdigest(), "mtime": round(st.st_mtime, 3)})
            manifest = {"format": names.wire(FORMAT), "format_version": FORMAT_VERSION, VERSION_KEY: __version__,
                        "created": datetime.now().astimezone().isoformat(timespec="seconds"),
                        "include_secrets": bool(include_secrets),
                        "counts": counts(f["path"] for f in files), "files": files}
            zf.writestr(MANIFEST, json.dumps(manifest, indent=1))
        os.replace(tmp, dest)
    finally:
        if tmp.exists():
            tmp.unlink()
    return manifest


def default_name(now: Optional[float] = None) -> str:
    return time.strftime(FORMAT + "-%Y%m%d-%H%M%S.zip", time.localtime(now or time.time()))


# --------------------------------------------------------------- checking --

def _bad_name(name: str) -> Optional[str]:
    """Why a name in a backup (a zip entry or a manifest path) is refused, or None. The same on
    every OS: a Windows path (C:\\x, \\\\server\\share, ..\\x) is refused on a Mac too, and
    Python's zipfile on Windows turning backslashes into slashes still ends up refused."""
    if not name or "\\" in name or "\x00" in name:
        return "a bad file name"
    if name.startswith("/") or re.match(r"^[A-Za-z]:", name):
        return "an absolute path"
    if ":" in name:                       # C:x, or an NTFS stream (x.json:hidden)
        return "a bad file name"
    parts = PurePosixPath(name).parts
    if any(p in ("..", ".") for p in name.split("/")) or not parts:
        return "a path that leaves its folder"
    return None


def _read_entry(zf: zipfile.ZipFile, info: zipfile.ZipInfo, sink=None) -> tuple[str, int]:
    """sha256 and size of an entry, read with a hard cap on what comes out of it (whatever
    its header says)."""
    sha, n = hashlib.sha256(), 0
    cap = min(MAX_FILE_BYTES, info.file_size)
    with zf.open(info) as f:
        while True:
            chunk = f.read(1 << 20)
            if not chunk:
                break
            n += len(chunk)
            if n > cap:
                raise BackupError(f"{info.filename} is bigger than it says")
            sha.update(chunk)
            if sink is not None:
                sink.write(chunk)
    return sha.hexdigest(), n


def check(path: Path, hashes: bool = True) -> dict:
    """Validate a backup file. Returns its manifest (with ``entries``: path -> file info)
    or raises BackupError saying what is wrong."""
    path = Path(path)
    try:
        if path.stat().st_size > MAX_ZIP_BYTES:
            raise BackupError("the file is too big")
    except OSError as e:
        raise BackupError(f"can't read the file: {e}") from e
    if not zipfile.is_zipfile(path):
        raise BackupError("not a .zip file")
    try:
        zf = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError) as e:
        raise BackupError(f"a damaged .zip file: {e}") from e
    with zf:
        infos = zf.infolist()
        if len(infos) > MAX_FILES + 1:
            raise BackupError(f"too many files in it (over {MAX_FILES})")
        seen, total = set(), 0
        for i in infos:
            why = _bad_name(i.filename)
            if why:
                raise BackupError(f"it contains {why}: {i.filename[:200]!r}")
            if i.filename in seen:
                raise BackupError(f"{i.filename} is in it twice")
            seen.add(i.filename)
            mode = i.external_attr >> 16
            if stat.S_ISLNK(mode):
                raise BackupError(f"it contains a symbolic link: {i.filename}")
            if i.flag_bits & 0x1:
                raise BackupError("it is encrypted")
            if i.is_dir():
                continue
            if i.file_size > MAX_FILE_BYTES:
                raise BackupError(f"{i.filename} is too big")
            if i.file_size > RATIO_FLOOR and i.file_size > MAX_RATIO * max(1, i.compress_size):
                raise BackupError(f"{i.filename} expands too much (a zip bomb?)")
            total += i.file_size
            if total > MAX_TOTAL_BYTES:
                raise BackupError("it expands to too much data")
        if MANIFEST not in seen:
            raise BackupError("no manifest.json: not a simbici backup")
        mi = zf.getinfo(MANIFEST)
        if mi.file_size > MAX_MANIFEST_BYTES:
            raise BackupError("manifest.json is too big")
        try:
            raw = zf.read(MANIFEST)
            if len(raw) > MAX_MANIFEST_BYTES:
                raise BackupError("manifest.json is too big")
            man = json.loads(raw)
        except (ValueError, zipfile.BadZipFile, OSError) as e:
            raise BackupError(f"manifest.json can't be read: {e}") from e
        if not isinstance(man, dict) or man.get("format") not in FORMATS:
            raise BackupError("not a simbici backup")
        v = man.get("format_version")
        if not isinstance(v, int) or isinstance(v, bool) or v < 1:
            raise BackupError("the backup's format version is missing")
        if v > FORMAT_VERSION:
            raise BackupError(f"made by a newer simbici (backup format {v}); update simbici to restore it")
        files = man.get("files")
        if not isinstance(files, list):
            raise BackupError("manifest.json lists no files")
        entries, listed = {}, set()
        for f in files:
            if not isinstance(f, dict) or not isinstance(f.get("path"), str) or not isinstance(f.get("sha256"), str):
                raise BackupError("manifest.json has a bad file entry")
            rel = f["path"]
            if _bad_name(rel) or rel in listed:
                raise BackupError(f"manifest.json has a bad path: {rel[:200]!r}")
            listed.add(rel)
            name = PREFIX + rel
            if name not in seen:
                raise BackupError(f"{rel} is listed but missing")
            info = zf.getinfo(name)
            if info.is_dir() or (isinstance(f.get("size"), int) and f["size"] != info.file_size):
                raise BackupError(f"{rel}: its size doesn't match the manifest")
            entries[rel] = {"info": info, "sha256": f["sha256"].lower(),
                            "mtime": float(f["mtime"]) if isinstance(f.get("mtime"), (int, float)) else None}
        extra = [n for n in seen if n != MANIFEST and not n.endswith("/")
                 and (not n.startswith(PREFIX) or n[len(PREFIX):] not in listed)]
        if extra:
            raise BackupError(f"{extra[0]} is not in the manifest")
        if hashes:
            for rel, e in entries.items():
                try:
                    digest, _ = _read_entry(zf, e["info"])
                except (zipfile.BadZipFile, OSError, EOFError, zlib.error) as ex:
                    raise BackupError(f"{rel} is damaged: {ex}") from ex
                if digest != e["sha256"]:
                    raise BackupError(f"{rel} is damaged (its checksum doesn't match)")
    man["entries"] = entries
    man["ignored"] = sorted(rel for rel in entries if not allowed(rel))
    return man


# --------------------------------------------------------------- planning --

def _file_sha(p: Path) -> Optional[str]:
    try:
        h = hashlib.sha256()
        with open(p, "rb") as f:
            while chunk := f.read(1 << 20):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


def _groups(rels: Iterable[str]) -> dict[str, list[str]]:
    """Files that belong together (a ride's .json and .tcx, a workout's .json and .zwo) by
    folder/stem; everything else on its own."""
    out: dict[str, list[str]] = {}
    for rel in rels:
        k = _kind(rel)
        key = rel.rsplit(".", 1)[0] if k in ("activities", "routes", "workouts") else rel
        out.setdefault(key, []).append(rel)
    return out


MERGED = ("settings.json", "training/ftp.json", "motivation.json")   # merged, never a conflict


def plan(man: dict, home: Optional[Path] = None) -> dict:
    """Compare a checked backup with ``home``: per file group, "new", "same" or "conflict"."""
    h = _home(home)
    entries = man["entries"]
    usable = [r for r in entries if allowed(r)]
    out = {"new": [], "same": [], "conflict": [], "merged": []}
    for key, rels in sorted(_groups(usable).items()):
        if rels[0] in MERGED:
            (out["merged"] if (h / rels[0]).exists() else out["new"]).append(key)
            continue
        here = [r for r in rels if (h / r).exists()]
        if not here:
            out["new"].append(key)
        elif all(_file_sha(h / r) == entries[r]["sha256"] for r in here):
            out["same"].append(key)
        else:
            out["conflict"].append(key)
    return out


def current(home: Optional[Path] = None) -> dict:
    """Counts of what is in ``home`` now (what replace mode moves aside)."""
    return counts(collect(home, include_secrets=True))


def preview(path: Path, home: Optional[Path] = None) -> dict:
    """What a backup holds and what restoring it would do here."""
    return preview_of(check(path), home)


def preview_of(man: dict, home: Optional[Path] = None) -> dict:
    p = plan(man, home)
    return {"format_version": man["format_version"], VERSION_KEY: names.first(man, VERSION_KEY),
            "created": man.get("created"), "include_secrets": bool(man.get("include_secrets")),
            "counts": counts(r for r in man["entries"] if allowed(r)), "current": current(home),
            "new": len(p["new"]), "same": len(p["same"]), "conflicts": len(p["conflict"]),
            "conflict_items": p["conflict"][:50], "merged": p["merged"], "ignored": man["ignored"][:50]}


# -------------------------------------------------------------- restoring --

def _extract(zf: zipfile.ZipFile, e: dict, dest: Path) -> None:
    """Write one entry to dest via a temp file, checking its hash before it lands."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f".{dest.name}.{uuid.uuid4().hex[:6]}.restore")
    try:
        with open(tmp, "wb") as f:
            digest, _ = _read_entry(zf, e["info"], f)
        if digest != e["sha256"]:
            raise BackupError(f"{dest.name} is damaged (its checksum doesn't match)")
        if e.get("mtime"):
            os.utime(tmp, (e["mtime"], e["mtime"]))
        os.replace(tmp, dest)
    finally:
        if tmp.exists():
            tmp.unlink()


def _write_json(dest: Path, data) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    os.replace(tmp, dest)


def _load_json(p: Path):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _clean_settings(d: dict) -> dict:
    """Pass settings through Settings.update one by one: a bad value is dropped, not fatal."""
    s = config.Settings()
    for k, v in d.items():
        try:
            s.update({k: v})
        except (TypeError, ValueError, AttributeError):
            pass
    return asdict(s)


def merge_settings(here: Optional[dict], backup: dict) -> dict:
    """Field by field: what you changed here stays; what is still at its default takes the
    backup's value."""
    defaults = asdict(config.Settings())
    here = here if isinstance(here, dict) else {}
    out = dict(here)
    for k, v in backup.items():
        if k not in defaults:
            continue
        if k not in here or here[k] == defaults[k] or here[k] in ("", {}, None):
            out[k] = v
    return out


def merge_ftp(here, backup) -> dict:
    here = here if isinstance(here, dict) else {}
    backup = backup if isinstance(backup, dict) else {}
    changes = [c for c in (here.get("changes") or []) if isinstance(c, dict)]
    keys = {(c.get("at"), c.get("from"), c.get("to")) for c in changes}
    for c in backup.get("changes") or []:
        if isinstance(c, dict) and (c.get("at"), c.get("from"), c.get("to")) not in keys:
            changes.append(c)
    changes.sort(key=lambda c: float(c.get("at") or 0) if isinstance(c.get("at"), (int, float)) else 0)
    return {"changes": changes, "dismissed": here.get("dismissed", backup.get("dismissed"))}


def merge_motivation(here, backup):
    if not isinstance(here, dict) or here.get("version") != (backup or {}).get("version"):
        return backup if not isinstance(here, dict) else here
    out = dict(here)
    earned = dict(backup.get("earned") or {})
    earned.update(here.get("earned") or {})        # this computer's date wins for one earned twice
    out["earned"] = earned
    g = here.get("goals") or {}
    if not (g.get("week") or g.get("month")) and isinstance(backup.get("goals"), dict):
        out["goals"] = backup["goals"]
    out.pop("new", None)                           # not a first run any more
    return out


def _new_id(kind: str, h: Path) -> str:
    while True:
        nid = uuid.uuid4().hex[:10]
        if not (h / kind / f"{nid}.json").exists():
            return nid


def _restore_renamed(zf, entries: dict, rels: list[str], h: Path) -> str:
    """A route / workout kept twice: the backup's copy under a new id."""
    kind = _kind(rels[0])
    nid = _new_id(kind, h)
    for rel in rels:
        ext = rel.rsplit(".", 1)[1]
        dest = h / kind / f"{nid}.{ext}"
        if ext == "json":
            with tempfile.TemporaryDirectory(dir=h) as td:
                t = Path(td) / "x.json"
                _extract(zf, entries[rel], t)
                d = _load_json(t)
            if not isinstance(d, dict):
                raise BackupError(f"{rel} is not a valid file")
            d["id"] = nid
            if isinstance(d.get("name"), str):
                d["name"] = d["name"] + " (backup)"
            _write_json(dest, d)
            if entries[rel].get("mtime"):
                os.utime(dest, (entries[rel]["mtime"], entries[rel]["mtime"]))
        else:
            _extract(zf, entries[rel], dest)
    return nid


def _apply(zf, man: dict, h: Path, conflicts: str, rep: dict, secrets_from: Optional[Path] = None) -> None:
    entries = man["entries"]
    usable = [r for r in entries if allowed(r)]
    for key, rels in sorted(_groups(usable).items()):
        first = rels[0]
        if first == "settings.json":
            with tempfile.TemporaryDirectory(dir=h) as td:
                t = Path(td) / "s.json"
                _extract(zf, entries[first], t)
                b = _load_json(t)
            if not isinstance(b, dict):
                raise BackupError("settings.json in the backup is not valid")
            here = _load_json(h / first)
            merged = merge_settings(here, b) if here is not None else dict(b)
            if secrets_from is not None:     # replace: keep this computer's keys the backup lacks
                old = _load_json(secrets_from) or {}
                for k in SECRET_SETTINGS:
                    if k not in b and k in old:
                        merged[k] = old[k]
            _write_json(h / first, _clean_settings(merged))
            rep["settings"] = True
            continue
        if first in ("training/ftp.json", "motivation.json") and (h / first).exists():
            with tempfile.TemporaryDirectory(dir=h) as td:
                t = Path(td) / "m.json"
                _extract(zf, entries[first], t)
                b = _load_json(t)
            here = _load_json(h / first)
            _write_json(h / first, merge_ftp(here, b) if first == "training/ftp.json" else merge_motivation(here, b))
            rep["merged"] += 1
            continue
        here = [r for r in rels if (h / r).exists()]
        if not here:
            for r in rels:
                _extract(zf, entries[r], h / r)
            rep["added"] += 1
            continue
        if all(_file_sha(h / r) == entries[r]["sha256"] for r in here):
            for r in rels:
                if r not in here:
                    _extract(zf, entries[r], h / r)
            rep["same"] += 1
            continue
        if conflicts == "both" and _kind(first) in RENAMEABLE:
            _restore_renamed(zf, entries, rels, h)
            rep["kept_both"] += 1
            continue
        theirs = max((entries[r].get("mtime") or 0) for r in rels)
        mine = max((h / r).stat().st_mtime for r in here)
        if conflicts == "newer" and theirs > mine:
            for r in rels:
                _extract(zf, entries[r], h / r)
            rep["replaced"] += 1
        else:
            rep["kept"] += 1


MOVED = USER_FILES + SECRET_FILES + USER_DIRS + ("training",)


def _move_aside(h: Path) -> Path:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    dest = h / f"before-restore-{stamp}"
    n = 1
    while dest.exists():
        n += 1
        dest = h / f"before-restore-{stamp}-{n}"
    dest.mkdir()
    for name in MOVED:
        src = h / name
        if name == "training/ftp.json" or not (src.exists() or src.is_symlink()):
            continue       # (training/ moves as a whole)
        target = dest / name
        target.parent.mkdir(parents=True, exist_ok=True)
        os.replace(src, target)
    return dest


def _move_back(h: Path, aside: Path) -> None:
    """A replace that failed half way: what it wrote goes to aside/partial-restore, the old
    data comes back."""
    partial = aside / "partial-restore"
    for name in MOVED:
        if name == "training/ftp.json":
            continue
        src = h / name
        if src.exists():
            (partial / name).parent.mkdir(parents=True, exist_ok=True)
            os.replace(src, partial / name)
        old = aside / name
        if old.exists():
            os.replace(old, src)


def restore(path: Path, mode: str = "merge", conflicts: str = "newer", home: Optional[Path] = None,
            man: Optional[dict] = None) -> dict:
    """Restore a backup into ``home``. Returns a report: counts of file groups added, the same,
    replaced (newer), kept (this computer's), kept both; where replace mode moved the old data."""
    if mode not in ("merge", "replace"):
        raise BackupError("mode is merge or replace")
    if conflicts not in ("newer", "both"):
        raise BackupError("conflicts are newer or both")
    h = _home(home)
    man = man or check(path)
    rep = {"mode": mode, "added": 0, "same": 0, "replaced": 0, "kept": 0, "kept_both": 0, "merged": 0,
           "settings": False, "moved_to": None, "ignored": man["ignored"]}
    with zipfile.ZipFile(path) as zf:
        if mode == "replace":
            aside = _move_aside(h)
            rep["moved_to"] = str(aside)
            try:
                _apply(zf, man, h, conflicts, rep, secrets_from=aside / "settings.json")
                for name in SECRET_FILES:           # sign-ins the backup doesn't carry stay
                    if name not in man["entries"] and (aside / name).is_file() and not (h / name).exists():
                        shutil.copy2(aside / name, h / name)
                if "settings.json" not in man["entries"] and (aside / "settings.json").is_file():
                    shutil.copy2(aside / "settings.json", h / "settings.json")
            except BaseException:
                _move_back(h, aside)
                raise
        else:
            _apply(zf, man, h, conflicts, rep)
    idx = h / "training" / "index.json"     # a cache: rebuilt from the rides on next use
    if idx.exists():
        idx.unlink()
    return rep


# ------------------------------------------------------------ automatic --

def auto_backup(folder: Path, keep: int, home: Optional[Path] = None, now: Optional[float] = None,
                every_s: float = AUTO_EVERY_S) -> Optional[Path]:
    """Weekly backups: make one in ``folder`` if the newest there is older than a week, then
    keep only the newest ``keep`` (only files named like ours are ever removed). Never with
    API keys. Returns the new file, or None when none was due."""
    folder = Path(folder).expanduser()
    if not folder.is_absolute():
        raise BackupError("the backup folder must be a full path")
    folder.mkdir(parents=True, exist_ok=True)
    now = now or time.time()
    mine = sorted((p for p in folder.iterdir() if AUTO_NAME.match(p.name) and p.is_file()), key=lambda p: p.name)
    made = None
    if not mine or now - _stamp(mine[-1].name) >= every_s:
        made = folder / default_name(now)
        create(made, include_secrets=False, home=home)
        if made not in mine:
            mine.append(made)
    for old in mine[:-max(1, int(keep))]:
        old.unlink()
    return made


def _stamp(name: str) -> float:
    """When an automatic backup was made, from its name (its file date may be copied around)."""
    try:
        return time.mktime(time.strptime(name.split("-backup-", 1)[1][:-4], "%Y%m%d-%H%M%S"))
    except ValueError:
        return 0.0


def last_auto(folder: str) -> Optional[float]:
    try:
        f = Path(folder).expanduser()
        times = [_stamp(p.name) for p in f.iterdir() if AUTO_NAME.match(p.name)]
        return max(times) if times else None
    except OSError:
        return None

