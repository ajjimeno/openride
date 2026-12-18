"""Rider profiles: who is racing (name, weight, FTP, category, kit), from one pluggable store.

Every part of simbici that needs to know about a rider (the race server signing riders up,
bots taken from a club's roster, the local rider's own entry) reads it through a
``ProfileStore``. The store shipped here keeps profiles in a JSON file; a database-backed
store is plugged in with ``load_store("python:package.module:factory")`` and nothing else
changes. docs/profiles-store.md is the guide for writing one.
"""
from __future__ import annotations

import importlib
import json
import math
import os
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Optional, Sequence

try:                                  # typing.Protocol: Python 3.8+
    from typing import Protocol, runtime_checkable
except ImportError:                   # pragma: no cover
    Protocol = object                 # type: ignore

    def runtime_checkable(c):         # type: ignore
        return c

PROFILE_ID = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")   # database ids (UUIDs, ints) fit
CATEGORY_ID = re.compile(r"^[A-Za-z0-9+]{1,8}$")
COLOUR = re.compile(r"^#[0-9a-fA-F]{6}$")
COUNTRY = re.compile(r"^[A-Z]{2}$")                    # ISO 3166-1 alpha-2
MAX_EXTRA_BYTES = 4096


class ProfileError(ValueError):
    """A profile that fails validation (the message says which field)."""


class ReadOnlyStore(NotImplementedError):
    """Raised by ``save`` on stores that cannot write (a database the app only reads)."""


@dataclass
class RiderProfile:
    id: str                              # stable, unique in its store; the rider's id in races
    name: str                            # shown on the road and the leaderboard (1-24 chars)
    weight_kg: float = 75.0              # rider only, 30-200
    ftp_w: int = 200                     # functional threshold power, 50-600
    bike_weight_kg: float = 8.0          # 5-25; physics uses weight_kg + bike_weight_kg
    category: Optional[str] = None       # a fixed category id ("A".."D" or an event's own);
                                         # None = from W/kg (category_for)
    country: Optional[str] = None        # ISO 3166-1 alpha-2, upper case ("AU")
    kit_primary: Optional[str] = None    # "#rrggbb"; None = a colour from the id
    kit_secondary: Optional[str] = None
    is_bot: bool = False                 # a computer-controlled rider (a club's bot roster)
    extra: dict = field(default_factory=dict)   # anything else, JSON-serialisable, ≤ 4 KB

    @property
    def wkg(self) -> float:
        return round(self.ftp_w / self.weight_kg, 2) if self.weight_kg > 0 else 0.0

    @property
    def kit(self) -> Optional[list]:
        """[primary, secondary] or None when the profile has no kit colours."""
        if not self.kit_primary:
            return None
        return [self.kit_primary, self.kit_secondary or self.kit_primary]

    def to_dict(self) -> dict:
        return {"id": self.id, "name": self.name, "weight_kg": self.weight_kg, "ftp_w": self.ftp_w,
                "bike_weight_kg": self.bike_weight_kg, "category": self.category,
                "country": self.country, "kit_primary": self.kit_primary,
                "kit_secondary": self.kit_secondary, "is_bot": self.is_bot, "extra": dict(self.extra)}

    @classmethod
    def from_dict(cls, d: Any) -> "RiderProfile":
        """Build and validate a profile (from a file, a database row or the network).
        Raises ProfileError; never returns a half-valid profile."""
        if not isinstance(d, dict):
            raise ProfileError("a profile is a JSON object")
        pid = str(d.get("id", ""))
        if not PROFILE_ID.match(pid):
            raise ProfileError("id: 1-64 letters, digits or _ . : -")
        name = " ".join(str(d.get("name") or "").split())[:24]
        if not name:
            raise ProfileError("name is required")

        def num(k, lo, hi, default):
            v = d.get(k)
            if v is None or v == "":
                return default
            try:
                v = float(v)
            except (TypeError, ValueError, OverflowError):
                raise ProfileError(f"{k}: a number") from None
            if not math.isfinite(v) or not lo <= v <= hi:
                raise ProfileError(f"{k}: between {lo} and {hi}")
            return v

        def opt(k, pattern, upper=False):
            v = d.get(k)
            if v in (None, ""):
                return None
            v = str(v).strip()
            v = v.upper() if upper else v
            if not pattern.match(v):
                raise ProfileError(f"{k}: invalid")
            return v

        extra = d.get("extra") or {}
        if not isinstance(extra, dict):
            raise ProfileError("extra: a JSON object")
        try:
            if len(json.dumps(extra)) > MAX_EXTRA_BYTES:
                raise ProfileError("extra: at most 4 KB")
        except (TypeError, ValueError, OverflowError):
            raise ProfileError("extra: JSON values only") from None
        return cls(id=pid, name=name,
                   weight_kg=round(num("weight_kg", 30, 200, 75.0), 1),
                   ftp_w=int(round(num("ftp_w", 50, 600, 200))),
                   bike_weight_kg=round(num("bike_weight_kg", 5, 25, 8.0), 1),
                   category=opt("category", CATEGORY_ID), country=opt("country", COUNTRY, upper=True),
                   kit_primary=opt("kit_primary", COLOUR), kit_secondary=opt("kit_secondary", COLOUR),
                   is_bot=bool(d.get("is_bot")), extra=extra)


