"""Drafting on the track: the share of air drag saved behind a derny or another rider.

A derny (a small motorbike with its driver sitting up) punches a big hole in the air: right on
its back wheel you save 40-60% of your drag, and the shelter fades quickly as the gap opens.
Behind another rider it is the road model (group.draft_saving): about 30% on the wheel.

`gap` is the distance (m) from your front wheel to the back of whatever is ahead; `side` is
how far (m) you are beside its line, up or down the track: the shelter is only straight behind.
"""
from __future__ import annotations

import math

from ..group import draft_saving

DERNY_MAX = 0.60       # right on the roller
DERNY_FADE_M = 2.2     # the shelter falls to 1/e every 2.2 m of gap
DERNY_REACH_M = 20.0   # nothing past this
SIDE_FULL_M = 0.35     # fully behind within this much of its line
SIDE_NONE_M = 1.0      # none from this far beside it


def derny_draft(gap: float) -> float:
    """Share of air drag saved `gap` metres behind a derny (0..0.6)."""
    if gap < -0.5 or gap > DERNY_REACH_M:     # beside it or past it, or too far back
        return 0.0
    g = max(0.3, gap)
    return DERNY_MAX * math.exp(-(g - 0.3) / DERNY_FADE_M)


def wheel_draft(gap: float) -> float:
    """Share of air drag saved `gap` metres behind one rider (the road's curve)."""
    return draft_saving([gap])


def side_factor(side: float) -> float:
    """How much of the shelter is left `side` metres off the line of what is ahead."""
    d = abs(side)
    if d <= SIDE_FULL_M:
        return 1.0
    if d >= SIDE_NONE_M:
        return 0.0
    return 1.0 - (d - SIDE_FULL_M) / (SIDE_NONE_M - SIDE_FULL_M)


def shelter(kind: str, gap: float, side: float = 0.0) -> float:
    """Shelter behind one thing on the track: kind "derny" or "rider"."""
    base = derny_draft(gap) if kind == "derny" else wheel_draft(gap)
    return base * side_factor(side)
