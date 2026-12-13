"""ERG easing: keep a rider whose cadence drops from stalling against the trainer.

In ERG the trainer holds watts = torque x cadence, so when cadence falls it brakes harder,
which slows the legs further, until the rider grinds to a halt (the "spiral of death");
some trainers also drop ERG then. ErgEase sits between the wanted ERG target and what is
sent to the trainer:

* low cadence (below ``erg_low_cadence_rpm`` for LOW_HOLD_S, at a target of at least
  MIN_TARGET_FTP x FTP), or cadence falling fast with power short of the target: the
  command drops to target x (cadence / EASE_REF_RPM)^2, never below the floor. The torque
  that asks of the legs falls with the cadence, so the rider can spin back up.
* a full stop (no cadence, no power for STOP_HOLD_S): the command drops to the floor
  (FLOOR_FTP x FTP), so the pedals turn again; once they do it is eased as above. This
  also starts a ride from a standstill under a hard target.
* cadence back above the threshold + RECOVER_MARGIN_RPM for RECOVER_HOLD_S: ramp back to
  the full target, at target / ``erg_ramp_s`` W/s and never faster than MAX_RISE_WPS.
* step-ups (a workout's next step, ERG switched on mid-ride...) of STEP_W or more are
  spread over ``erg_step_ramp_s`` (0 = at once). Drops always go out at once.

``erg_ease`` off = the old behaviour for low cadence (the target goes out as it is).
Low cadence counts once a cadence has been seen: a trainer that reports none is only
released on a full stop (no watts), and ramps back when the watts return.
"""
from __future__ import annotations

from collections import deque
from typing import Optional

STOP_RPM = 10.0          # below this the pedals are not turning
STOP_HOLD_S = 1.0
LOW_HOLD_S = 2.0
RECOVER_MARGIN_RPM = 5.0
RECOVER_HOLD_S = 1.0
FALL_RPM_S = 15.0        # cadence falling this fast...
FALL_POWER_FRAC = 0.85   # ...with power below this share of the target: ease at once
FALL_WINDOW_S = 1.0
MIN_TARGET_FTP = 0.5     # low cadence at easy targets is fine: no easing below this share of FTP
EASE_REF_RPM = 90.0
FLOOR_FTP = 0.25         # eased never below this share of FTP (and at least FLOOR_MIN_W)
FLOOR_MIN_W = 30.0
MAX_RISE_WPS = 100.0     # the fastest the command ever climbs back after easing
STEP_W = 20.0            # a target jump this big between two updates is a "step"
SEEN_CADENCE_RPM = 20.0
STOP_W = 20.0            # below this (and no cadence) nobody is pedalling


class ErgEase:
    def __init__(self):
        self.reset()
        self.seen_cadence = False

    def reset(self) -> None:
        """ERG is off: forget everything about the current target (not whether the trainer
        has a cadence)."""
        self.state = "normal"          # normal | low | stopped | ramp
        self.cmd: Optional[float] = None
        self.target: Optional[float] = None
        self._t: Optional[float] = None
        self._low_since: Optional[float] = None
        self._ok_since: Optional[float] = None
        self._stop_since: Optional[float] = None
        self._hist: deque = deque()
        self._step_rate: Optional[float] = None

    @property
    def eased(self) -> Optional[str]:
        """Why the command is below the target ("low", "stopped", "ramp", "step"), else None."""
        if self.cmd is None or self.target is None or self.cmd >= self.target - 1:
            return None
        return "step" if self.state == "normal" else self.state

    def _fall_rate(self, now: float, cadence: float) -> float:
        self._hist.append((now, cadence))
        while self._hist and now - self._hist[0][0] > FALL_WINDOW_S:
            self._hist.popleft()
        t0, c0 = self._hist[0]
        return (c0 - cadence) / (now - t0) if now - t0 >= 0.5 else 0.0

    def update(self, target: Optional[float], cadence: float, power: float, now: float,
               settings) -> Optional[float]:
        """The watts to command now for an ERG `target` (None: ERG off)."""
        if target is None:
            self.reset()
            return None
        dt = 0.0 if self._t is None else max(0.0, min(1.0, now - self._t))
        self._t = now
        last_target, self.target = self.target, float(target)
        target = self.target
        ftp = max(1.0, float(settings.ftp_w))
        cadence, power = max(0.0, cadence or 0.0), max(0.0, power or 0.0)
        if cadence >= SEEN_CADENCE_RPM:
            self.seen_cadence = True
        fall = self._fall_rate(now, cadence)
        on = bool(settings.erg_ease)
        cad = self.seen_cadence      # without a cadence only a full stop (no power) counts
        thr = float(settings.erg_low_cadence_rpm)
        floor = min(target, max(FLOOR_MIN_W, FLOOR_FTP * ftp))
        desired = target
        if not on:
            self.state = "normal"
            self._low_since = self._ok_since = self._stop_since = None
        else:
            stop_w = max(STOP_W, 0.3 * target) if cad else STOP_W
            if cadence < STOP_RPM and power < stop_w:
                self._stop_since = self._stop_since if self._stop_since is not None else now
                if now - self._stop_since >= STOP_HOLD_S:
                    self.state = "stopped"
            else:
                self._stop_since = None
            if self.state == "stopped" and cadence >= 2 * STOP_RPM:
                self.state, self._ok_since = "low", None     # turning again: eased by cadence
            elif self.state == "stopped" and not cad and power >= STOP_W:
                self.state = "ramp"                          # no cadence: pedalling = watts again
            if self.state in ("normal", "ramp") and cad:
                hard = target >= MIN_TARGET_FTP * ftp
                low = cadence < thr and hard
                self._low_since = (self._low_since if self._low_since is not None else now) if low else None
                falling = hard and fall >= FALL_RPM_S and power < FALL_POWER_FRAC * target \
                    and cadence < thr + 20
                if (low and now - self._low_since >= LOW_HOLD_S) or falling:
                    self.state, self._ok_since = "low", None
            if self.state == "low":
                if cadence >= thr + RECOVER_MARGIN_RPM:
                    self._ok_since = self._ok_since if self._ok_since is not None else now
                    if now - self._ok_since >= RECOVER_HOLD_S:
                        self.state, self._low_since = "ramp", None
                else:
                    self._ok_since = None
            if self.state == "stopped":
                desired = floor
            elif self.state == "low":
                desired = min(target, max(floor, target * (cadence / EASE_REF_RPM) ** 2))

        prev = self.cmd
        if prev is None or desired <= prev:
            cmd = desired
            self._step_rate = None
        else:
            rate = float("inf")
            if on and self.state != "normal":
                rate = min(MAX_RISE_WPS, target / max(0.5, float(settings.erg_ramp_s)))
            else:
                step_s = float(settings.erg_step_ramp_s)
                if step_s > 0 and last_target is not None and target - last_target >= STEP_W:
                    self._step_rate = (target - prev) / step_s       # a new step: spread it
                if self._step_rate is not None and step_s > 0:
                    rate = self._step_rate
            cmd = min(desired, prev + rate * dt)
            if cmd >= desired:
                self._step_rate = None
        if self.state == "ramp" and cmd >= target - 1:
            self.state = "normal"
        self.cmd = cmd
        return round(cmd)
