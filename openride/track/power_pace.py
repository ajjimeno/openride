"""The derny paced by power: its speed is set so that riding on its wheel, with the shelter,
takes a target power. The target is either fixed (zone 2, or a % of FTP) or a workout's,
step by step (ramps, intervals and recoveries all come through the derny's speed).

  * Speed from power: the track bike's own physics (rolling on the boards and air drag, the
    air drag less the shelter of sitting on the derny's wheel), solved for the speed.
  * Workouts: the derny looks a little ahead (``LEAD_S``) so the change is under way as the
    step starts, warns a few seconds before (``WARN_S``: "Derny up", the step's name), and
    winds up and eases off faster than with a fixed speed, so a 30/15 still works.
  * Cruise control (``cruise``): what the rider really puts out at a given speed differs from
    the model (position, the gap you hold, a power meter that reads high). With cruise on,
    the derny driver watches your power while you are on the wheel and corrects his speed,
    slowly, at most ``CRUISE_KMH_PER_LAP`` per lap, as a real driver responding would.
"""
from __future__ import annotations

from typing import Callable, Optional

from ..physics import G
from .derny import WHEEL_GAP
from .draft import derny_draft

LEAD_S = 1.5               # the derny starts changing this long before a workout step
WARN_S = 3.0               # and warns this long before
WARN_CHANGE = 0.05         # a step at least 5% harder or easier gets a warning
CRUISE_KMH_PER_LAP = 0.5   # the cruise control's correction, at most per lap
CRUISE_TAU_S = 20.0        # the rider's power, averaged over about this long
CRUISE_SETTLE_S = 15.0     # on the wheel this long before the driver corrects anything
TRIM_MAX_KMH = 12.0
MIN_KMH, MAX_KMH = 15.0, 85.0
# a workout on the derny: faster changes than a set-speed session (m/s^2)
WORKOUT_ACCEL_UP, WORKOUT_ACCEL_DOWN = 0.8, 0.6
ON_WHEEL_SHELTER = derny_draft(WHEEL_GAP)     # the shelter a rider sitting on the wheel gets


def power_needed(v: float, mass_kg: float, cda: float, crr: float, shelter: float,
                 efficiency: float = 0.976, rho: float = 1.2) -> float:
    """Watts at the pedals to hold v (m/s) on the flat boards in still air."""
    f = mass_kg * G * crr + 0.5 * rho * cda * (1.0 - shelter) * v * v
    return f * v / max(0.5, efficiency)


def speed_for_power(watts: float, mass_kg: float, cda: float, crr: float, shelter: float,
                    efficiency: float = 0.976, rho: float = 1.2) -> float:
    """The speed (km/h) at which holding the wheel takes `watts` (bisection: power rises
    with speed)."""
    lo, hi = 0.0, MAX_KMH / 3.6
    if watts <= 0:
        return MIN_KMH
    for _ in range(60):
        mid = (lo + hi) / 2
        if power_needed(mid, mass_kg, cda, crr, shelter, efficiency, rho) < watts:
            lo = mid
        else:
            hi = mid
    return max(MIN_KMH, min(MAX_KMH, lo * 3.6))


