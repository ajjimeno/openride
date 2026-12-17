"""Race events: what is raced (route, format, categories, timing points), when, and by whom.

An event is created from untrusted JSON (a form in the browser, sent on to a race server),
so ``Event.create`` / ``Event.update`` validate every field and raise EventError with a
message fit to show. Events are stored one JSON file each by EventStore, next to their
results once the race is over. The race itself (engine, bots, hub) lives in the other
modules of this package; docs/racing.md is the full contract.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
import re
import secrets
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from .profiles import CATEGORY_ID, COLOUR, RiderProfile, category_for
from .protocol import EVENT_ID, LATE_JOIN_S, MAX_RACE_S, WAITING_ROOM_S

FORMATS = ("tt", "road")
VISIBILITIES = ("public", "private")   # public: on the calendar; private: an invite code
STATUSES = ("upcoming", "live", "finished", "cancelled")
DIFFICULTY = {"easy": 0.85, "normal": 1.0, "hard": 1.15}
TP_KINDS = ("sprint", "kom", "split")
KOM_CATEGORIES = ("Cat 4", "Cat 3", "Cat 2", "Cat 1", "HC")
TP_ID = re.compile(r"^[a-z0-9_-]{1,24}$")
ROUTE_ID = re.compile(r"^[a-f0-9]{6,32}$")
MAX_CATEGORIES = 8
MAX_BOTS = 200            # in the whole event
MAX_RIDERS = 500          # bots + real riders
MAX_TIMING_POINTS = 50
MAX_AHEAD_S = 366 * 86400


class EventError(ValueError):
    """Invalid event input or an action the event's state does not allow.
    ``status`` is the HTTP status a server answers with (400 bad input, 409 conflict)."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


# ---------------------------------------------------------------------- tokens --
def new_token() -> tuple[str, str]:
    """(token for the caller, hash to store). Tokens are never stored in the clear."""
    t = secrets.token_urlsafe(18)
    return t, hash_token(t)


def hash_token(token: str) -> str:
    return hashlib.sha256(str(token).encode()).hexdigest()


def check_token(token: Optional[str], stored_hash: str) -> bool:
    return bool(token and stored_hash) and hmac.compare_digest(hash_token(token), stored_hash)


# --------------------------------------------------------------------- helpers --
def _text(v: Any, n: int) -> str:
    return " ".join(str(v if v is not None else "").split())[:n]


def _num(d: dict, k: str, lo: float, hi: float, default: Optional[float] = None, what: str = "") -> Optional[float]:
    v = d.get(k)
    if v is None or v == "":
        return default
    if isinstance(v, bool):
        raise EventError(f"{what or k}: a number")
    try:
        v = float(v)
    except (TypeError, ValueError, OverflowError):
        raise EventError(f"{what or k}: a number") from None
    if not math.isfinite(v) or not lo <= v <= hi:
        raise EventError(f"{what or k}: between {lo:g} and {hi:g}")
    return v


def parse_time(v: Any) -> float:
    """A start time: unix seconds, or ISO 8601 ("2026-12-12T18:00:00Z"; no zone = UTC)."""
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        if math.isfinite(v):
            return float(v)
    elif isinstance(v, str) and v.strip():
        s = v.strip().replace("Z", "+00:00").replace("z", "+00:00")
        try:
            dt = datetime.fromisoformat(s)
        except ValueError:
            raise EventError("start_at: unix seconds or an ISO 8601 time") from None
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    raise EventError("start_at: unix seconds or an ISO 8601 time")


