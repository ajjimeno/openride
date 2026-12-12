"""The race server: the one place a competition lives.

Owned by the HUB builder (docs/racing.md, "Hub"). A RaceHub owns the clock, the event
calendar (EventStore), sign-ups, the authoritative race (one engine.RaceEngine per live
event) and the results. It runs either

- centrally: ``openride race-server`` (run_race_server) serves ``RaceHub.app()`` over HTTP
  and websockets to every rider's openride and to spectators, like ``openride relay``; or
- in-process: the local openride creates a RaceHub and calls its methods directly
  (client.LocalRaceClient), so one rider can race bots with no network.

Both use the same methods below; the HTTP handlers only translate them (RaceError ->
``{"error": message}`` with its status). Everything from the network is validated
(events.Event.create/update, profiles.clean_profile, protocol.clean_*).

Choices where the contract left room:

- Events not yet finished or cancelled are kept in memory (``_pending``) for the scheduler;
  every change is written through to the EventStore at once, so the files are the truth.
- In the waiting room the hub builds a *preview* engine (not ticked) over the entrants and
  bots: its ``field()`` gives the start offsets (time-trial slots) before the gun, and its
  ``rows()`` the waiting rows of the "tick" messages. ``welcome.start_offset_s`` comes
  from it too (provisional until the gun's "field").
- A race that was live when the hub stopped cannot be resumed (engines live in memory):
  on start-up such events are cancelled with cancel_reason "interrupted". Events never
  started and more than LATE_START_S past their start are cancelled "missed" by the
  scheduler (at start-up and whenever the hub was asleep that long).
- The hub's ``phase`` is "finished" for any finished event, also after its engine is gone.
- A subscriber's ``send`` that raises (or, for the websocket, falls 200 messages behind) is
  dropped. Async sends are run as tasks in order (they need a running event loop).
- One live connection per rider and event: a new rider subscription replaces the older one
  (its websocket is closed with WS_REPLACED), and a rider's states are rate-limited per
  rider (MIN_STATE_GAP_S), not per socket.
- Who may sign up as which rider id (``signup``): the in-process hub trusts its own
  openride. Over HTTP, an id the ProfileStore has (a database profile) needs the store's
  optional ``verify(profile_id, credential)`` to accept the request's credential; any
  other id is bound to the first credential that signs up with it (``rider_claims.json``),
  so nobody else can race under it later. Sign-ups and event creation are rate-limited
  per address.
"""
from __future__ import annotations

import asyncio
import collections
import hashlib
import hmac
import inspect
import json
import logging
import math
import os
import time
from dataclasses import replace
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional, Union

from ..group import clean_route
from ..route import Route, RouteStore, out_and_back
from . import protocol as P
from .events import ROUTE_ID, STATUSES, Entrant, Event, EventError, EventStore, check_token
from .profiles import PROFILE_ID, ProfileStore, clean_profile

log = logging.getLogger(__name__)

Send = Callable[[dict], Union[None, Awaitable[None]]]   # a subscriber: called with each message dict

KEEP_FINISHED_S = 600.0      # a finished race's engine (live() / late subscribers) is kept this long
HELLO_TIMEOUT_S = 10.0
WS_MAX_MSG = 64 * 1024
WS_QUEUE = 200               # messages a slow websocket may fall behind before it is dropped
MIN_STATE_GAP_S = 0.09       # state messages faster than ~10/s from one socket are dropped
BOT_PREFIX = "bot-"          # = bots.BOT_PREFIX; riders may not use it (kept here: bots is ENGINE's)
MAX_CLAIMS = 200_000         # rider ids bound to a credential (rider_claims.json)
RATE_BOOK_MAX = 10_000       # addresses remembered per rate limit before old ones are swept


