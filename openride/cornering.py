"""Braking for bends: a speed limit from the road's curvature, and the braking before it.

Physics alone lets a coasting rider fly through a 20 m hairpin at 80 km/h. A real rider brakes
before the bend so that the sideways (centripetal) acceleration v²/R stays within what tyres and
nerves allow on a road bike, about 0.45 g, and brakes at a comfortable rate to get there.

``CornerLimit(route)`` works this out once per ride from the route geometry:

* the curvature at every resampled point: the change of heading between the chord that reaches
  CHORD_M back and the one that reaches CHORD_M ahead, over the distance between their middles
  (exactly 1/R on a circle, and smoothed over 2 x CHORD_M of road, so GPS wiggles don't count);
* the bend's speed limit ``sqrt(LATERAL_G * g * R)`` (no limit above FREE_MS);
* a braking envelope: the fastest speed at each point from which braking at BRAKE_G still gets
  down to every limit ahead in time (a backward pass), so braking starts before the bend.

``cap(v_before, v_physics, d, dt)`` is what the ride applies after the physics step: only a speed
above the envelope is cut, by at most MAX_BRAKE_G x g x dt per step. It never adds speed and never
touches power: pedalling into a bend too fast just means braking.

The session (session.py) and the pacers (pacer.py) use it on solo rides, unless the rider turns
"corner_braking" off. Races don't: the race server's bots and its power check model free speed,
so every racer rides the same physics (docs/racing.md).
"""
from __future__ import annotations

import bisect
import math
from typing import Optional

from .physics import G

LATERAL_G = 0.45       # sideways acceleration held through a bend (a confident road rider, dry road)
BRAKE_G = 0.30         # planned braking into a bend: firm but comfortable
MAX_BRAKE_G = 0.50     # the hardest braking, when already too fast (the setting just turned on)
CHORD_M = 20.0         # curvature from chords this long each side (smoothed over 2 x this)
MIN_RADIUS_M = 8.0     # the tightest turn (a U-turn at an out and back's top: about 21 km/h)
FREE_MS = 40.0         # limits above this (144 km/h) are no limit
_EARTH_R = 6371000.0


def _xy(lat: list, lon: list) -> tuple[list, list]:
    """Local flat metres (equirectangular about the route's middle latitude)."""
    lat0 = math.radians(sum(lat) / len(lat)) if lat else 0.0
    kx = math.cos(lat0) * math.pi / 180.0 * _EARTH_R
    ky = math.pi / 180.0 * _EARTH_R
    return [x * kx for x in lon], [y * ky for y in lat]


def curvature(lat: list, lon: list, dist: list, loop: bool = False, chord: float = CHORD_M) -> list[float]:
    """Signed curvature (1/m, positive turning left) at every point of a route."""
    n = len(dist)
    if n < 3:
        return [0.0] * n
    xs, ys = _xy(lat, lon)
    length = dist[-1]

    def at(d: float) -> Optional[tuple[float, float]]:
        if loop and length > 0:
            d %= length
        elif d < 0 or d > length:
            return None
        i = max(0, min(n - 2, bisect.bisect_right(dist, d) - 1))
        seg = dist[i + 1] - dist[i]
        f = 0.0 if seg <= 0 else (d - dist[i]) / seg
        return xs[i] + (xs[i + 1] - xs[i]) * f, ys[i] + (ys[i + 1] - ys[i]) * f

    out = []
    for i in range(n):
        p, a, b = (xs[i], ys[i]), at(dist[i] - chord), at(dist[i] + chord)
        if a is None or b is None:
            out.append(0.0)
            continue
        h1 = math.atan2(p[1] - a[1], p[0] - a[0])
        h2 = math.atan2(b[1] - p[1], b[0] - p[0])
        turn = math.atan2(math.sin(h2 - h1), math.cos(h2 - h1))      # (-pi, pi], left positive
        out.append(turn / chord)
    return out


def speed_limits(curv: list[float], lateral_g: float = LATERAL_G) -> list[float]:
    """The fastest speed (m/s) through each point: v²/R = lateral_g x g."""
    out = []
    for k in curv:
        r = max(MIN_RADIUS_M, 1.0 / abs(k)) if k else math.inf
        out.append(min(FREE_MS, math.sqrt(lateral_g * G * r)))
    return out


def brake_envelope(limits: list[float], dist: list[float], loop: bool = False,
                   brake_g: float = BRAKE_G) -> list[float]:
    """At each point, the fastest speed from which braking at brake_g meets every limit ahead."""
    n = len(limits)
    env = list(limits)
    a2 = 2.0 * brake_g * G
    for _ in range(2 if loop else 1):     # a loop: the bends just after the line come round again
        if loop and n > 1:
            env[-1] = min(env[-1], env[0])
        for i in range(n - 2, -1, -1):
            env[i] = min(env[i], math.sqrt(env[i + 1] ** 2 + a2 * max(0.0, dist[i + 1] - dist[i])))
    return env


class CornerLimit:
    """A route's braking envelope, for the ride loop (see the module doc)."""

    def __init__(self, route, lateral_g: float = LATERAL_G, brake_g: float = BRAKE_G):
        self.dist = list(route.dist)
        self.length = route.length
        self.loop = bool(route.loop)
        self.curv = curvature(route.lat, route.lon, self.dist, self.loop)
        self.limits = speed_limits(self.curv, lateral_g)
        self.env = brake_envelope(self.limits, self.dist, self.loop, brake_g)

    def _lookup(self, arr: list[float], d: float) -> float:
        if self.loop and self.length > 0:
            d %= self.length
        d = max(0.0, min(self.length, d))
        i = max(0, min(len(self.dist) - 2, bisect.bisect_right(self.dist, d) - 1))
        seg = self.dist[i + 1] - self.dist[i]
        f = 0.0 if seg <= 0 else (d - self.dist[i]) / seg
        return arr[i] + (arr[i + 1] - arr[i]) * f

    def limit(self, d: float) -> float:
        """The braking envelope at ride distance d (m/s)."""
        if len(self.dist) < 2:
            return math.inf
        return self._lookup(self.env, d)

    def radius(self, d: float) -> float:
        """The bend's radius at d (m; inf on a straight)."""
        if len(self.dist) < 2:
            return math.inf
        k = abs(self._lookup(self.curv, d))
        return 1.0 / k if k > 1e-6 else math.inf

    def cap(self, v_before: float, v_physics: float, d: float, dt: float) -> float:
        """The speed after a step of dt seconds from distance d: v_physics, unless that is
        faster than the envelope over the step, then braked toward it (MAX_BRAKE_G at most)."""
        lim = min(self.limit(d), self.limit(d + max(v_before, v_physics) * dt))
        if v_physics <= lim:
            return v_physics
        return max(lim, min(v_physics, v_before - MAX_BRAKE_G * G * dt))