# ------------------------------------------------------------------ categories --
@dataclass
class Category:
    id: str                          # "A"; 1-8 letters, digits or +
    name: str                        # "A (4.0+ W/kg)"
    min_wkg: float = 0.0             # inclusive
    max_wkg: Optional[float] = None  # exclusive; None = no upper limit
    start_offset_s: int = 0          # after the gun (road: when this category starts)
    bots: int = 0                    # computer riders added to this category
    color: str = "#888888"           # name tags, leaderboard, mini map

    def to_dict(self) -> dict:
        return {"id": self.id, "name": self.name, "min_wkg": self.min_wkg, "max_wkg": self.max_wkg,
                "start_offset_s": self.start_offset_s, "bots": self.bots, "color": self.color}

    @classmethod
    def from_dict(cls, d: Any) -> "Category":
        if not isinstance(d, dict):
            raise EventError("a category is a JSON object")
        cid = str(d.get("id") or "").strip()
        if not CATEGORY_ID.match(cid):
            raise EventError("category id: 1-8 letters or digits")
        lo = _num(d, "min_wkg", 0, 15, 0.0, f"category {cid} min_wkg")
        hi = _num(d, "max_wkg", 0, 15, None, f"category {cid} max_wkg")
        if hi is not None and hi <= lo:
            raise EventError(f"category {cid}: max_wkg must be above min_wkg")
        colour = str(d.get("color") or "#888888")
        if not COLOUR.match(colour):
            raise EventError(f"category {cid} color: #rrggbb")
        return cls(id=cid, name=_text(d.get("name"), 40) or cid, min_wkg=round(lo, 2),
                   max_wkg=None if hi is None else round(hi, 2),
                   start_offset_s=int(_num(d, "start_offset_s", 0, 3600, 0, f"category {cid} start_offset_s")),
                   bots=int(_num(d, "bots", 0, 100, 0, f"category {cid} bots")), color=colour)


def default_categories(bots: int = 5) -> list[Category]:
    """A/B/C/D by W/kg (FTP / weight), the usual club split."""
    return [Category("A", "A (4.0+ W/kg)", 4.0, None, 0, bots, "#e63946"),
            Category("B", "B (3.2-4.0 W/kg)", 3.2, 4.0, 0, bots, "#2a9d8f"),
            Category("C", "C (2.5-3.2 W/kg)", 2.5, 3.2, 0, bots, "#457b9d"),
            Category("D", "D (under 2.5 W/kg)", 0.0, 2.5, 0, bots, "#ffb703")]


# --------------------------------------------------------------- timing points --
@dataclass
class TimingPoint:
    id: str                       # "sprint-1"; unique in the event
    name: str                     # "Town sign sprint"
    kind: str                     # sprint | kom | split
    distance_m: float             # from the start line of a lap, along the ridden route
    laps: list = field(default_factory=list)   # lap numbers (1-based) it counts on; [] = every lap
    kom_category: Optional[str] = None         # kom only: "Cat 4".."HC" (the points scale)

    def to_dict(self) -> dict:
        return {"id": self.id, "name": self.name, "kind": self.kind, "distance_m": self.distance_m,
                "laps": list(self.laps), "kom_category": self.kom_category}

    @classmethod
    def from_dict(cls, d: Any, lap_length_m: Optional[float] = None, laps: int = 1) -> "TimingPoint":
        if not isinstance(d, dict):
            raise EventError("a timing point is a JSON object")
        tid = str(d.get("id") or "").strip().lower()
        if not TP_ID.match(tid):
            raise EventError("timing point id: 1-24 lower-case letters, digits, _ or -")
        kind = d.get("kind")
        if kind not in TP_KINDS:
            raise EventError(f"timing point {tid} kind: sprint, kom or split")
        dist = _num(d, "distance_m", 1, 2e6, None, f"timing point {tid} distance_m")
        if dist is None:
            raise EventError(f"timing point {tid}: distance_m is required")
        if lap_length_m is not None and dist >= lap_length_m:
            raise EventError(f"timing point {tid}: past the end of the route ({lap_length_m:.0f} m)")
        on = d.get("laps") or []
        if not isinstance(on, list) or len(on) > 1000:
            raise EventError(f"timing point {tid} laps: a list of lap numbers")
        try:
            on = sorted({int(x) for x in on})
        except (TypeError, ValueError, OverflowError):
            raise EventError(f"timing point {tid} laps: a list of lap numbers") from None
        if any(not 1 <= x <= laps for x in on):
            raise EventError(f"timing point {tid} laps: between 1 and {laps}")
        kc = d.get("kom_category")
        if kind == "kom":
            kc = kc or "Cat 4"
            if kc not in KOM_CATEGORIES:
                raise EventError(f"timing point {tid} kom_category: one of {', '.join(KOM_CATEGORIES)}")
        else:
            kc = None
        return cls(id=tid, name=_text(d.get("name"), 40) or tid, kind=kind, distance_m=round(dist, 1),
                   laps=on, kom_category=kc)

    def crossings(self, lap_length_m: float, laps: int) -> list[tuple[int, float]]:
        """[(lap, race distance)] where this point is timed, in race order."""
        return [(n, round((n - 1) * lap_length_m + self.distance_m, 1))
                for n in range(1, laps + 1) if not self.laps or n in self.laps]


