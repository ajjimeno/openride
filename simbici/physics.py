"""Cycling physics: turns rider power into virtual speed on a given grade."""
from __future__ import annotations

import math
from dataclasses import dataclass

G = 9.80665


@dataclass
class BikeModel:
    mass_kg: float = 84.0          # rider + bike
    cda: float = 0.32
    crr: float = 0.004
    efficiency: float = 0.97
    wheel_inertia_kg: float = 1.2  # equivalent rotating mass

    def air_density(self, altitude_m: float) -> float:
        return 1.225 * math.exp(-max(0.0, altitude_m) / 8500.0)

    def resist_force(self, v: float, grade_pct: float, altitude_m: float = 0.0, wind: float = 0.0) -> float:
        theta = math.atan(grade_pct / 100.0)
        gravity = self.mass_kg * G * math.sin(theta)
        rolling = self.mass_kg * G * math.cos(theta) * self.crr
        va = v + wind
        aero = 0.5 * self.air_density(altitude_m) * self.cda * va * abs(va)
        return gravity + rolling + aero

    def step(self, v: float, power_w: float, grade_pct: float, dt: float, altitude_m: float = 0.0) -> float:
        """Advance speed v (m/s) by dt seconds. Integrates in small sub-steps for stability."""
        m_eff = self.mass_kg + self.wheel_inertia_kg
        n = max(1, int(math.ceil(dt / 0.05)))
        h = dt / n
        for _ in range(n):
            drive = power_w * self.efficiency / max(v, 1.0)  # avoid infinite force at standstill
            if power_w <= 0:
                drive = 0.0
            f = drive - self.resist_force(v, grade_pct, altitude_m)
            v = v + f / m_eff * h
            if v < 0.0:
                v = 0.0  # no rolling backwards
        return v

    def steady_speed(self, power_w: float, grade_pct: float, altitude_m: float = 0.0) -> float:
        """Speed where power balances resistance (bisection)."""
        lo, hi = 0.0, 40.0
        for _ in range(60):
            mid = (lo + hi) / 2
            need = self.resist_force(mid, grade_pct, altitude_m) * mid / self.efficiency
            if need > power_w:
                hi = mid
            else:
                lo = mid
        return lo
