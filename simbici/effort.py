"""Live training numbers for the ride screen and the ride summary.

* W′bal: how much of your anaerobic work capacity (W′, the joules you can spend above critical
  power) is left, with the Skiba differential model (Skiba, Fulford, Clarke & Skiba 2015):

      above CP:  W′bal falls by (P - CP) per second
      below CP:  W′bal recovers at (CP - P) x (W′ - W′bal) / W′ per second

  so recovery is fast while you are nearly empty and well below CP, and slows as you refill.
  CP is the rider's cp_w setting, or FTP when that is 0; W′ is w_prime_kj (the Progress tab's
  critical-power fit estimates both).
* matches: hard efforts that each spent at least a quarter of W′ (MATCH_DRAIN); the next one
  counts only once a tenth of W′ has come back (MATCH_RECOVER), so one long effort is one match.
* time to empty: at the current power, seconds until W′bal reaches 0 (only above CP).
* NP, IF and TSS so far, the variability index (NP / average power) and, with heart rate, the
  efficiency factor (NP / average HR) and aerobic decoupling (Pw:HR, the second half's
  power-to-heart-rate ratio against the first half's; under 5 % on a steady ride means the
  aerobic base held up).

Everything here is fed one second at a time from the recorded samples (and W′bal from every
physics tick), so it costs nothing per update however long the ride.
"""
from __future__ import annotations

import math
from typing import Optional

MATCH_DRAIN = 0.25         # a match spends this share of W′ ...
MATCH_RECOVER = 0.10       # ... and the next counts once this share has come back
NP_WINDOW = 30             # s, Coggan's rolling average
DECOUPLING_MIN_S = 20 * 60   # decoupling says little about a shorter ride
W_PRIME_RANGE = (3.0, 50.0)  # kJ: the critical-power fit's plausible range (training.estimate_ftp)


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


class WBal:
    """W′ balance in joules, stepped with the power each physics tick."""

    def __init__(self, cp: float, w_prime_j: float):
        self.cp = max(1.0, float(cp))
        self.w0 = max(1.0, float(w_prime_j))
        self.w = self.w0
        self.min = self.w0
        self.matches = 0
        self._high = self.w0          # highest balance since the last match counted
        self._low: Optional[float] = None   # lowest balance during the last match (None: none in progress)
        self.below_s = 0.0            # seconds spent under a quarter of W′ ("in the red")
        self.power = 0.0

    def step(self, power: float, dt: float) -> None:
        if dt <= 0:
            return
        p = max(0.0, float(power or 0))
        self.power = p
        if p > self.cp:
            self.w -= (p - self.cp) * dt
        else:
            self.w += (self.cp - p) * (self.w0 - self.w) / self.w0 * dt
            self.w = min(self.w, self.w0)
        self.min = min(self.min, self.w)
        if self.w < 0.25 * self.w0:
            self.below_s += dt
        if self._low is None:
            self._high = max(self._high, self.w)
            if self._high - self.w >= MATCH_DRAIN * self.w0:
                self.matches += 1
                self._low = self.w
        else:
            self._low = min(self._low, self.w)
            if self.w - self._low >= MATCH_RECOVER * self.w0:
                self._low = None
                self._high = self.w

    @property
    def fraction(self) -> float:
        return self.w / self.w0

    def time_to_empty(self) -> Optional[float]:
        """Seconds until W′bal reaches 0 at the current power; None below CP."""
        if self.power <= self.cp:
            return None
        return max(0.0, self.w) / (self.power - self.cp)

    def state(self) -> dict:
        tte = self.time_to_empty()
        return {"j": round(self.w), "pct": round(self.fraction * 100), "w_prime_j": round(self.w0),
                "cp": round(self.cp), "matches": self.matches,
                "empty_in_s": None if tte is None else round(tte)}

    def summary(self) -> dict:
        return {"cp": round(self.cp), "w_prime_j": round(self.w0), "min_j": round(self.min),
                "min_pct": round(self.min / self.w0 * 100), "matches": self.matches,
                "red_s": round(self.below_s)}


class Effort:
    """NP / IF / TSS so far and the efficiency numbers, from 1 Hz recorded samples."""

    def __init__(self, ftp: float):
        self.ftp = max(1.0, float(ftp))
        self.n = 0
        self.power_sum = 0.0
        self._window: list[float] = []     # the last NP_WINDOW seconds of power
        self._win_sum = 0.0
        self._p4_sum = 0.0                 # sum of the 30 s average to the 4th power
        self._p4_n = 0
        self._pw: list[float] = []         # power and HR of the samples with HR, for decoupling
        self._hr: list[float] = []

    def add(self, power: float, hr: float = 0.0) -> None:
        p = float(power or 0)
        self.n += 1
        self.power_sum += p
        self._window.append(p)
        self._win_sum += p
        if len(self._window) > NP_WINDOW:
            self._win_sum -= self._window.pop(0)
        if len(self._window) == NP_WINDOW:
            self._p4_sum += (self._win_sum / NP_WINDOW) ** 4
            self._p4_n += 1
        if _num(hr) and hr > 0:
            self._pw.append(p)
            self._hr.append(float(hr))

    def np(self) -> float:
        """Same as session.normalized_power over the same powers (the average under 30 s)."""
        if self._p4_n:
            return (self._p4_sum / self._p4_n) ** 0.25
        return self.power_sum / self.n if self.n else 0.0

    def decoupling(self) -> Optional[float]:
        """Pw:HR drift in %: (first half power/HR) / (second half power/HR) - 1. None if too short."""
        n = len(self._hr)
        if n < DECOUPLING_MIN_S:
            return None
        h = n // 2
        a = sum(self._pw[:h]) / max(1.0, sum(self._hr[:h]))
        b = sum(self._pw[h:]) / max(1.0, sum(self._hr[h:]))
        if a <= 0 or b <= 0:
            return None
        return (a / b - 1) * 100

    def state(self) -> dict:
        np_ = self.np()
        avg = self.power_sum / self.n if self.n else 0.0
        if_ = np_ / self.ftp
        out = {"np": round(np_), "if": round(if_, 2), "tss": round(self.n * np_ * if_ / (self.ftp * 3600) * 100, 1),
               "vi": round(np_ / avg, 2) if avg > 0 else None}
        if self._hr:
            out["ef"] = round(np_ / (sum(self._hr) / len(self._hr)), 2)
        d = self.decoupling()
        if d is not None:
            out["decoupling_pct"] = round(d, 1)
        return out


def cp_and_w_prime(settings) -> tuple[float, float]:
    """(CP in W, W′ in J) from the settings: cp_w (0 = FTP) and w_prime_kj."""
    cp = getattr(settings, "cp_w", 0) or settings.ftp_w
    wkj = getattr(settings, "w_prime_kj", 20.0) or 20.0
    wkj = min(max(float(wkj), W_PRIME_RANGE[0]), W_PRIME_RANGE[1])
    return float(cp), wkj * 1000.0