def auto_timing_points(points: list, fmt: str, laps: int = 1) -> list[TimingPoint]:
    """Sensible timing points for a route's [lat, lon, ele, dist] profile.

    Road race: a KOM at the top of every categorised climb (segments.find_climbs) and an
    intermediate sprint half way round a lap (routes of 10 km or more). Time trial: splits at
    a third and two thirds of a lap. They count on every lap."""
    from ..segments import find_climbs
    if len(points) < 2:
        return []
    length = float(points[-1][3])
    out: list[TimingPoint] = []
    if fmt == "tt":
        for i in (1, 2):
            out.append(TimingPoint(f"split-{i}", f"Split {i}", "split", round(length * i / 3, 1)))
        return out
    if length >= 10000:
        out.append(TimingPoint("sprint-1", "Intermediate sprint", "sprint", round(length / 2, 1)))
    n = 0
    for c in find_climbs(points):
        if c["category"] in KOM_CATEGORIES and c["end_m"] < length:
            n += 1
            out.append(TimingPoint(f"kom-{n}", f"KOM {c['name'].replace('The climb', 'summit')}"[:40],
                                   "kom", c["end_m"], kom_category=c["category"]))
    out.sort(key=lambda tp: tp.distance_m)
    return out


# -------------------------------------------------------------------- entrants --
@dataclass
class Entrant:
    """A real rider signed up for an event (bots join at the start, see bots.make_field).
    The profile's numbers are copied at sign-up: the race uses them even if the profile
    changes later."""
    id: str                       # the profile id
    name: str
    category: str
    weight_kg: float
    ftp_w: int
    bike_weight_kg: float = 8.0
    is_bot: bool = False
    country: Optional[str] = None
    kit: Optional[list] = None    # [primary, secondary] "#rrggbb"
    joined_at: float = 0.0
    token_hash: str = ""          # the entry token's hash (private)

    @property
    def wkg(self) -> float:
        return round(self.ftp_w / self.weight_kg, 2) if self.weight_kg > 0 else 0.0

    @classmethod
    def from_profile(cls, p: RiderProfile, category: str, now: float, token_hash: str = "") -> "Entrant":
        return cls(id=p.id, name=p.name, category=category, weight_kg=p.weight_kg, ftp_w=p.ftp_w,
                   bike_weight_kg=p.bike_weight_kg, is_bot=p.is_bot, country=p.country, kit=p.kit,
                   joined_at=round(now, 3), token_hash=token_hash)

    def to_profile(self) -> RiderProfile:
        kit = self.kit or [None, None]
        return RiderProfile(id=self.id, name=self.name, weight_kg=self.weight_kg, ftp_w=self.ftp_w,
                            bike_weight_kg=self.bike_weight_kg, category=self.category,
                            country=self.country, kit_primary=kit[0], kit_secondary=kit[1],
                            is_bot=self.is_bot)

    def to_dict(self, private: bool = False) -> dict:
        d = {"id": self.id, "name": self.name, "category": self.category, "is_bot": self.is_bot,
             "country": self.country, "kit": self.kit, "wkg": round(self.wkg, 1), "joined_at": self.joined_at}
        if private:
            d.update(weight_kg=self.weight_kg, ftp_w=self.ftp_w, bike_weight_kg=self.bike_weight_kg,
                     token_hash=self.token_hash)
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Entrant":
        """From our own event file (trusted shape; still type-checked by RiderProfile)."""
        p = RiderProfile.from_dict({**d, "kit_primary": (d.get("kit") or [None, None])[0],
                                    "kit_secondary": (d.get("kit") or [None, None])[1]})
        return cls(id=p.id, name=p.name, category=str(d["category"]), weight_kg=p.weight_kg, ftp_w=p.ftp_w,
                   bike_weight_kg=p.bike_weight_kg, is_bot=p.is_bot, country=p.country, kit=p.kit,
                   joined_at=float(d.get("joined_at") or 0), token_hash=str(d.get("token_hash") or ""))