def clean_profile(d: Any) -> Optional[RiderProfile]:
    """A profile received from the network, or None if it is not valid."""
    try:
        return RiderProfile.from_dict(d)
    except ProfileError:
        return None


def profile_from_settings(settings: Any, profile_id: str) -> RiderProfile:
    """The local rider as a profile, from simbici's Settings (rider_name, rider_weight_kg,
    ftp_w, bike_weight_kg). Used when the store has no profile for ``profile_id``."""
    return RiderProfile.from_dict({
        "id": profile_id, "name": (getattr(settings, "rider_name", "") or "").strip() or "Rider",
        "weight_kg": min(200, max(30, float(getattr(settings, "rider_weight_kg", 75.0)))),
        "ftp_w": min(600, max(50, int(getattr(settings, "ftp_w", 200)))),
        "bike_weight_kg": min(25, max(5, float(getattr(settings, "bike_weight_kg", 8.0)))),
    })


# ------------------------------------------------------------------ categories --
def category_for(profile: RiderProfile, categories: Sequence[Any]) -> Optional[str]:
    """The id of the category this rider belongs in.

    ``categories`` are objects (or dicts) with ``id``, ``min_wkg`` and ``max_wkg`` (None = no
    upper limit), in any order. A profile's fixed ``category`` wins when the event has it
    (case-insensitive); otherwise the first category with min_wkg <= W/kg < max_wkg; a rider
    outside every range goes in the closest one (the easiest when below them all, the
    hardest when above). None only when there are no categories."""
    def get(c, k):
        return c.get(k) if isinstance(c, dict) else getattr(c, k, None)

    cats = list(categories)
    if not cats:
        return None
    if profile.category:
        for c in cats:
            if str(get(c, "id")).lower() == profile.category.lower():
                return get(c, "id")
    w = profile.wkg
    for c in cats:
        hi = get(c, "max_wkg")
        if (get(c, "min_wkg") or 0.0) <= w < (math.inf if hi is None else hi):
            return get(c, "id")
    lo_cat = min(cats, key=lambda c: get(c, "min_wkg") or 0.0)
    hi_cat = max(cats, key=lambda c: get(c, "min_wkg") or 0.0)
    return get(lo_cat if w < (get(lo_cat, "min_wkg") or 0.0) else hi_cat, "id")


# ---------------------------------------------------------------------- stores --
@runtime_checkable
class ProfileStore(Protocol):
    """Where rider profiles come from. Implementations must be safe to call from any thread
    and quick (cache if the backing store is remote): callers are in the event loop.

    Optional (not part of the protocol check): ``verify(profile_id, credential) -> bool``,
    True when the credential proves the caller is that rider. A race server lets a sign-up
    over the network use a stored profile only when it does (docs/profiles-store.md)."""

    readonly: bool

    def get(self, profile_id: str) -> Optional[RiderProfile]:
        """One profile, or None when there is no such id."""
        ...

    def get_many(self, ids: Iterable[str]) -> dict:
        """{id: RiderProfile} for the ids that exist (missing ids are left out)."""
        ...

    def list(self, *, is_bot: Optional[bool] = None, category: Optional[str] = None,
             limit: int = 1000) -> list:
        """Profiles matching every filter given (category compares the fixed ``category``
        field, case-insensitively), sorted by name, at most ``limit``."""
        ...

    def save(self, profile: RiderProfile) -> None:
        """Insert or replace by id. Read-only stores raise ReadOnlyStore."""
        ...


