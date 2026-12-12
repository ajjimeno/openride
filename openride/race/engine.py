"""The race simulation: every competitor on one road, timing, leaderboard and results.

Owned by the ENGINE builder (docs/racing.md, "Engine"). Pure: no I/O, no wall clock, no
asyncio. The hub (central or in-process) creates one RaceEngine per event at the gun,
calls ``tick(dt)`` every TICK_S, feeds real riders' states in with ``update_real`` and
publishes ``field()`` / ``rows()``; when ``done`` it stores ``results()``.

Bots ride on the same physics as the rider (physics.BikeModel, route grade at their
position) and draft each other and real riders (group.draft_saving) when the event allows.
Real riders are moved by their own openride: the engine only checks their claims are
plausible and extrapolates between updates (group.extrapolate style).
"""
from __future__ import annotations

from typing import Optional, Sequence

from .events import Entrant, Event
from ..route import Route

# Points (index 0 = first). Per category; a rider scores at a line only once per crossing.
FINISH_POINTS = [25, 20, 16, 13, 11, 10, 9, 8, 7, 6, 5, 4, 3, 2, 1]   # road race points jersey
SPRINT_POINTS = [10, 8, 6, 5, 4, 3, 2, 1]
KOM_POINTS = {"HC": [20, 15, 12, 10, 8, 6, 4, 2], "Cat 1": [10, 8, 6, 4, 2, 1],
              "Cat 2": [5, 3, 2, 1], "Cat 3": [2, 1], "Cat 4": [1]}
TRACK_STEP_M = 50.0          # every racer's time is recorded each this many metres (for gap_s)
DRAFT_RANGE_M = 15.0


class RaceEngine:
    def __init__(self, event: Event, route: Route, entrants: Sequence[Entrant], seed: int = 0):
        """``route`` is the ridden route (already out-and-back when event.out_and_back);
        one lap = route.length; race distance = event.laps x route.length.
        ``entrants``: real riders (is_bot False) and bots (from bots.make_field).

        Start offsets (seconds after the gun, fixed here): road race: the category's
        start_offset_s. Time trial: categories in event order, each from its
        start_offset_s; within a category real riders first (in sign-up order), then bots by
        ascending W/kg, one every event.tt_interval_s.
        Everyone starts at distance 0 in state "waiting"; t = 0."""
        raise NotImplementedError

    t: float           # race clock: seconds since the gun
    phase: str         # "racing" | "finished"

    @property
    def done(self) -> bool:
        """The race is over (phase "finished"): everyone finished / dnf / dns, or closed."""
        raise NotImplementedError

    def start_offset(self, rider_id: str) -> Optional[float]:
        raise NotImplementedError

    def add_entrant(self, entrant: Entrant) -> float:
        """A real rider signing up after the gun (within LATE_JOIN_S). Returns their start
        offset: road race the category's offset (they start behind); time trial the next
        free slot at least 30 s from now."""
        raise NotImplementedError

    def update_real(self, rider_id: str, state: dict) -> bool:
        """A real rider's state (protocol.clean_rider_state) at race time ``self.t``.

        Ignored (False) before their start, for bots, unknown ids, finished/dnf riders.
        ``state["distance"]`` is from their own start line: race distance. Plausibility: the
        distance may grow by at most MAX_SPEED_KMH/3.6 x (time since last update + 2 s) and
        never goes back; a bigger claim is clamped. Crossing the race distance finishes them
        (time interpolated within the update). state "riding" -> racing; first update after
        their start also marks them racing."""
        raise NotImplementedError

    def withdraw(self, rider_id: str) -> None:
        """The rider abandons: DNF (DNS before their start)."""
        raise NotImplementedError

    def tick(self, dt: float) -> None:
        """Advance the race by ``dt`` seconds (the hub passes TICK_S; must work for any
        0 < dt <= 1). In order: start riders whose offset has come; bots: draft from
        the gaps ahead (event.drafting and road only), BotBrain power, BikeModel.step on the
        route grade at their lap distance (route.at), move; real riders: extrapolate from
        their last update (at most STALE_S; then DNF); record timing point crossings and the
        TRACK_STEP_M time track; finish riders reaching event.distance_m (interpolated
        time); real riders not heard by start + LATE_JOIN_S -> DNS; close the race (phase
        finished, everyone still racing DNF) when nobody is left racing or waiting, at
        first finish + CLOSE_AFTER_S, or at MAX_RACE_S."""
        raise NotImplementedError

    def field(self) -> list[dict]:
        """FieldEntry for every competitor (docs/racing.md): id, name, category, is_bot,
        country, kit, wkg (FTP/weight, 1 dp), start_offset_s."""
        raise NotImplementedError

    def rows(self) -> list[dict]:
        """TickRow for every competitor, sorted by overall ``pos`` (docs/racing.md, "Live
        ranking"): id, state, distance, speed_kmh, power, wkg, lap, pos, cat_pos, time_s,
        gap_s, points, kom, draft."""
        raise NotImplementedError

    def leaderboard(self, category: Optional[str] = None) -> list[dict]:
        """rows() of one category (sorted by cat_pos), or all (by pos)."""
        raise NotImplementedError

    def draft_for(self, rider_id: str) -> float:
        """The draft (0..0.45) a rider gets from the riders ahead right now (0 when the event
        has no drafting)."""
        raise NotImplementedError

    def results(self) -> dict:
        """Results JSON (docs/racing.md, "Results"). Valid while racing too (provisional)."""
        raise NotImplementedError