# ----------------------------------------------------------------------- event --
# fields a creator may set (create and update); everything else is the server's
_EDITABLE = ("name", "description", "route_id", "route_name", "out_and_back", "format", "start_at",
             "start_in_s", "laps", "categories", "timing_points", "drafting", "bot_difficulty",
             "tt_interval_s", "max_riders", "enforce_categories", "created_by", "bots_per_category",
             "visibility")


@dataclass
class Event:
    id: str
    name: str
    route_id: str
    start_at: float                          # unix seconds (UTC): the gun
    format: str = "road"                     # tt | road
    description: str = ""
    route_name: str = ""
    out_and_back: bool = False               # ride the route there and back (route.out_and_back)
    route_distance_m: float = 0.0            # one lap of the ridden route (0 = unknown)
    route_loop: bool = False                 # the route ends where it starts: laps allowed
    route_hash: str = ""                     # route.route_fingerprint of the stored route ("" = an old event)
    laps: int = 1
    categories: list = field(default_factory=default_categories)
    timing_points: list = field(default_factory=list)
    drafting: bool = True                    # always False for a time trial
    bot_difficulty: float = 1.0              # bots' FTP x this (easy 0.85, normal 1, hard 1.15)
    tt_interval_s: int = 30                  # time trial: gap between starters
    max_riders: int = 200                    # bots included
    enforce_categories: bool = True          # riders may enter their own category or a harder one
    created_at: float = 0.0
    created_by: str = ""                     # a display name, not an account
    started_at: Optional[float] = None       # set by the hub when the race starts / ends
    finished_at: Optional[float] = None
    cancelled: bool = False
    cancel_reason: str = ""
    entrants: list = field(default_factory=list)
    admin_token_hash: str = ""
    visibility: str = "public"               # public (listed) | private (joined by invite_code)
    invite_code: str = ""                    # private rides: the code riders join with (private)
    owner_id: str = ""                       # the creator's rider id, when known (private)
    banned: list = field(default_factory=list)   # rider ids the organiser removed (private)
    max_real: int = 0                        # most real riders (0 = only max_riders counts)

    # ---- derived ------------------------------------------------------------
    @property
    def distance_m(self) -> float:
        return round(self.route_distance_m * self.laps, 1)

    def category(self, cid: str) -> Optional[Category]:
        return next((c for c in self.categories if c.id == cid), None)

    def entrant(self, rid: str) -> Optional[Entrant]:
        return next((e for e in self.entrants if e.id == rid), None)

    def status(self, now: float) -> str:
        """upcoming | live | finished | cancelled, from the event's own fields and the time."""
        if self.cancelled:
            return "cancelled"
        if self.finished_at is not None:
            return "finished"
        if self.started_at is not None:
            return "live" if now - self.started_at < MAX_RACE_S else "finished"
        if now < self.start_at:
            return "upcoming"
        return "live" if now - self.start_at < MAX_RACE_S else "finished"

    def waiting_open(self, now: float) -> bool:
        """The waiting room is open: the field and countdown are shown before the gun."""
        return self.status(now) == "upcoming" and now >= self.start_at - WAITING_ROOM_S

    def signup_open(self, now: float) -> bool:
        st = self.status(now)
        return st == "upcoming" or (st == "live" and now < self.start_at + LATE_JOIN_S)

    def allowed_categories(self, profile: RiderProfile) -> list[str]:
        """Categories this rider may enter: with enforce_categories, their own (category_for)
        and any harder one (a higher min_wkg); otherwise all of them."""
        own = category_for(profile, self.categories)
        if not self.enforce_categories or own is None:
            return [c.id for c in self.categories]
        floor = self.category(own).min_wkg
        return [c.id for c in self.categories if c.id == own or c.min_wkg > floor]

    # ---- create / update from untrusted input --------------------------------
    @classmethod
    def create(cls, body: Any, now: Optional[float] = None, route: Optional[dict] = None) -> tuple["Event", str]:
        """A new event from a creator's JSON. Returns (event, admin_token).

        ``route`` is the route's stored data (simbici.route format) when the caller has it:
        it fills route_name / route_distance_m / route_loop, checks laps and timing points,
        and makes "auto" timing points. Raises EventError."""
        now = time.time() if now is None else now
        if not isinstance(body, dict):
            raise EventError("an event is a JSON object")
        token, h = new_token()
        ev = cls(id=secrets.token_hex(6), name="", route_id="", start_at=0.0, created_at=round(now, 3),
                 admin_token_hash=h)
        ev._apply(body, now, route, creating=True)
        return ev, token

    def update(self, body: Any, now: Optional[float] = None, route: Optional[dict] = None) -> None:
        """Change an event before its start (fields not in ``body`` stay). Raises EventError
        (409 once the race has started or the event is cancelled)."""
        now = time.time() if now is None else now
        if not isinstance(body, dict):
            raise EventError("an event is a JSON object")
        if self.status(now) != "upcoming" or self.started_at is not None:
            raise EventError("the event has started: it can't be changed", 409)
        self._apply(body, now, route, creating=False)

    def _apply(self, body: dict, now: float, route: Optional[dict], creating: bool) -> None:
        d = {k: body[k] for k in _EDITABLE if k in body}
        new = Event(**{k: getattr(self, k) for k in self.__dataclass_fields__})   # validate on a copy
        new.categories = [Category(**c.__dict__) for c in self.categories]
        new.timing_points = [TimingPoint(**{**t.__dict__, "laps": list(t.laps)}) for t in self.timing_points]
        new.entrants = list(self.entrants)
        if creating or "name" in d:
            new.name = _text(d.get("name"), 80)
            if not new.name:
                raise EventError("name is required")
        if "description" in d:
            new.description = str(d["description"] or "").strip()[:500]
        if "created_by" in d:
            new.created_by = _text(d["created_by"], 24)
        if creating or "route_id" in d:
            rid = str(d.get("route_id") or "")
            if not ROUTE_ID.match(rid):
                raise EventError("route_id: the id of an imported route")
            new.route_id = rid
        if "route_name" in d:
            new.route_name = _text(d["route_name"], 120)
        if "out_and_back" in d:
            new.out_and_back = bool(d["out_and_back"])
        if creating or "format" in d:
            fmt = d.get("format", "road")
            if fmt not in FORMATS:
                raise EventError("format: tt (time trial) or road (road race)")
            new.format = fmt
        if d.get("start_in_s") not in (None, "") and d.get("start_at") in (None, ""):
            new.start_at = round(now + _num(d, "start_in_s", 0, MAX_AHEAD_S, what="start_in_s"), 3)
        elif creating or "start_at" in d:
            if d.get("start_at") is None:
                raise EventError("start_at is required")
            new.start_at = round(parse_time(d["start_at"]), 3)
        if d.get("start_at") not in (None, "") or d.get("start_in_s") not in (None, ""):
            if new.start_at < now - 60:
                raise EventError("start_at is in the past")
            if new.start_at > now + MAX_AHEAD_S:
                raise EventError("start_at: at most a year ahead")
        if "laps" in d:
            new.laps = int(_num(d, "laps", 1, 50, 1))
        if "drafting" in d:
            new.drafting = bool(d["drafting"])
        if "bot_difficulty" in d:
            v = d["bot_difficulty"]
            if isinstance(v, str) and v in DIFFICULTY:
                new.bot_difficulty = DIFFICULTY[v]
            else:
                new.bot_difficulty = round(_num(d, "bot_difficulty", 0.5, 1.5, 1.0,
                                                "bot_difficulty (easy, normal, hard or 0.5-1.5)"), 2)
        if "tt_interval_s" in d:
            new.tt_interval_s = int(_num(d, "tt_interval_s", 5, 300, 30))
        if "max_riders" in d:
            new.max_riders = int(_num(d, "max_riders", 1, MAX_RIDERS, 200))
        if "enforce_categories" in d:
            new.enforce_categories = bool(d["enforce_categories"])
        if creating or "visibility" in d:
            vis = d.get("visibility") or "public"
            if vis not in VISIBILITIES:
                raise EventError("visibility: public or private")
            new.visibility = vis
        if "categories" in d and d["categories"] not in (None, "default"):
            cats = d["categories"]
            if not isinstance(cats, list) or not 1 <= len(cats) <= MAX_CATEGORIES:
                raise EventError(f"categories: a list of 1 to {MAX_CATEGORIES}")
            new.categories = [Category.from_dict(c) for c in cats]
            if len({c.id for c in new.categories}) != len(new.categories):
                raise EventError("categories: ids must be different")
        elif creating or d.get("categories") == "default":
            new.categories = default_categories()
        if "bots_per_category" in d:       # a shortcut for the create form
            n = int(_num(d, "bots_per_category", 0, 100, 0))
            for c in new.categories:
                c.bots = n
        if sum(c.bots for c in new.categories) > MAX_BOTS:
            raise EventError(f"at most {MAX_BOTS} bots in an event")
        if sum(c.bots for c in new.categories) > new.max_riders:
            raise EventError("more bots than max_riders")
        if new.format == "tt":
            new.drafting = False
        if route is not None:
            if route.get("id") != new.route_id:
                raise EventError("the route does not match route_id")
            from ..route import out_and_back
            data = out_and_back(route) if new.out_and_back else route
            new.route_name = new.route_name or _text(data.get("name"), 120)
            new.route_distance_m = round(float(data["points"][-1][3]), 1)
            new.route_loop = bool(data.get("loop"))
        if new.laps > 1 and not new.route_loop:
            raise EventError("laps: only a loop route (one that ends where it starts) can have laps")
        lap = new.route_distance_m or None
        if "timing_points" in d and d["timing_points"] == "auto":
            new.timing_points = auto_timing_points(data["points"], new.format, new.laps) if route is not None else []
        elif "timing_points" in d:
            tps = d["timing_points"] or []
            if not isinstance(tps, list) or len(tps) > MAX_TIMING_POINTS:
                raise EventError(f"timing_points: a list of at most {MAX_TIMING_POINTS}")
            new.timing_points = [TimingPoint.from_dict(t, lap, new.laps) for t in tps]
        else:   # laps or the route changed: points must still fit
            new.timing_points = [TimingPoint.from_dict(t.to_dict(), lap, new.laps) for t in new.timing_points]
        if len({t.id for t in new.timing_points}) != len(new.timing_points):
            raise EventError("timing_points: ids must be different")
        new.timing_points.sort(key=lambda t: t.distance_m)
        if len([e for e in new.entrants if not e.is_bot]) + sum(c.bots for c in new.categories) > new.max_riders:
            raise EventError("max_riders: fewer than already signed up")
        for e in new.entrants:
            if new.category(e.category) is None:
                raise EventError(f"category {e.category} has riders signed up: keep it")
        self.__dict__.update(new.__dict__)

    # ---- sign up ---------------------------------------------------------------
    def add_entrant(self, profile: RiderProfile, category: Optional[str] = None,
                    now: Optional[float] = None) -> tuple[Entrant, str]:
        """Sign a rider up. ``category`` None = the rider's own (category_for). Returns
        (entrant, entry_token). Raises EventError: 409 closed / full / already entered,
        400 a category the rider may not enter."""
        now = time.time() if now is None else now
        if not self.signup_open(now):
            raise EventError("sign-up is closed", 409)
        if self.entrant(profile.id) is not None:
            raise EventError("already signed up", 409)
        if profile.id in self.banned:
            raise EventError("the organiser has removed you from this event", 403)
        real = len([e for e in self.entrants if not e.is_bot])
        if real + sum(c.bots for c in self.categories) >= self.max_riders or (self.max_real and real >= self.max_real):
            raise EventError("the event is full", 409)
        allowed = self.allowed_categories(profile)
        cat = category or category_for(profile, self.categories)
        if self.category(cat or "") is None:
            raise EventError(f"no category {cat}")
        if cat not in allowed:
            raise EventError(f"at {profile.wkg:.1f} W/kg you can enter {', '.join(allowed)}")
        token, h = new_token()
        e = Entrant.from_profile(profile, cat, now, h)
        self.entrants.append(e)
        return e, token

    def remove_entrant(self, rid: str) -> bool:
        n = len(self.entrants)
        self.entrants = [e for e in self.entrants if e.id != rid]
        return len(self.entrants) != n

    def check_admin(self, token: Optional[str]) -> bool:
        return check_token(token, self.admin_token_hash)

    # ---- serialisation -----------------------------------------------------------
    def to_dict(self, now: Optional[float] = None, *, entrants: bool = True, private: bool = False) -> dict:
        """The event as the API shows it (``private``: as stored on disk, with token hashes)."""
        now = time.time() if now is None else now
        counts: dict = {c.id: 0 for c in self.categories}
        for e in self.entrants:
            counts[e.category] = counts.get(e.category, 0) + 1
        d = {
            "id": self.id, "name": self.name, "description": self.description, "format": self.format,
            "route_id": self.route_id, "route_name": self.route_name, "out_and_back": self.out_and_back,
            "route_distance_m": self.route_distance_m, "route_loop": self.route_loop,
            "route_hash": self.route_hash, "laps": self.laps, "distance_m": self.distance_m, "start_at": self.start_at,
            "categories": [c.to_dict() for c in self.categories],
            "timing_points": [t.to_dict() for t in self.timing_points],
            "drafting": self.drafting, "bot_difficulty": self.bot_difficulty,
            "tt_interval_s": self.tt_interval_s, "max_riders": self.max_riders,
            "enforce_categories": self.enforce_categories,
            "created_at": self.created_at, "created_by": self.created_by,
            "started_at": self.started_at, "finished_at": self.finished_at,
            "cancelled": self.cancelled, "cancel_reason": self.cancel_reason,
            "entrant_count": len(self.entrants), "counts": counts, "visibility": self.visibility,
        }
        if private:
            d["entrants"] = [e.to_dict(private=True) for e in self.entrants]
            d.update(admin_token_hash=self.admin_token_hash, invite_code=self.invite_code, owner_id=self.owner_id,
                     banned=list(self.banned), max_real=self.max_real)
            return d
        d["status"] = self.status(now)
        d["waiting_open"] = self.waiting_open(now)
        d["signup_open"] = self.signup_open(now)
        if entrants:
            d["entrants"] = [e.to_dict() for e in self.entrants]
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Event":
        """From our own file (``to_dict(private=True)``). Raises EventError / KeyError on a
        damaged file."""
        if not EVENT_ID.match(str(d.get("id", ""))):
            raise EventError("bad event id")
        return cls(
            id=d["id"], name=str(d["name"]), route_id=str(d["route_id"]), start_at=float(d["start_at"]),
            format=d.get("format", "road"), description=str(d.get("description") or ""),
            route_name=str(d.get("route_name") or ""), out_and_back=bool(d.get("out_and_back")),
            route_distance_m=float(d.get("route_distance_m") or 0), route_loop=bool(d.get("route_loop")),
            route_hash=str(d.get("route_hash") or ""),
            laps=int(d.get("laps") or 1),
            categories=[Category.from_dict(c) for c in d.get("categories") or []] or default_categories(),
            timing_points=[TimingPoint.from_dict(t, None, int(d.get("laps") or 1)) for t in d.get("timing_points") or []],
            drafting=bool(d.get("drafting", True)), bot_difficulty=float(d.get("bot_difficulty") or 1.0),
            tt_interval_s=int(d.get("tt_interval_s") or 30), max_riders=int(d.get("max_riders") or 200),
            enforce_categories=bool(d.get("enforce_categories", True)),
            created_at=float(d.get("created_at") or 0), created_by=str(d.get("created_by") or ""),
            started_at=None if d.get("started_at") is None else float(d["started_at"]),
            finished_at=None if d.get("finished_at") is None else float(d["finished_at"]),
            cancelled=bool(d.get("cancelled")), cancel_reason=str(d.get("cancel_reason") or ""),
            entrants=[Entrant.from_dict(e) for e in d.get("entrants") or []],
            admin_token_hash=str(d.get("admin_token_hash") or ""),
            visibility=d.get("visibility") if d.get("visibility") in VISIBILITIES else "public",
            invite_code=str(d.get("invite_code") or ""), owner_id=str(d.get("owner_id") or ""),
            banned=[str(x) for x in d.get("banned") or [] if isinstance(x, str)],
            max_real=int(d.get("max_real") or 0))