class JsonProfileStore:
    """Profiles in one JSON file: ``{"version": 1, "profiles": [{...}, ...]}``.

    Invalid entries in the file are skipped (and kept, untouched, on save)."""

    readonly = False

    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.Lock()
        self._cache: Optional[dict] = None
        self._mtime: Optional[float] = None
        self._bad: list = []

    def _load(self) -> dict:
        try:
            mtime = self.path.stat().st_mtime
        except OSError:
            self._cache, self._mtime, self._bad = {}, None, []
            return self._cache
        if self._cache is not None and mtime == self._mtime:
            return self._cache
        out, bad = {}, []
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            rows = data.get("profiles", []) if isinstance(data, dict) else []
        except (OSError, ValueError):
            rows = []
        for row in rows if isinstance(rows, list) else []:
            p = clean_profile(row)
            if p is None:
                bad.append(row)
            else:
                out[p.id] = p
        self._cache, self._mtime, self._bad = out, mtime, bad
        return out

    def get(self, profile_id: str) -> Optional[RiderProfile]:
        with self._lock:
            return self._load().get(str(profile_id))

    def get_many(self, ids: Iterable[str]) -> dict:
        with self._lock:
            all_ = self._load()
            return {i: all_[i] for i in map(str, ids) if i in all_}

    def list(self, *, is_bot: Optional[bool] = None, category: Optional[str] = None,
             limit: int = 1000) -> list:
        with self._lock:
            ps = list(self._load().values())
        if is_bot is not None:
            ps = [p for p in ps if p.is_bot == is_bot]
        if category is not None:
            ps = [p for p in ps if (p.category or "").lower() == category.lower()]
        ps.sort(key=lambda p: (p.name.lower(), p.id))
        return ps[:max(0, limit)]

    def save(self, profile: RiderProfile) -> None:
        profile = RiderProfile.from_dict(profile.to_dict())    # validate before writing
        with self._lock:
            all_ = dict(self._load())
            all_[profile.id] = profile
            self.path.parent.mkdir(parents=True, exist_ok=True)
            doc = {"version": 1, "profiles": [p.to_dict() for p in all_.values()] + self._bad}
            tmp = self.path.with_suffix(".json.part")
            tmp.write_text(json.dumps(doc, indent=1), encoding="utf-8")
            os.replace(tmp, self.path)
            self._cache, self._mtime = None, None


def load_store(spec: str = "json", home: Optional[Path] = None) -> ProfileStore:
    """The profile store a setting names.

    - ``"json"`` (or empty): ``<home>/profiles.json``
    - ``"json:/path/to/profiles.json"``: that file
    - ``"python:package.module:factory"``: ``factory(home=<home>)`` from an importable module,
      returning any object with the ProfileStore methods (a database-backed store)

    ``home`` defaults to simbici's data folder (SIMBICI_HOME, ~/.simbici)."""
    if home is None:
        from .. import config
        home = config.home()
    spec = (spec or "json").strip()
    if spec == "json":
        return JsonProfileStore(Path(home) / "profiles.json")
    if spec.startswith("json:"):
        return JsonProfileStore(Path(spec[5:]).expanduser())
    if spec.startswith("python:"):
        mod, _, fn = spec[7:].rpartition(":")
        if not mod or not fn:
            raise ValueError("profile_store: python:package.module:factory")
        factory = getattr(importlib.import_module(mod), fn)
        store = factory(home=Path(home))
        missing = [m for m in ("get", "get_many", "list") if not callable(getattr(store, m, None))]
        if missing:
            raise TypeError(f"{spec} returned a store without {', '.join(missing)}")
        if not hasattr(store, "readonly"):
            try:
                store.readonly = not callable(getattr(store, "save", None))
            except AttributeError:
                pass
        return store
    raise ValueError(f"unknown profile_store {spec!r}: use json, json:PATH or python:module:factory")
