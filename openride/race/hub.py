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
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional, Union

from .profiles import ProfileStore

Send = Callable[[dict], Union[None, Awaitable[None]]]   # a subscriber: called with each message dict


class RaceError(Exception):
    """An API error: HTTP ``status`` and a message fit to show the user."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


class RaceHub:
    MAX_UPCOMING = 500          # upcoming events on one server
    CREATES_PER_HOUR = 20       # per address (HTTP only)
    SOCKETS_PER_ADDRESS = 32
    MAX_SUBSCRIBERS = 2000      # per event

    def __init__(self, data_dir: Path, profiles: ProfileStore, *, clock: Callable[[], float] = time.time,
                 create_key: str = "", trust_proxy: bool = False, name: str = "openride race server"):
        """``data_dir``/events (EventStore) and ``data_dir``/routes (route.RouteStore) are
        created. ``profiles`` supplies stored profiles (authoritative over what a rider sends)
        and bot rosters. ``clock`` is wall time (tests pass a fake). ``create_key``: when set,
        creating events needs it (CREATE_HEADER / create_event(key=...))."""
        raise NotImplementedError

    # ---- lifecycle ----------------------------------------------------------------------
    async def start(self) -> None:
        """Start the scheduler task: every TICK_S, for each event: open its waiting room
        (make_field bots, broadcast "field"), start its RaceEngine at start_at (set
        event.started_at, persist), tick live engines, broadcast "tick" every BROADCAST_S,
        and when an engine is done save results, set finished_at, broadcast "results".
        On start-up, events whose start passed by more than LATE_START_S without a race are
        cancelled (cancel_reason "missed")."""
        raise NotImplementedError

    async def run_once(self) -> None:
        """One scheduler step at ``self.clock()`` (the background task calls it every
        TICK_S; tests call it directly with a fake clock). Engines are ticked by the clock
        time since the previous step, at most 1 s per tick (several ticks if more passed)."""
        raise NotImplementedError

    async def close(self) -> None:
        """Stop the scheduler, close every socket. Live races are abandoned (not saved)."""
        raise NotImplementedError

    # ---- calendar (each maps to one HTTP endpoint) ----------------------------------------
    def info(self) -> dict:
        """{"name", "proto", "server_now", "events": {"upcoming": n, "live": n, "finished": n}}"""
        raise NotImplementedError

    def list_events(self, status: Optional[str] = None, limit: int = 200) -> dict:
        """{"events": [EventSummary], "server_now"}; status one of events.STATUSES or None
        (all). EventSummary = Event.to_dict(entrants=False) + "phase"."""
        raise NotImplementedError

    def get_event(self, eid: str) -> dict:
        """{"event": EventPublic (with entrants), "phase": hub phase or None, "server_now"}.
        404 unknown."""
        raise NotImplementedError

    def create_event(self, body: Any, route: Optional[dict] = None, key: str = "") -> dict:
        """{"event": EventPublic, "admin_token"}. ``route`` (group.clean_route-validated) is
        stored when the server does not have body["route_id"] yet; without it and unknown
        route_id: 400 "unknown route". 403 wrong create key, 409 too many upcoming."""
        raise NotImplementedError

    def update_event(self, eid: str, body: Any, admin_token: str) -> dict:
        """{"event": EventPublic}. 403 bad token, 409 started."""
        raise NotImplementedError

    def cancel_event(self, eid: str, admin_token: str) -> None:
        """Cancel (before the start) or delete (finished/cancelled). 403 bad token; a live
        race is stopped and nobody gets results."""
        raise NotImplementedError

    def signup(self, eid: str, profile: Any, category: Optional[str] = None) -> dict:
        """{"entry": EntrantPublic, "entry_token", "allowed_categories", "start_offset_s"
        (known after the gun, else None)}. ``profile`` is a
        RiderProfile dict from the rider: if the ProfileStore has that id, the stored profile
        is used instead (the database is authoritative). 400 bad profile/category, 409
        closed/full/already. After the gun the engine.add_entrant gives the start offset."""
        raise NotImplementedError

    def withdraw(self, eid: str, rider_id: str, entry_token: str) -> None:
        """Before the start: remove the entry. During the race: engine.withdraw (DNF).
        403 bad token, 404 not entered."""
        raise NotImplementedError

    def live(self, eid: str) -> dict:
        """{"phase", "t", "server_now", "field": [FieldEntry], "riders": [TickRow]}, for
        polling. Before the waiting room: field from entrants only, riders []. 404."""
        raise NotImplementedError

    def results(self, eid: str) -> dict:
        """Results JSON. 404 until the race has finished."""
        raise NotImplementedError

    def get_route(self, rid: str) -> dict:
        """A stored route's data (same shape as openride's /api/routes/{id}). 404."""
        raise NotImplementedError

    # ---- live feed (websocket handler and LocalRaceClient both use these) ------------------
    def subscribe(self, eid: str, send: Send, rider_id: Optional[str] = None,
                  token: Optional[str] = None) -> Callable[[], None]:
        """Follow an event's live messages: immediately "welcome", then "field" (if the
        waiting room is open), then every "field" / "tick" / "results" / "cancelled" (see
        docs/racing.md, "Websocket"). With rider_id+token the subscriber also speaks for
        that rider (rider_state); bad token: RaceError 403. 404 unknown event. Returns the
        unsubscribe function. ``send`` may be sync or async; one that raises is dropped."""
        raise NotImplementedError

    def rider_state(self, eid: str, rider_id: str, state: Any) -> None:
        """A real rider's state (raw; cleaned with protocol.clean_rider_state here) for the
        live engine. Only call for a subscriber authenticated as rider_id. Ignored when no
        race is live."""
        raise NotImplementedError

    # ---- HTTP --------------------------------------------------------------------------
    def app(self):
        """aiohttp web.Application with the routes in docs/racing.md, "Race server HTTP API",
        and the websocket at /api/race/ws. Starts/stops the scheduler with the app."""
        raise NotImplementedError


def run_race_server(host: str = "0.0.0.0", port: int = 8767, data_dir: Optional[Path] = None,
                    profile_store: str = "json", create_key: str = "", trust_proxy: bool = False) -> None:
    """``openride race-server``: data_dir defaults to config.home()/"race-server";
    profile_store as profiles.load_store (with home = data_dir)."""
    raise NotImplementedError