# ----------------------------------------------------------------------- store --
class EventStore:
    """Events as ``<dir>/<id>.json`` and their results as ``<dir>/<id>.results.json``.

    ``list`` works from an in-memory index of the parsed files, re-read only when a file's
    mtime or size changed (``refresh``, safe to run in a thread) and trusted for LIST_TTL_S
    after a refresh unless this store wrote meanwhile: a public GET never reparses every
    event. The events ``list`` returns are shared: read them, don't change them (``get``
    gives a copy of one to change and ``update``)."""

    LIST_TTL_S = 2.0

    def __init__(self, directory: Path):
        self.dir = Path(directory)
        self.dir.mkdir(parents=True, exist_ok=True)
        self._index: dict = {}          # id -> ((mtime_ns, size), Event)
        self._lock = threading.Lock()
        self._gen = 0                   # bumped by every write of this store
        self._fresh_at: Optional[float] = None    # time.monotonic() of the last complete refresh

    def _changed(self, eid: str) -> None:
        with self._lock:
            self._gen += 1
            self._index.pop(eid, None)
            self._fresh_at = None

    def stale(self) -> bool:
        at = self._fresh_at
        # >=: Windows' monotonic clock moves in ~16 ms steps, and a TTL of 0 must still mean "always"
        return at is None or time.monotonic() - at >= self.LIST_TTL_S

    def refresh(self) -> None:
        """Bring the index up to date with the directory (only changed files are parsed)."""
        with self._lock:
            gen, old = self._gen, dict(self._index)
        seen: dict = {}
        for p in self.dir.glob("*.json"):
            eid = p.stem
            if p.name.endswith(".results.json") or not EVENT_ID.match(eid):
                continue
            try:
                st = p.stat()
            except OSError:
                continue
            stamp = (st.st_mtime_ns, st.st_size)
            have = old.get(eid)
            if have is not None and have[0] == stamp:
                seen[eid] = have
                continue
            try:
                seen[eid] = (stamp, Event.from_dict(json.loads(p.read_text(encoding="utf-8"))))
            except (OSError, ValueError, KeyError, TypeError):
                continue
        with self._lock:
            self._index = seen
            if self._gen == gen:        # nothing written meanwhile: trust it for a while
                self._fresh_at = time.monotonic()

    def _path(self, eid: str, suffix: str = ".json") -> Path:
        if not EVENT_ID.match(str(eid)):
            raise KeyError(eid)
        return self.dir / f"{eid}{suffix}"

    @staticmethod
    def _write(p: Path, doc: dict) -> None:
        tmp = p.with_name(p.name + ".part")
        tmp.write_text(json.dumps(doc, separators=(",", ":")), encoding="utf-8")
        os.replace(tmp, p)

    def create(self, event: Event) -> Event:
        p = self._path(event.id)
        if p.exists():
            raise EventError("an event with this id exists", 409)
        self._write(p, event.to_dict(private=True))
        self._changed(event.id)
        return event

    def get(self, eid: str) -> Event:
        """Raises KeyError when there is no such event (or its file is damaged)."""
        p = self._path(eid)
        try:
            return Event.from_dict(json.loads(p.read_text(encoding="utf-8")))
        except (OSError, ValueError, KeyError, TypeError) as e:
            raise KeyError(eid) from e

    def update(self, event: Event) -> Event:
        p = self._path(event.id)
        if not p.exists():
            raise KeyError(event.id)
        self._write(p, event.to_dict(private=True))
        self._changed(event.id)
        return event

    def delete(self, eid: str) -> None:
        for suffix in (".json", ".results.json"):
            p = self._path(eid, suffix)
            if p.exists():
                p.unlink()
        self._changed(eid)

    def list(self, status: Optional[str] = None, now: Optional[float] = None) -> list[Event]:
        """Events, optionally of one status. Upcoming and live soonest first; finished and
        cancelled most recent first. Shared, read-only events (see the class docstring)."""
        now = time.time() if now is None else now
        if self.stale():
            self.refresh()
        with self._lock:
            evs = [ev for _, ev in self._index.values()]
        out = [ev for ev in evs if status is None or ev.status(now) == status]
        ahead = [e for e in out if e.status(now) in ("upcoming", "live")]
        past = [e for e in out if e.status(now) not in ("upcoming", "live")]
        return sorted(ahead, key=lambda e: e.start_at) + sorted(past, key=lambda e: -e.start_at)

    def save_results(self, eid: str, results: dict) -> None:
        self._write(self._path(eid, ".results.json"), results)

    def results(self, eid: str) -> Optional[dict]:
        p = self._path(eid, ".results.json")
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
