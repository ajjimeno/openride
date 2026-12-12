"""Computer-controlled riders: who they are and how hard they pedal.

Owned by the ENGINE builder (docs/racing.md, "Bots"). Pure: no I/O, no clock, no global
random state; every random choice comes from the ``random.Random`` passed in, so a race
with the same seed replays exactly.
"""
from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Optional, Sequence

from .events import Category, Entrant, Event
from .profiles import RiderProfile

BOT_PREFIX = "bot-"          # generated bots' ids start with this
DEFAULT_WEIGHTS = (55.0, 90.0)


def generate_bots(category: Category, n: int, seed: int, *, taken: Sequence[str] = ()) -> list[RiderProfile]:
    """``n`` bot profiles that belong in ``category``.

    - W/kg spread evenly over the category's range (max_wkg None: up to min_wkg + 1.0;
      min_wkg 0: from max(1.5, max_wkg - 1.0)), shuffled; weight uniform in DEFAULT_WEIGHTS;
      ftp_w = round(wkg x weight); bike_weight_kg 8.
    - id ``f"bot-{category.id.lower()}-{i}-{seed % 65536:04x}"``, unique against ``taken``.
    - a name (first name + surname from built-in lists, never a real pro's), a country,
      kit colours; is_bot True; category = category.id.
    Deterministic for a given (category, n, seed)."""
    raise NotImplementedError


def make_field(event: Event, roster: Sequence[RiderProfile], seed: int) -> list[Entrant]:
    """The bots for an event: for each category, ``category.bots`` Entrants (is_bot True).

    Bots come first from ``roster`` (profiles with is_bot from the ProfileStore whose
    category_for(...) is that category, in roster order, each used once), then are
    generated (generate_bots) for the rest. Real entrants are not included. joined_at 0,
    token_hash "". Deterministic for a given (event, roster, seed)."""
    raise NotImplementedError


@dataclass
class BotContext:
    """What a bot sees when it picks its power for the next tick (the engine fills it)."""
    t: float                    # race clock (s since the gun)
    elapsed: float              # s since this bot's own start
    distance: float             # race distance (m)
    to_finish_m: float          # race distance left
    speed: float                # m/s
    grade: float                # % at the bot's position
    draft: float                # 0..0.45, fraction of air drag saved now
    gap_ahead_m: Optional[float]     # to the nearest rider ahead (None: nobody within 200 m)
    gap_behind_m: Optional[float]    # to the nearest rider behind (None: nobody within 200 m)
    speed_ahead: Optional[float]     # that rider's speed (m/s)
    group_size: int             # riders within 10 m gaps of each other, this bot included
    climb_left_m: Optional[float]    # metres to the top of the climb it is on (None: not climbing)
    to_sprint_m: Optional[float]     # metres to the next sprint/kom line, if within 1 km
    sprint_kind: Optional[str]       # "sprint" | "kom" for that line
    fmt: str                    # "tt" | "road"


class BotBrain:
    """Picks a bot's power every tick. One per bot; holds its pacing state.

    ``difficulty`` multiplies the profile's FTP (Event.bot_difficulty). ``rng`` is the
    bot's own Random (the engine seeds it from the race seed and the bot's index).
    Behaviour (docs/racing.md, "Bot behaviour"): time trial: even pacing at the power it
    can hold for the expected duration, a little harder uphill, easing on descents; road
    race: ride in the pack at the speed of the wheel ahead, follow moves, attack on climbs
    with a probability from its strength, sprint for points lines and the finish, limited
    by an anaerobic reserve (W') that drains above FTP and refills below it."""

    def __init__(self, profile: RiderProfile, difficulty: float, rng: random.Random):
        raise NotImplementedError

    @property
    def ftp(self) -> float:
        """Effective FTP: profile.ftp_w x difficulty."""
        raise NotImplementedError

    def power(self, ctx: BotContext, dt: float) -> float:
        """Watts for the next ``dt`` seconds (>= 0, <= 2.5 x ftp). Updates W' and pacing."""
        raise NotImplementedError