class RaceError(Exception):
    """An API error: HTTP ``status`` and a message fit to show the user."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def _engine_factory(event, route, entrants, seed):
    from .engine import RaceEngine
    return RaceEngine(event, route, entrants, seed)


def _field_factory(event, roster, seed):
    from .bots import make_field
    return make_field(event, roster, seed)


class _Sub:
    __slots__ = ("send", "rider_id", "on_replaced")

    def __init__(self, send: Send, rider_id: Optional[str], on_replaced: Optional[Callable[[], None]] = None):
        self.send, self.rider_id, self.on_replaced = send, rider_id, on_replaced


class _Live:
    """An event the scheduler is running: its waiting room, then its race."""

    def __init__(self, event: Event):
        self.event = event
        self.bots: list = []                 # bot Entrants (bots.make_field)
        self.preview = None                  # an engine before the gun (offsets, waiting rows)
        self.engine = None                   # the race, from the gun
        self.last: float = 0.0               # clock of the last engine tick
        self.next_broadcast: float = 0.0
        self.finished_at: Optional[float] = None


class RaceHub:
    MAX_UPCOMING = 500          # upcoming events on one server
    CREATES_PER_HOUR = 20       # per address (HTTP only)
    SIGNUPS_PER_HOUR = 120      # per address (HTTP only) ...
    SIGNUPS_PER_EVENT = 20      # ... and per address and event
    SOCKETS_PER_ADDRESS = 32
    MAX_SUBSCRIBERS = 2000      # per event

    # what builds the race and the bots (tests swap these for fakes)
    engine_factory = staticmethod(_engine_factory)
    field_factory = staticmethod(_field_factory)

    def __init__(self, data_dir: Path, profiles: ProfileStore, *, clock: Callable[[], float] = time.time,
                 create_key: str = "", trust_proxy: bool = False, name: str = "openride race server"):
        """``data_dir``/events (EventStore) and ``data_dir``/routes (route.RouteStore) are
        created. ``profiles`` supplies stored profiles (authoritative over what a rider sends)
        and bot rosters. ``clock`` is wall time (tests pass a fake). ``create_key``: when set,
        creating events needs it (CREATE_HEADER / create_event(key=...))."""
        self.dir = Path(data_dir)
        (self.dir / "routes").mkdir(parents=True, exist_ok=True)
        self.store = EventStore(self.dir / "events")
        self.routes = RouteStore(self.dir / "routes")
        self.profiles = profiles
        self.clock = clock
        self.create_key = create_key or ""
        self.trust_proxy = trust_proxy
        self.name = name
        self._pending: dict = {}             # id -> Event, not finished / cancelled
        self._live: dict = {}                # id -> _Live
        self._subs: dict = {}                # id -> [_Sub]
        self._task: Optional[asyncio.Task] = None
        self._sockets: set = set()
        self._per_ip: dict = {}
        self._creates: dict = {}             # address -> deque of create times
        self._signups: dict = {}             # address (and address|event) -> deque of sign-up times
        self._state_at: dict = {}            # (event, rider) -> clock of the last state taken
        self._claims_path = self.dir / "rider_claims.json"
        self._claims: Optional[dict] = None  # rider id -> sha256(credential), loaded when needed
        now = self.clock()
        for ev in self.store.list(now=now):
            if ev.cancelled or ev.finished_at is not None:
                continue
            if ev.started_at is not None:     # was racing when the hub stopped: can't resume
                if ev.status(now) == "live":
                    self._cancel(ev, "interrupted")
                continue
            if ev.status(now) in ("upcoming", "live"):
                self._pending[ev.id] = ev

    # ---- lifecycle ----------------------------------------------------------------------
    async def start(self) -> None:
        """Start the scheduler task: every TICK_S, for each event: open its waiting room
        (make_field bots, broadcast "field"), start its RaceEngine at start_at (set
        event.started_at, persist), tick live engines, broadcast "tick" every BROADCAST_S,
        and when an engine is done save results, set finished_at, broadcast "results".
        On start-up, events whose start passed by more than LATE_START_S without a race are
        cancelled (cancel_reason "missed")."""
        if self._task is None:
            await self.run_once()
            self._task = asyncio.get_running_loop().create_task(self._loop())

    async def _loop(self) -> None:
        while True:
            await asyncio.sleep(P.TICK_S)
            try:
                await self.run_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("race scheduler")

    async def run_once(self) -> None:
        """One scheduler step at ``self.clock()`` (the background task calls it every
        TICK_S; tests call it directly with a fake clock). Engines are ticked by the clock
        time since the previous step, at most 1 s per tick (several ticks if more passed)."""
        now = self.clock()
        for ev in list(self._pending.values()):
            try:
                self._step(ev, now)
            except Exception:
                log.exception("race %s", ev.id)
        for eid, L in list(self._live.items()):
            if L.finished_at is not None and now - L.finished_at > KEEP_FINISHED_S:
                del self._live[eid]

    def _step(self, ev: Event, now: float) -> None:
        L = self._live.get(ev.id)
        if L is not None and L.engine is not None:
            self._tick(L, now)
            return
        if ev.started_at is None and now >= ev.start_at:
            if now - ev.start_at > P.LATE_START_S:
                self._cancel(ev, "missed")
                return
            self._gun(ev, now)
            return
        if ev.waiting_open(now):
            if L is None:
                L = self._live[ev.id] = _Live(ev)
                self._refresh_field(L)
                L.next_broadcast = now
            if now >= L.next_broadcast:
                L.next_broadcast = now + P.BROADCAST_S
                self._broadcast(ev.id, self._tick_msg(L, now))
        elif L is not None:                   # the start moved later: close the waiting room
            del self._live[ev.id]

    def _gun(self, ev: Event, now: float) -> None:
        """start_at reached: build the race and tick it up to now."""
        try:
            route = self._route(ev)
        except KeyError:
            self._cancel(ev, "route missing")
            return
        L = self._live.get(ev.id) or _Live(ev)
        self._live[ev.id] = L
        L.bots = self._bots(ev)
        real = [e for e in ev.entrants if not e.is_bot]
        L.engine = self.engine_factory(ev, route, real + L.bots, int(ev.id, 16))
        L.preview = None
        L.last = ev.start_at
        ev.started_at = round(now, 3)
        self.store.update(ev)
        log.info("race %s (%s) started: %d riders, %d bots", ev.id, ev.name, len(real), len(L.bots))
        self._broadcast(ev.id, {"type": "field", "riders": L.engine.field()})
        L.next_broadcast = now
        self._tick(L, now)

    def _tick(self, L: _Live, now: float) -> None:
        eng, ev = L.engine, L.event
        left = now - L.last
        while left > 1e-9 and not eng.done:
            dt = min(1.0, left)
            eng.tick(dt)
            left -= dt
        L.last = now
        if eng.done:
            self._finish(L, now)
        elif now >= L.next_broadcast:
            L.next_broadcast = now + P.BROADCAST_S
            self._broadcast(ev.id, self._tick_msg(L, now))

    def _finish(self, L: _Live, now: float) -> None:
        ev = L.event
        res = L.engine.results()
        res["finished_at"], res["provisional"] = round(now, 3), False
        self.store.save_results(ev.id, res)
        ev.finished_at = round(now, 3)
        self.store.update(ev)
        self._pending.pop(ev.id, None)
        L.finished_at = now
        self._forget_states(ev.id)
        log.info("race %s (%s) finished", ev.id, ev.name)
        self._broadcast(ev.id, self._tick_msg(L, now))
        self._broadcast(ev.id, {"type": "results", "results": res})

    async def close(self) -> None:
        """Stop the scheduler, close every socket. Live races are abandoned (not saved)."""
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
        self._task = None
        for ws in list(self._sockets):
            try:
                await ws.close(code=1001, message=b"server shutting down")
            except Exception:
                pass
        self._sockets.clear()
        self._subs.clear()
        self._live = {k: L for k, L in self._live.items() if L.finished_at is not None}

    # ---- helpers ------------------------------------------------------------------------
    def _event(self, eid: str) -> Event:
        if not P.EVENT_ID.match(str(eid or "")):
            raise RaceError(404, "no such event")
        ev = self._pending.get(eid)
        if ev is not None:
            return ev
        try:
            return self.store.get(eid)
        except KeyError:
            raise RaceError(404, "no such event") from None

    def _route_data(self, rid: str) -> dict:
        if not ROUTE_ID.match(str(rid or "")):
            raise KeyError(rid)
        try:
            return self.routes.get(rid)
        except (OSError, ValueError) as e:
            raise KeyError(rid) from e

    def _route(self, ev: Event) -> Route:
        data = self._route_data(ev.route_id)
        return Route(out_and_back(data) if ev.out_and_back else data)

    @staticmethod
    def _check_route(route: Any, rid: str) -> dict:
        data = clean_route(route)
        if data is None or data["id"] != rid:
            raise RaceError(400, "the route is not valid (or not the one route_id names)")
        return data

    def _keep_route(self, route: Any, rid: str) -> dict:
        """A route sent by a creator: validated and stored, unless we have it already."""
        try:
            return self._route_data(rid)
        except KeyError:
            pass
        data = self._check_route(route, rid)
        self.routes.save(data)
        return data

    @staticmethod
    def _allow(book: dict, key: str, limit: int, window: float = 3600.0, record: bool = True) -> bool:
        """A sliding-window rate limit: False when ``key`` had ``limit`` hits in ``window``
        seconds, else (with record) count this one. Empty keys are forgotten and the book is
        swept when it grows, so it stays small whoever calls."""
        now = time.monotonic()
        recent = book.get(key)
        if recent is not None:
            while recent and now - recent[0] > window:
                recent.popleft()
            if not recent:
                del book[key]
                recent = None
        if recent is not None and len(recent) >= limit:
            return False
        if record:
            if recent is None:
                if len(book) >= RATE_BOOK_MAX:
                    for k in [k for k, q in book.items() if not q or now - q[-1] > window]:
                        del book[k]
                    if len(book) >= RATE_BOOK_MAX:      # still full: forget the oldest
                        for k in sorted(book, key=lambda k: book[k][-1])[:len(book) // 2]:
                            del book[k]
                recent = book[key] = collections.deque()
            recent.append(now)
        return True

    # ---- who may race as which rider id --------------------------------------------------
    def _load_claims(self) -> dict:
        if self._claims is None:
            try:
                d = json.loads(self._claims_path.read_text())
                self._claims = {k: v for k, v in d.items() if isinstance(v, str)} if isinstance(d, dict) else {}
            except (OSError, ValueError):
                self._claims = {}
        return self._claims

    def _claim(self, rid: str, credential: Any) -> None:
        """Bind a rider id to the credential the first sign-up with it sent; later sign-ups
        with that id must send the same one. RaceError 400 without one, 403 another's."""
        cred = str(credential or "")
        if not P.CREDENTIAL.match(cred):
            raise RaceError(400, "sign-ups need a rider credential (update openride)")
        h = hashlib.sha256(cred.encode()).hexdigest()
        claims = self._load_claims()
        have = claims.get(rid)
        if have is not None:
            if not hmac.compare_digest(have, h):
                raise RaceError(403, "that rider id is taken by another rider")
            return
        if len(claims) >= MAX_CLAIMS:
            raise RaceError(503, "this race server has too many riders: ask its operator")
        claims[rid] = h
        tmp = self._claims_path.with_suffix(".json.part")
        tmp.write_text(json.dumps(claims))
        os.replace(tmp, self._claims_path)

    def _verified(self, rid: str, credential: Any) -> bool:
        """The ProfileStore's optional verify hook accepts this credential for its profile."""
        verify = getattr(self.profiles, "verify", None)
        if not callable(verify) or not credential:
            return False
        try:
            return verify(rid, str(credential)) is True
        except Exception:
            log.exception("profile store verify")
            return False

    def _bots(self, ev: Event) -> list:
        taken = {e.id for e in ev.entrants}
        roster = [p for p in self.profiles.list(is_bot=True) if p.id not in taken]
        return [b for b in self.field_factory(ev, roster, int(ev.id, 16)) if b.id not in taken]

    def _refresh_field(self, L: _Live) -> None:
        """Rebuild the waiting room's bots and preview, and send everyone the field."""
        ev = L.event
        if L.engine is None:
            L.bots = self._bots(ev)
            try:
                real = [e for e in ev.entrants if not e.is_bot]
                L.preview = self.engine_factory(ev, self._route(ev), real + L.bots, int(ev.id, 16))
            except Exception as e:     # no route / engine trouble: field without offsets
                log.warning("race %s: no preview (%s)", ev.id, e)
                L.preview = None
        self._broadcast(ev.id, {"type": "field", "riders": self._field(L)})

    def _field(self, L: Optional[_Live], ev: Optional[Event] = None) -> list:
        eng = L and (L.engine or L.preview)
        if eng is not None:
            return eng.field()
        ev = L.event if L else ev
        out = []
        for e in [e for e in ev.entrants if not e.is_bot] + (L.bots if L else []):
            cat = ev.category(e.category)
            out.append({"id": e.id, "name": e.name, "category": e.category, "is_bot": e.is_bot,
                        "country": e.country, "kit": e.kit, "wkg": round(e.wkg, 1),
                        "start_offset_s": float(cat.start_offset_s) if cat else 0.0})
        return out

    def _rows(self, L: _Live) -> list:
        eng = L.engine or L.preview
        if eng is not None:
            return eng.rows()
        rows, n = [], collections.Counter()
        for i, f in enumerate(sorted(self._field(L), key=lambda f: f["start_offset_s"])):
            n[f["category"]] += 1
            rows.append({"id": f["id"], "state": "waiting", "distance": 0.0, "speed_kmh": 0.0, "power": 0,
                         "wkg": 0.0, "lap": 1, "pos": i + 1, "cat_pos": n[f["category"]], "time_s": None,
                         "gap_s": None, "points": 0, "kom": 0, "draft": 0})
        return rows

    def _phase(self, ev: Event) -> Optional[str]:
        if ev.finished_at is not None:
            return "finished"
        L = self._live.get(ev.id)
        if L is None or ev.cancelled:
            return None
        if L.engine is not None:
            return "finished" if L.finished_at is not None else "racing"
        return "waiting"

    def _race_t(self, L: _Live, now: float) -> float:
        return round(L.engine.t if L.engine is not None else now - L.event.start_at, 2)

    def _tick_msg(self, L: _Live, now: float) -> dict:
        return {"type": "tick", "phase": self._phase(L.event) or "waiting", "t": self._race_t(L, now),
                "server_now": round(now, 3), "riders": self._rows(L)}

    def _summary(self, ev: Event, now: float) -> dict:
        d = ev.to_dict(now, entrants=False)
        d["phase"] = self._phase(ev)
        return d

    def _cancel(self, ev: Event, reason: str) -> None:
        ev.cancelled, ev.cancel_reason = True, reason
        self.store.update(ev)
        self._pending.pop(ev.id, None)
        self._live.pop(ev.id, None)
        self._forget_states(ev.id)
        log.info("race %s (%s) cancelled: %s", ev.id, ev.name, reason)
        self._broadcast(ev.id, {"type": "cancelled", "reason": reason})

    def _forget_states(self, eid: str) -> None:
        self._state_at = {k: v for k, v in self._state_at.items() if k[0] != eid}

    def _broadcast(self, eid: str, msg: dict) -> None:
        for s in list(self._subs.get(eid, ())):
            self._deliver(eid, s, msg)

    def _deliver(self, eid: str, s: _Sub, msg: dict) -> None:
        try:
            r = s.send(msg)
            if inspect.isawaitable(r):
                task = asyncio.ensure_future(r)
                task.add_done_callback(lambda t: (not t.cancelled() and t.exception() is not None
                                                  and self._drop(eid, s)))
        except Exception:
            self._drop(eid, s)

    def _drop(self, eid: str, s: _Sub) -> None:
        subs = self._subs.get(eid)
        if subs and s in subs:
            subs.remove(s)
            if not subs:
                del self._subs[eid]

    def _entrant(self, ev: Event, rid: str, token: Optional[str]) -> Entrant:
        e = ev.entrant(str(rid or ""))
        if e is None:
            raise RaceError(404, "not signed up")
        if not check_token(token, e.token_hash):
            raise RaceError(403, "wrong entry token")
        return e

    # ---- calendar (each maps to one HTTP endpoint) ----------------------------------------
    def info(self) -> dict:
        """{"name", "proto", "server_now", "events": {"upcoming": n, "live": n, "finished": n}}"""
        now = self.clock()
        counts = {"upcoming": 0, "live": 0, "finished": 0}
        for ev in self.store.list(now=now):
            st = ev.status(now)
            if st in counts:
                counts[st] += 1
        return {"name": self.name, "proto": P.PROTO, "server_now": round(now, 3), "events": counts}

    def list_events(self, status: Optional[str] = None, limit: int = 200) -> dict:
        """{"events": [EventSummary], "server_now"}; status one of events.STATUSES or None
        (all). EventSummary = Event.to_dict(entrants=False) + "phase"."""
        if status not in (None, "") and status not in STATUSES:
            raise RaceError(400, f"status: one of {', '.join(STATUSES)}")
        now = self.clock()
        try:
            limit = max(1, min(500, int(limit)))
        except (TypeError, ValueError):
            raise RaceError(400, "limit: a number") from None
        evs = self.store.list(status or None, now)[:limit]
        return {"events": [self._summary(self._pending.get(e.id, e), now) for e in evs],
                "server_now": round(now, 3)}

    def get_event(self, eid: str) -> dict:
        """{"event": EventPublic (with entrants), "phase": hub phase or None, "server_now"}.
        404 unknown."""
        ev, now = self._event(eid), self.clock()
        return {"event": ev.to_dict(now), "phase": self._phase(ev), "server_now": round(now, 3)}

    def create_event(self, body: Any, route: Optional[dict] = None, key: str = "") -> dict:
        """{"event": EventPublic, "admin_token"}. ``route`` (group.clean_route-validated) is
        stored when the server does not have body["route_id"] yet; without it and unknown
        route_id: 400 "unknown route". 403 wrong create key, 409 too many upcoming."""
        if self.create_key and not hmac.compare_digest(str(key or "").encode(), self.create_key.encode()):
            raise RaceError(403, "this race server needs its create key to add events")
        if not isinstance(body, dict):
            raise RaceError(400, "an event is a JSON object")
        now = self.clock()
        if sum(1 for e in self._pending.values() if e.status(now) == "upcoming") >= self.MAX_UPCOMING:
            raise RaceError(409, "the calendar is full: try again later")
        rid = str(body.get("route_id") or "")
        if not ROUTE_ID.match(rid):
            raise RaceError(400, "route_id: the id of an imported route")
        try:
            data, new_route = self._route_data(rid), False
        except KeyError:
            if route is None:
                raise RaceError(400, "unknown route") from None
            data, new_route = self._check_route(route, rid), True
        try:      # the event is checked before the route is written: a bad one stores nothing
            ev, token = Event.create(body, now, data)
            if new_route:
                self.routes.save(data)
            self.store.create(ev)
        except EventError as e:
            raise RaceError(e.status, str(e)) from None
        self._pending[ev.id] = ev
        log.info("event %s (%s) created for %s", ev.id, ev.name, time.strftime("%Y-%m-%d %H:%M", time.gmtime(ev.start_at)))
        return {"event": ev.to_dict(now), "admin_token": token}

    def update_event(self, eid: str, body: Any, admin_token: str) -> dict:
        """{"event": EventPublic}. 403 bad token, 409 started."""
        ev, now = self._event(eid), self.clock()
        if not ev.check_admin(admin_token):
            raise RaceError(403, "wrong admin token")
        if not isinstance(body, dict):
            raise RaceError(400, "an event is a JSON object")
        rid = str(body.get("route_id") or ev.route_id)
        try:
            data = self._route_data(rid)
        except KeyError:
            if rid != ev.route_id:
                raise RaceError(400, "unknown route") from None
            data = None
        try:
            ev.update(body, now, data)
        except EventError as e:
            raise RaceError(e.status, str(e)) from None
        self.store.update(ev)
        L = self._live.get(ev.id)
        if L is not None and L.engine is None:
            self._refresh_field(L)
        return {"event": ev.to_dict(now)}

    def cancel_event(self, eid: str, admin_token: str) -> None:
        """Cancel (before the start) or delete (finished/cancelled). 403 bad token; a live
        race is stopped and nobody gets results."""
        ev, now = self._event(eid), self.clock()
        if not ev.check_admin(admin_token):
            raise RaceError(403, "wrong admin token")
        if ev.status(now) in ("finished", "cancelled"):
            self.store.delete(ev.id)
            self._pending.pop(ev.id, None)
            self._live.pop(ev.id, None)
            return
        self._cancel(ev, "cancelled by the organiser")

    def signup(self, eid: str, profile: Any, category: Optional[str] = None, credential: Any = None,
               trusted: bool = False) -> dict:
        """{"entry": EntrantPublic, "entry_token", "allowed_categories", "start_offset_s"
        (known after the gun, else None)}. ``profile`` is a
        RiderProfile dict from the rider: if the ProfileStore has that id, the stored profile
        is used instead (the database is authoritative). 400 bad profile/category, 409
        closed/full/already. After the gun the engine.add_entrant gives the start offset.

        ``trusted`` (the in-process hub's own openride) skips the identity checks; otherwise
        a stored profile needs ``credential`` accepted by the store's ``verify`` hook, and
        any other id is claimed by (or must match) ``credential`` (403 when it does not)."""
        ev, now = self._event(eid), self.clock()
        p = clean_profile(profile)
        if p is None:
            raise RaceError(400, "the rider profile is not valid")
        if p.id.startswith(BOT_PREFIX):
            raise RaceError(400, "rider ids may not start with bot-")
        stored = self.profiles.get(p.id)
        if stored is not None:
            if stored.is_bot:
                raise RaceError(400, "that id belongs to a bot")
            if not trusted and not self._verified(p.id, credential):
                raise RaceError(403, "that rider id belongs to a profile on this race server: "
                                     "sign in to race as it")
            p = stored
        elif not trusted:
            self._claim(p.id, credential)
        p = replace(p, is_bot=False)          # a rider is never a bot, whatever they send
        if category not in (None, "") and not isinstance(category, str):
            raise RaceError(400, "category: a category id")
        L = self._live.get(ev.id)
        try:
            entrant, token = ev.add_entrant(p, category or None, now)
        except EventError as e:
            raise RaceError(e.status, str(e)) from None
        offset = None
        if L is not None and L.engine is not None:
            offset = L.engine.add_entrant(entrant)
        self.store.update(ev)
        if L is not None:
            if L.engine is None:
                self._refresh_field(L)
            else:
                self._broadcast(ev.id, {"type": "field", "riders": L.engine.field()})
        return {"entry": entrant.to_dict(), "entry_token": token,
                "allowed_categories": ev.allowed_categories(p), "start_offset_s": offset}

    def withdraw(self, eid: str, rider_id: str, entry_token: str) -> None:
        """Before the start: remove the entry. During the race: engine.withdraw (DNF).
        403 bad token, 404 not entered."""
        ev = self._event(eid)
        self._entrant(ev, rider_id, entry_token)
        self._withdraw(ev, rider_id)

    def _withdraw(self, ev: Event, rid: str) -> None:
        L = self._live.get(ev.id)
        if L is not None and L.engine is not None:
            if L.finished_at is None:
                L.engine.withdraw(rid)
            return
        if ev.started_at is not None or ev.status(self.clock()) in ("finished", "cancelled"):
            raise RaceError(409, "the race is over")
        ev.remove_entrant(rid)
        self.store.update(ev)
        if L is not None:
            self._refresh_field(L)

    def live(self, eid: str) -> dict:
        """{"phase", "t", "server_now", "field": [FieldEntry], "riders": [TickRow]}, for
        polling. Before the waiting room: field from entrants only, riders []. 404."""
        ev, now = self._event(eid), self.clock()
        L = self._live.get(ev.id)
        if L is None:
            return {"phase": self._phase(ev), "t": round(now - ev.start_at, 2), "server_now": round(now, 3),
                    "field": self._field(None, ev), "riders": []}
        return {"phase": self._phase(ev), "t": self._race_t(L, now), "server_now": round(now, 3),
                "field": self._field(L), "riders": self._rows(L)}

    def results(self, eid: str) -> dict:
        """Results JSON. 404 until the race has finished."""
        ev = self._event(eid)
        res = self.store.results(ev.id) if ev.finished_at is not None else None
        if res is None:
            raise RaceError(404, "no results yet")
        return res

    def get_route(self, rid: str) -> dict:
        """A stored route's data (same shape as openride's /api/routes/{id}). 404."""
        try:
            return self._route_data(rid)
        except KeyError:
            raise RaceError(404, "no such route") from None

    # ---- live feed (websocket handler and LocalRaceClient both use these) ------------------
    def subscribe(self, eid: str, send: Send, rider_id: Optional[str] = None,
                  token: Optional[str] = None, on_replaced: Optional[Callable[[], None]] = None) -> Callable[[], None]:
        """Follow an event's live messages: immediately "welcome", then "field" (if the
        waiting room is open), then every "field" / "tick" / "results" / "cancelled" (see
        docs/racing.md, "Websocket"). With rider_id+token the subscriber also speaks for
        that rider (rider_state); bad token: RaceError 403. 404 unknown event. Returns the
        unsubscribe function. ``send`` may be sync or async; one that raises is dropped.
        A rider subscribing again replaces their older subscription: it gets an "error",
        is dropped and its ``on_replaced`` is called (the websocket closes)."""
        ev, now = self._event(eid), self.clock()
        if rider_id is not None:
            self._entrant(ev, rider_id, token)
            for old in [x for x in self._subs.get(ev.id, ()) if x.rider_id == rider_id]:
                self._deliver(ev.id, old, {"type": "error", "message": "connected again from another openride"})
                self._drop(ev.id, old)
                if old.on_replaced is not None:
                    try:
                        old.on_replaced()
                    except Exception:
                        pass
        subs = self._subs.setdefault(ev.id, [])
        if len(subs) >= self.MAX_SUBSCRIBERS:
            if not subs:
                del self._subs[ev.id]
            raise RaceError(429, "too many riders and spectators on this event")
        s = _Sub(send, rider_id, on_replaced)
        subs.append(s)
        L = self._live.get(ev.id)
        eng = L and (L.engine or L.preview)
        offset = eng.start_offset(rider_id) if (eng is not None and rider_id) else None
        self._deliver(ev.id, s, {"type": "welcome", "proto": P.PROTO, "event": self._summary(ev, now),
                                 "phase": self._phase(ev), "server_now": round(now, 3),
                                 "role": "rider" if rider_id else "spectator", "rider_id": rider_id,
                                 "start_offset_s": offset})
        if ev.cancelled:
            self._deliver(ev.id, s, {"type": "cancelled", "reason": ev.cancel_reason})
        elif L is not None:
            self._deliver(ev.id, s, {"type": "field", "riders": self._field(L)})
            self._deliver(ev.id, s, self._tick_msg(L, now))
        if ev.finished_at is not None:
            res = self.store.results(ev.id)
            if res is not None:
                self._deliver(ev.id, s, {"type": "results", "results": res})
        return lambda: self._drop(ev.id, s)

    def rider_state(self, eid: str, rider_id: str, state: Any) -> None:
        """A real rider's state (raw; cleaned with protocol.clean_rider_state here) for the
        live engine. Only call for a subscriber authenticated as rider_id. Ignored when no
        race is live."""
        L = self._live.get(str(eid))
        st = P.clean_rider_state(state)
        if L is None or L.engine is None or L.finished_at is not None or st is None:
            return
        key, now = (str(eid), str(rider_id)), self.clock()
        if now - self._state_at.get(key, -1e18) < MIN_STATE_GAP_S:
            return                  # per rider, however many connections they open
        self._state_at[key] = now
        L.engine.update_real(str(rider_id), st)

    # ---- HTTP --------------------------------------------------------------------------
    def _ip(self, request) -> str:
        if self.trust_proxy:
            fwd = request.headers.get("X-Forwarded-For", "")
            if fwd:
                return fwd.split(",")[-1].strip()
        return request.remote or "?"

    def app(self):
        """aiohttp web.Application with the routes in docs/racing.md, "Race server HTTP API",
        and the websocket at /api/race/ws. Starts/stops the scheduler with the app."""
        from aiohttp import web

        def err(status: int, message: str):
            return web.json_response({"error": message}, status=status)

        def api(fn):
            async def handler(request):
                try:
                    return await fn(request)
                except RaceError as e:
                    return err(e.status, e.message)
                except web.HTTPRequestEntityTooLarge:
                    return err(413, "too large")
            return handler

        async def body(request) -> Any:
            try:
                return await request.json()
            except web.HTTPRequestEntityTooLarge:
                raise
            except Exception:
                raise RaceError(400, "the body must be JSON") from None

        async def index(request):
            c = self.info()["events"]
            riders = sum(len(s) for s in self._subs.values())
            return web.Response(text=f"{self.name}: {c['upcoming']} upcoming, {c['live']} live, "
                                     f"{c['finished']} finished events; {riders} riders and spectators connected\n")

        async def info(request):
            return web.json_response(self.info())

        async def list_events(request):
            return web.json_response(self.list_events(request.query.get("status") or None,
                                                      request.query.get("limit", 200)))

        async def create(request):
            ip = self._ip(request)
            if not self._allow(self._creates, ip, self.CREATES_PER_HOUR, record=False):
                raise RaceError(429, "too many events created from this address: try again later")
            b = await body(request)
            if not isinstance(b, dict):
                raise RaceError(400, "an event is a JSON object")
            route = b.pop("route", None)
            if route is not None:        # uploading a route costs a create, whatever happens
                self._allow(self._creates, ip, self.CREATES_PER_HOUR)
            out = self.create_event(b, route, request.headers.get(P.CREATE_HEADER, ""))
            if route is None:
                self._allow(self._creates, ip, self.CREATES_PER_HOUR)
            return web.json_response(out, status=201)

        async def get_event(request):
            return web.json_response(self.get_event(request.match_info["eid"]))

        async def patch_event(request):
            eid = request.match_info["eid"]
            b = await body(request)
            if isinstance(b, dict) and b.get("route") is not None:
                ev = self._event(eid)
                if not ev.check_admin(request.headers.get(P.ADMIN_HEADER, "")):
                    raise RaceError(403, "wrong admin token")
                self._keep_route(b.pop("route"), str(b.get("route_id") or ev.route_id))
            elif isinstance(b, dict):
                b.pop("route", None)
            return web.json_response(self.update_event(eid, b, request.headers.get(P.ADMIN_HEADER, "")))

        async def delete_event(request):
            self.cancel_event(request.match_info["eid"], request.headers.get(P.ADMIN_HEADER, ""))
            return web.Response(status=204)

        async def signup(request):
            ip, eid = self._ip(request), request.match_info["eid"]
            if not (self._allow(self._signups, ip, self.SIGNUPS_PER_HOUR, record=False)
                    and self._allow(self._signups, f"{ip}|{eid}", self.SIGNUPS_PER_EVENT, record=False)):
                raise RaceError(429, "too many sign-ups from this address: try again later")
            self._allow(self._signups, ip, self.SIGNUPS_PER_HOUR)
            self._allow(self._signups, f"{ip}|{eid}", self.SIGNUPS_PER_EVENT)
            b = await body(request)
            if not isinstance(b, dict):
                raise RaceError(400, "send {profile, category, credential}")
            out = self.signup(eid, b.get("profile"), b.get("category"), b.get("credential"))
            return web.json_response(out, status=201)

        async def withdraw(request):
            rid = request.match_info["rid"]
            if not PROFILE_ID.match(rid):
                raise RaceError(404, "not signed up")
            self.withdraw(request.match_info["eid"], rid, request.headers.get(P.ENTRY_HEADER, ""))
            return web.Response(status=204)

        async def live(request):
            return web.json_response(self.live(request.match_info["eid"]))

        async def results(request):
            return web.json_response(self.results(request.match_info["eid"]))

        async def route(request):
            return web.json_response(self.get_route(request.match_info["rid"]))

        async def on_startup(app):
            await self.start()

        async def on_cleanup(app):
            await self.close()

        app = web.Application(client_max_size=16 * 1024 ** 2)
        eid = r"{eid:[a-f0-9]{12}}"
        app.router.add_get("/", index)
        app.router.add_get("/api/race/info", api(info))
        app.router.add_get("/api/race/ws", self._ws)
        app.router.add_get("/api/events", api(list_events))
        app.router.add_post("/api/events", api(create))
        app.router.add_get(f"/api/events/{eid}", api(get_event))
        app.router.add_patch(f"/api/events/{eid}", api(patch_event))
        app.router.add_delete(f"/api/events/{eid}", api(delete_event))
        app.router.add_post(f"/api/events/{eid}/entries", api(signup))
        app.router.add_delete(f"/api/events/{eid}/entries/{{rid}}", api(withdraw))
        app.router.add_get(f"/api/events/{eid}/live", api(live))
        app.router.add_get(f"/api/events/{eid}/results", api(results))
        app.router.add_get(r"/api/routes/{rid:[a-f0-9]{6,32}}", api(route))
        app.on_startup.append(on_startup)
        app.on_cleanup.append(on_cleanup)
        return app

    async def _ws(self, request):
        """One rider or spectator: hello, then the event's messages out and states in."""
        from aiohttp import WSMsgType, web
        ip = self._ip(request)
        if self._per_ip.get(ip, 0) >= self.SOCKETS_PER_ADDRESS:
            raise web.HTTPTooManyRequests(text="too many connections from this address")
        ws = web.WebSocketResponse(heartbeat=30, max_msg_size=WS_MAX_MSG)
        await ws.prepare(request)
        self._per_ip[ip] = self._per_ip.get(ip, 0) + 1
        self._sockets.add(ws)
        queue: asyncio.Queue = asyncio.Queue()
        unsubscribe: Optional[Callable[[], None]] = None
        writer: Optional[asyncio.Task] = None

        async def refuse(code: int, message: str):
            try:
                await ws.send_json({"type": "error", "message": message})
                await ws.close(code=code, message=message.encode()[:120])
            except Exception:
                pass

        try:
            try:
                msg = await ws.receive(timeout=HELLO_TIMEOUT_S)
                hello = P.clean_hello(json.loads(msg.data)) if msg.type == WSMsgType.TEXT else None
            except (asyncio.TimeoutError, ValueError, TypeError):
                hello = None
            if hello is None:
                await refuse(P.WS_BAD_HELLO, "send a hello first")
                return ws
            if hello["proto"] != P.PROTO:
                await refuse(P.WS_BAD_HELLO, f"protocol {hello['proto']}: this server speaks {P.PROTO}; update openride")
                return ws

            def send(m: dict) -> None:
                if queue.qsize() >= WS_QUEUE:
                    asyncio.ensure_future(ws.close(code=1013, message=b"too slow"))
                    raise RuntimeError("websocket too slow")
                queue.put_nowait(m)

            async def write():
                while True:
                    m = await queue.get()
                    await ws.send_str(json.dumps(m, separators=(",", ":")))

            eid, rid = hello["event_id"], hello["rider_id"]
            try:
                unsubscribe = self.subscribe(
                    eid, send, rid, hello["token"],
                    on_replaced=lambda: asyncio.ensure_future(
                        ws.close(code=P.WS_REPLACED, message=b"connected again from another openride")))
            except RaceError as e:
                code = {404: P.WS_NO_EVENT, 403: P.WS_BAD_TOKEN}.get(e.status, 1013)
                if e.status == 404 and rid is not None and "signed" in e.message:
                    code = P.WS_BAD_TOKEN       # an unknown rider is a bad credential
                await refuse(code, e.message)
                return ws
            writer = asyncio.get_running_loop().create_task(write())
            last_state = 0.0
            async for msg in ws:
                if msg.type != WSMsgType.TEXT:
                    continue
                try:
                    d = json.loads(msg.data)
                except ValueError:
                    continue
                kind = d.get("type") if isinstance(d, dict) else None
                if kind == "state" and rid is not None:
                    now = time.monotonic()
                    if now - last_state < MIN_STATE_GAP_S:
                        continue
                    last_state = now
                    self.rider_state(eid, rid, d.get("rider"))
                elif kind == "ping":
                    try:
                        c = float(d.get("c"))
                    except (TypeError, ValueError):
                        continue
                    if math.isfinite(c):
                        send({"type": "pong", "c": c, "s": round(self.clock(), 4)})
                elif kind == "withdraw" and rid is not None:
                    try:
                        self._withdraw(self._event(eid), rid)
                    except RaceError as e:
                        send({"type": "error", "message": e.message})
        finally:
            if unsubscribe:
                unsubscribe()
            if writer:
                # let what is queued go out (e.g. a final error), then stop
                for _ in range(20):
                    if queue.empty() or ws.closed:
                        break
                    await asyncio.sleep(0.01)
                writer.cancel()
            self._sockets.discard(ws)
            self._per_ip[ip] -= 1
            if not self._per_ip[ip]:
                del self._per_ip[ip]
        return ws


def run_race_server(host: str = "0.0.0.0", port: int = 8768, data_dir: Optional[Path] = None,
                    profile_store: str = "json", create_key: str = "", trust_proxy: bool = False) -> None:
    """``openride race-server``: data_dir defaults to config.home()/"race-server";
    profile_store as profiles.load_store (with home = data_dir)."""
    from aiohttp import web
    from .. import config
    from .profiles import load_store
    data_dir = Path(data_dir) if data_dir else config.home() / "race-server"
    data_dir.mkdir(parents=True, exist_ok=True)
    hub = RaceHub(data_dir, load_store(profile_store, home=data_dir), create_key=create_key,
                  trust_proxy=trust_proxy)
    print(f"openride race server on {host}:{port}, data in {data_dir}  (put it behind HTTPS: see the README)")
    if not create_key:
        print("  anyone can create events: pass --create-key to require a key")
    web.run_app(hub.app(), host=host, port=port, print=None)
