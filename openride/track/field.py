"""Everything else on the track with you: the derny now, computer riders in phase 2.

Each one is a ``TrackRider``: where it is (``pos``, metres along the black line in the same
frame as your own ride: 0 is where your ride started, laps keep counting), how far up the
track it rides (``lane``), its speed, and ``tick`` to move it. The field works out the
shelter you get from whatever is just ahead of you and the gaps the HUD shows.

Phase 2 (bunch races) adds riders that implement the same interface: they get the rider's
state through ``Rider`` and can draft one another with ``shelter_for``.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Protocol

from . import draft
from .velodrome import LENGTH

BIKE_M = 1.75      # a track bike, wheel to wheel
DERNY_M = 2.10     # a derny with its driver


@dataclass
class Rider:
    """Where you are, as the others see it."""
    pos: float = 0.0
    lane: float = 0.0
    speed: float = 0.0
    lap_length: float = LENGTH


class TrackRider(Protocol):
    kind: str          # "derny" | "rider"
    length: float      # metres, front to back
    pos: float         # metres along the black line (front of it), your ride's frame
    lane: float
    speed: float       # m/s

    def tick(self, dt: float, me: Rider, elapsed: float) -> None: ...

    def state(self, me: Rider) -> dict: ...


def gap_to(other: TrackRider, me: Rider, front_m: float = BIKE_M / 2) -> float:
    """Metres from your front wheel to the back of `other`, along the track and around the
    lap: always in [-lap/2, lap/2) so something just behind you is a small negative gap."""
    L = me.lap_length
    g = other.pos - other.length - (me.pos + front_m)
    return (g + L / 2) % L - L / 2


def shelter_for(me: Rider, others: list[TrackRider]) -> float:
    """The best shelter you have from the riders and dernys ahead of you, 0..0.6."""
    best = 0.0
    for o in others:
        best = max(best, draft.shelter(o.kind, gap_to(o, me), o.lane - me.lane))
    return best


class Field:
    def __init__(self, others: Optional[list[TrackRider]] = None):
        self.others: list[TrackRider] = list(others or [])

    def tick(self, dt: float, me: Rider, elapsed: float) -> None:
        for o in self.others:
            o.tick(dt, me, elapsed)

    def shelter(self, me: Rider) -> float:
        return shelter_for(me, self.others)

    def state(self, me: Rider) -> list[dict]:
        return [o.state(me) for o in self.others]