class PowerPace:
    """The derny driver's speed for a power target.

    ``solve(watts) -> km/h`` is speed_for_power with the rider's bike; ``target(t)`` gives the
    target watts at ride time t (None: no target, the derny holds its speed), ``upcoming(t)``
    (workouts) the next step: (seconds to it, its watts, its label) or None.
    """

    def __init__(self, solve: Callable[[float], float], target: Callable[[float], Optional[float]],
                 upcoming: Optional[Callable[[float], Optional[tuple]]] = None, cruise: bool = False,
                 lap_m: float = 250.0, model_power: Optional[Callable[[float], float]] = None):
        self.solve = solve
        self.target = target
        self.upcoming = upcoming
        self.cruise = cruise
        self.lap_m = lap_m
        self.model_power = model_power     # watts the model says holding the wheel at km/h takes
        self.kmh: Optional[float] = None   # the pace asked of the derny
        self.trim_kmh = 0.0                # the cruise control's correction
        self.avg_w: Optional[float] = None
        self.avg_model_w: Optional[float] = None
        self.on_wheel_s = 0.0
        self._warned: set = set()
        self.cues: list[dict] = []

    def update(self, dt: float, t: float, power_w: float, derny_kmh: float, on_wheel: bool) -> Optional[float]:
        """The pace (km/h) for the derny now. t: ride clock; power_w: the rider's power now."""
        w = self.target(t + LEAD_S)
        # a warning before a workout step that changes the effort
        if self.upcoming is not None:
            nxt = self.upcoming(t)
            if nxt is not None:
                secs, watts, label, key = nxt
                now_w = self.target(t)
                if (0 < secs <= WARN_S and key not in self._warned and watts is not None and now_w
                        and abs(watts - now_w) >= WARN_CHANGE * now_w):
                    self._warned.add(key)
                    self.cues.append({"kind": "derny_up" if watts > now_w else "derny_down",
                                      "label": label, "target_w": round(watts)})
        # the cruise control: correct the model by what the rider really pushes on the wheel
        if self.cruise and dt > 0:
            if on_wheel and power_w > 0:
                self.on_wheel_s += dt
                k = min(1.0, dt / CRUISE_TAU_S)
                model = self.model_power(derny_kmh) if self.model_power else None
                self.avg_w = power_w if self.avg_w is None else self.avg_w + (power_w - self.avg_w) * k
                if model:
                    self.avg_model_w = model if self.avg_model_w is None else self.avg_model_w + (model - self.avg_model_w) * k
                tw = self.target(t)
                if self.on_wheel_s >= CRUISE_SETTLE_S and tw and self.avg_model_w and self.avg_w:
                    ratio = max(0.5, min(2.0, self.avg_w / self.avg_model_w))   # you : the model
                    want = self.solve(tw / ratio) - self.solve(tw)
                    want = max(-TRIM_MAX_KMH, min(TRIM_MAX_KMH, want))
                    rate = CRUISE_KMH_PER_LAP * max(derny_kmh / 3.6, 1.0) / self.lap_m     # km/h per s
                    self.trim_kmh += max(-rate * dt, min(rate * dt, want - self.trim_kmh))
            else:
                self.on_wheel_s = 0.0
        if w is not None:
            self.kmh = max(MIN_KMH, min(MAX_KMH, self.solve(w) + self.trim_kmh))
        return self.kmh

    def take_cues(self) -> list[dict]:
        out, self.cues = self.cues, []
        return out

    def state(self, t: float) -> dict:
        tw = self.target(t)
        out = {"target_w": None if tw is None else round(tw), "trim_kmh": round(self.trim_kmh, 1),
               "cruise": self.cruise}
        if self.avg_w is not None and self.cruise:
            out["avg_w"] = round(self.avg_w)
        if self.upcoming is not None:
            nxt = self.upcoming(t)
            if nxt is not None and nxt[0] <= WARN_S + 2 and nxt[1] is not None:
                out["next"] = {"in_s": round(nxt[0], 1), "target_w": round(nxt[1]), "label": nxt[2]}
        return out


def zone2_fraction(settings) -> float:
    """The middle of the rider's zone 2, as a fraction of FTP (zones.py: Z2 is between the
    first two edges; 0.65 with the default zones)."""
    from .. import zones
    ftp = max(1.0, float(getattr(settings, "ftp_w", 200) or 200))
    edges = zones.power_edges(settings, ftp)
    if len(edges) >= 2:
        return (edges[0] + edges[1]) / 2 / ftp
    return 0.65


__all__ = ["PowerPace", "power_needed", "speed_for_power", "zone2_fraction", "ON_WHEEL_SHELTER",
           "WORKOUT_ACCEL_UP", "WORKOUT_ACCEL_DOWN"]
