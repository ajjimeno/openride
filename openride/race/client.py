"""This openride talking to a race server: the central one, or one running in this process.

Owned by the CLIENT builder (docs/racing.md, "Client"). The local server (server.py)
holds one RaceController. It reaches the race server through a RaceClient: a
RemoteRaceClient (HTTP + websocket to ``settings.race_server_url``) or a LocalRaceClient
(calls an in-process hub.RaceHub directly, when race_server_url is empty). Both behave
the same: same methods, same message dicts, same RaceError(status, message).

Everything received from a remote server is validated (protocol.clean_tick / clean_field,
events.Event.from_dict is NOT used for remote data: event dicts are only displayed).
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Optional

from .hub import RaceError, RaceHub   # noqa: F401  (RaceError is part of this module's API)
from .profiles import RiderProfile

OnMessage = Callable[[dict], None]


class RaceFeed:
    """One live connection to an event (rider or spectator)."""

    status: str          # "connecting" | "connected" | "unreachable" | "closed"
    error: str
    offset: float        # server clock - local clock (s), from welcome/pong (min-RTT filter)
    field: dict          # rider id -> FieldEntry
    tick: Optional[dict]     # last clean "tick"
    results: Optional[dict]  # set when "results" arrives

    def send_state(self, state: dict) -> None:
        """Our rider's latest state (protocol.clean_rider_state shape); sent every SEND_EVERY,
        latest wins. No-op for spectators."""
        raise NotImplementedError

    def server_now(self) -> float:
        """time.time() + offset."""
        raise NotImplementedError

    async def close(self) -> None:
        raise NotImplementedError


class RaceClient:
    """The race server's API, as coroutines. Errors raise RaceError(status, message)
    (a remote server that can't be reached: RaceError(503, ...))."""

    url: str = ""        # "" for the in-process hub

    async def info(self) -> dict: raise NotImplementedError
    async def list_events(self, status: Optional[str] = None) -> dict: raise NotImplementedError
    async def get_event(self, eid: str) -> dict: raise NotImplementedError
    async def create_event(self, body: dict, route: Optional[dict] = None) -> dict: raise NotImplementedError
    async def update_event(self, eid: str, body: dict, admin_token: str) -> dict: raise NotImplementedError
    async def cancel_event(self, eid: str, admin_token: str) -> None: raise NotImplementedError
    async def signup(self, eid: str, profile: RiderProfile, category: Optional[str] = None) -> dict: raise NotImplementedError
    async def withdraw(self, eid: str, rider_id: str, entry_token: str) -> None: raise NotImplementedError
    async def live(self, eid: str) -> dict: raise NotImplementedError
    async def results(self, eid: str) -> dict: raise NotImplementedError
    async def fetch_route(self, rid: str) -> dict:
        """The event's route (group.clean_route-validated for remote servers)."""
        raise NotImplementedError

    async def connect(self, eid: str, on_message: OnMessage, rider_id: Optional[str] = None,
                      token: Optional[str] = None) -> RaceFeed:
        """Open the live feed (spectator when rider_id is None). ``on_message`` gets every
        clean message dict. Remote: reconnects every 3 s until closed."""
        raise NotImplementedError

    async def close(self) -> None: raise NotImplementedError


class LocalRaceClient(RaceClient):
    def __init__(self, hub: RaceHub):
        raise NotImplementedError


class RemoteRaceClient(RaceClient):
    def __init__(self, url: str, create_key: str = ""):
        """``url`` as typed in settings (group.host_url normalises it)."""
        raise NotImplementedError


class RaceController:
    """What the local server needs: the browser's /api/race/* endpoints call these, the
    ticker calls ``view`` / ``draft_gaps`` / ``feed_session`` 4x a second.

    Tokens (admin and entry) are kept in ``tokens_path`` (``<home>/race_tokens.json``),
    keyed by f"{client.url or 'local'}|{event_id}"."""

    def __init__(self, client: RaceClient, tokens_path: Path, profile: Callable[[], RiderProfile]):
        raise NotImplementedError

    joined: Optional[dict]     # {"event_id", "role": "rider"|"spectator", "category"} or None
    follow: Optional[str]      # rider id the camera follows (None: us, or the leader when spectating)

    async def join(self, eid: str) -> dict:
        """Ride the event (must be signed up): open the rider feed, copy the route locally.
        Returns {"event", "route_id", "out_and_back", "start_at_local"} for the browser to
        open the waiting room; server.py then creates the RideSession (state "ready")."""
        raise NotImplementedError

    async def spectate(self, eid: str) -> dict:
        """Watch without riding: spectator feed, route copied. Same return as join."""
        raise NotImplementedError

    async def leave(self) -> None:
        """Close the feed; a rider still racing withdraws (DNF)."""
        raise NotImplementedError

    def my_start_local(self) -> Optional[float]:
        """When our start comes, in local time.time() (start_at + our start_offset_s -
        offset); None when not riding an event."""
        raise NotImplementedError

    def feed_session(self, snap: Optional[dict]) -> None:
        """Send our rider's state from the session snapshot (distance, speed_kmh, power,
        cadence, hr, elapsed, state)."""
        raise NotImplementedError

    def draft_gaps(self, my_distance: float) -> list:
        """Gaps (m) to every racing competitor ahead, for group.draft_saving ([] when the
        event has no drafting)."""
        raise NotImplementedError

    def view(self, my_distance: Optional[float] = None) -> Optional[dict]:
        """RaceView (docs/racing.md) for the browser, or None when not in an event."""
        raise NotImplementedError

    def set_follow(self, rider_id: Optional[str]) -> None:
        raise NotImplementedError


def make_client(settings: Any, hub_factory: Callable[[], RaceHub]) -> RaceClient:
    """RemoteRaceClient(settings.race_server_url, settings.race_create_key) when the URL is
    set, else LocalRaceClient(hub_factory()) (the factory makes / returns the in-process hub)."""
    raise NotImplementedError
