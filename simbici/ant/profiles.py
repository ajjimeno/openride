"""Pure byte-level ANT+ page encoders / decoders (no radio, no USB: easy to unit-test).

Every ANT+ message carries an 8-byte payload; byte 0 is the data page number (except the
combined speed & cadence sensor, which has no pages). Layouts follow the ANT+ device
profiles:

* FE-C (Fitness Equipment Control, device type 17): pages 16, 25 (trainer data), 48-51
  (resistance / target power / wind / track), 54 (capabilities), 55 (user configuration)
* Bicycle Power (device type 11): pages 16 (power only), 17 (wheel torque), 18 (crank torque)
* Heart Rate (device type 120): every page ends in the computed heart rate
* Bike Speed & Cadence (121), Cadence (122), Speed (123)
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional

# device types and channel periods (1/32768 s) of the profiles we use; RF channel 57 (2457 MHz)
ANT_FREQ = 57
PROFILES = {
    # short name: (device type, channel period, label, the openride roles it can fill)
    "fec": (17, 8192, "ANT+ trainer (FE-C)", ("trainer",)),
    "pwr": (11, 8182, "ANT+ power meter", ("power", "trainer")),
    "hr": (120, 8070, "ANT+ heart rate", ("hr",)),
    "spdcad": (121, 8086, "ANT+ speed & cadence", ("cadence",)),
    "cad": (122, 8102, "ANT+ cadence", ("cadence",)),
    "spd": (123, 8118, "ANT+ speed", ("cadence",)),
}
BY_TYPE = {v[0]: k for k, v in PROFILES.items()}


def address(profile: str, device_number: int) -> str:
    """How an ANT+ device is remembered: ant:<profile>:<device number>."""
    return f"ant:{profile}:{int(device_number)}"


def parse_address(addr: str) -> Optional[tuple[str, int]]:
    """'ant:fec:12345' -> ('fec', 12345); None if it isn't an ANT+ address."""
    parts = addr.split(":")
    if len(parts) != 3 or parts[0] != "ant" or parts[1] not in PROFILES:
        return None
    try:
        n = int(parts[2])
    except ValueError:
        return None
    return (parts[1], n) if 0 <= n <= 0xFFFF else None


def _u16(p: bytes, o: int) -> int:
    return p[o] | (p[o + 1] << 8)


# ------------------------------------------------------------------ FE-C --

FE_TRAINER = 25            # equipment type "trainer / stationary bike" in page 16
FE_STATES = {1: "asleep", 2: "ready", 3: "in use", 4: "finished"}


@dataclass
class FecGeneral:          # page 16
    equipment_type: int
    speed_kmh: Optional[float]
    hr: Optional[int]
    fe_state: int


@dataclass
class FecTrainer:          # page 25
    event_count: int
    cadence_rpm: Optional[int]
    accumulated_power: int
    power_w: Optional[int]
    calibration_needed: bool     # power or resistance calibration required
    user_config_needed: bool
    target_status: int           # 0 at target / none, 1 speed too low, 2 too high, 3 undetermined
    fe_state: int


def decode_fec_general(p: bytes) -> FecGeneral:
    speed = _u16(p, 4)
    return FecGeneral(equipment_type=p[1] & 0x1F,
                      speed_kmh=None if speed == 0xFFFF else speed * 0.001 * 3.6,
                      hr=None if p[6] in (0, 0xFF) else p[6],
                      fe_state=(p[7] >> 4) & 0x07)


def decode_fec_trainer(p: bytes) -> FecTrainer:
    power = p[5] | ((p[6] & 0x0F) << 8)
    status = p[6] >> 4
    return FecTrainer(event_count=p[1], cadence_rpm=None if p[2] == 0xFF else p[2],
                      accumulated_power=_u16(p, 3), power_w=None if power == 0xFFF else power,
                      calibration_needed=bool(status & 0x03), user_config_needed=bool(status & 0x04),
                      target_status=p[7] & 0x03, fe_state=(p[7] >> 4) & 0x07)


def _clamp(v: float, lo: int, hi: int) -> int:
    return int(max(lo, min(hi, round(v))))


def fec_basic_resistance(percent: float) -> bytes:
    """Page 48: total resistance, 0.5 % steps."""
    return bytes([0x30, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, _clamp(percent / 0.5, 0, 200)])


def fec_target_power(watts: float) -> bytes:
    """Page 49: ERG target, 0.25 W steps (0 - 4000 W)."""
    raw = _clamp(watts * 4, 0, 16000)
    return bytes([0x31, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, raw & 0xFF, raw >> 8])


def fec_wind_resistance(wrc: float = 0.51, wind_kmh: float = 0.0, drafting: float = 1.0) -> bytes:
    """Page 50: wind resistance coefficient (kg/m, 0.01; = CdA x air density), wind speed
    (km/h, offset -127; + = headwind), drafting factor (0.01, 1 = no draft)."""
    return bytes([0x32, 0xFF, 0xFF, 0xFF, 0xFF, _clamp(wrc * 100, 0, 186),
                  _clamp(wind_kmh + 127, 0, 254), _clamp(drafting * 100, 0, 100)])


def fec_track_resistance(grade_pct: float, crr: float = 0.004) -> bytes:
    """Page 51: grade (0.01 %, offset -200 %) and rolling resistance (5e-5)."""
    raw = _clamp((grade_pct + 200.0) * 100, 0, 40000)
    return bytes([0x33, 0xFF, 0xFF, 0xFF, 0xFF, raw & 0xFF, raw >> 8, _clamp(crr / 5e-5, 0, 254)])


def fec_user_config(user_kg: float, bike_kg: float, wheel_diameter_m: float = 0.668) -> bytes:
    """Page 55: user weight (0.01 kg), bike weight (0.05 kg, 12 bits), wheel diameter
    (0.01 m plus a 0-9 mm offset); gear ratio left invalid (0)."""
    w = _clamp(user_kg * 100, 0, 65534)
    b = _clamp(bike_kg / 0.05, 0, 1000)
    mm = _clamp(wheel_diameter_m * 1000, 0, 2549)
    return bytes([0x37, w & 0xFF, w >> 8, 0xFF, (mm % 10) | ((b & 0x0F) << 4), b >> 4, mm // 10, 0x00])


def fec_request_page(page: int) -> bytes:
    """Common page 70: ask the trainer to broadcast `page` (e.g. 54 capabilities) once."""
    return bytes([0x46, 0xFF, 0xFF, 0xFF, 0xFF, 0x01, page & 0xFF, 0x01])


def decode_fec_control(p: bytes) -> dict:
    """Decode a control page (48-51, 55): what a trainer echoes back for page 70, and what
    tests check the encoders against."""
    page = p[0]
    if page == 0x30:
        return {"page": 48, "resistance_pct": p[7] * 0.5}
    if page == 0x31:
        return {"page": 49, "watts": _u16(p, 6) * 0.25}
    if page == 0x32:
        return {"page": 50, "wrc": p[5] * 0.01, "wind_kmh": p[6] - 127, "drafting": p[7] * 0.01}
    if page == 0x33:
        return {"page": 51, "grade_pct": _u16(p, 5) * 0.01 - 200.0, "crr": p[7] * 5e-5}
    if page == 0x37:
        b = (p[4] >> 4) | (p[5] << 4)
        return {"page": 55, "user_kg": _u16(p, 1) * 0.01, "bike_kg": b * 0.05,
                "wheel_diameter_m": p[6] * 0.01 + (p[4] & 0x0F) * 0.001}
    raise ValueError(f"not a control page: {page}")


@dataclass
class FecCapabilities:     # page 54
    max_resistance_n: Optional[int]
    basic: bool
    target_power: bool
    simulation: bool


def decode_fec_capabilities(p: bytes) -> FecCapabilities:
    mr = _u16(p, 5)
    return FecCapabilities(None if mr == 0xFFFF else mr, bool(p[7] & 1), bool(p[7] & 2), bool(p[7] & 4))


# --------------------------------------------------------- bicycle power --

class PowerTracker:
    """Power and cadence from a power meter's pages 16 / 17 / 18.

    Page 16 (power only): average power = d(accumulated power) / d(event count), the
    profile's recommended way (instantaneous power on the first message). Pages 17 and 18
    (torque): power = 128 pi d(torque) / d(period); crank torque also gives cadence = 60 x
    2048 x d(events) / d(period). With no new event for STALE messages (about 3 s at 4 Hz)
    the rider stopped: 0 W, 0 rpm."""

    STALE = 12

    def __init__(self):
        self.power: Optional[float] = None
        self.cadence: Optional[float] = None
        self._last: dict[int, tuple] = {}
        self._same: dict[int, int] = {}

    def update(self, p: bytes) -> None:
        page = p[0]
        if page == 0x10:
            evt, acc, inst = p[1], _u16(p, 4), _u16(p, 6)
            if p[3] != 0xFF:
                self.cadence = float(p[3])
            prev = self._last.get(page)
            self._last[page] = (evt, acc)
            if prev is None:
                self.power = float(inst)
                return
            de = (evt - prev[0]) & 0xFF
            if de:
                self._same[page] = 0
                self.power = ((acc - prev[1]) & 0xFFFF) / de
            elif self._stale(page):
                self.power = 0.0
        elif page in (0x11, 0x12):
            evt, period, torque = p[1], _u16(p, 4), _u16(p, 6)
            if page == 0x11 and p[3] != 0xFF and self.cadence is None:
                self.cadence = float(p[3])
            prev = self._last.get(page)
            self._last[page] = (evt, period, torque)
            if prev is None:
                return
            de = (evt - prev[0]) & 0xFF
            dp = (period - prev[1]) & 0xFFFF
            if de == 0 or dp == 0:
                if self._stale(page):
                    if 0x10 not in self._last:
                        self.power = 0.0
                    if page == 0x12:
                        self.cadence = 0.0
                return
            self._same[page] = 0
            dt = (torque - prev[2]) & 0xFFFF
            if 0x10 not in self._last:            # page 16 power, when sent, is the one to use
                self.power = 128.0 * math.pi * dt / dp
            if page == 0x12:
                self.cadence = 60.0 * 2048.0 * de / dp

    def _stale(self, page: int) -> bool:
        self._same[page] = self._same.get(page, 0) + 1
        return self._same[page] >= self.STALE


# ------------------------------------------------------------ heart rate --

def decode_heart_rate(p: bytes) -> Optional[int]:
    """Byte 7 of every HR page is the computed heart rate (0 = invalid)."""
    return p[7] or None


# ------------------------------------------------- speed & cadence sensors --

class RevCounter:
    """Revolutions per second from a cumulative 16-bit count and event time (1/1024 s);
    0 after STALE messages without a new revolution (about 3 s at 4 Hz)."""

    STALE = 12

    def __init__(self):
        self.last: Optional[tuple[int, int]] = None
        self.rps = 0.0
        self._same = 0

    def update(self, t: int, revs: int) -> float:
        if self.last is not None:
            dr = (revs - self.last[1]) & 0xFFFF
            dt = (t - self.last[0]) & 0xFFFF
            if dr and dt:
                self.rps = dr * 1024.0 / dt
                self._same = 0
            else:
                self._same += 1
                if self._same >= self.STALE:
                    self.rps = 0.0
        self.last = (t, revs)
        return self.rps


class SpeedCadence:
    """Speed (km/h) and cadence (rpm) from the speed & cadence (121), cadence (122) or
    speed (123) sensor profiles."""

    def __init__(self, profile: str, wheel_m: float = 2.1):
        self.profile = profile
        self.wheel_m = wheel_m
        self._cad = RevCounter()
        self._spd = RevCounter()
        self.cadence: Optional[float] = None
        self.speed_kmh: Optional[float] = None

    def update(self, p: bytes) -> None:
        if self.profile == "spdcad":
            self.cadence = self._cad.update(_u16(p, 0), _u16(p, 2)) * 60.0
            self.speed_kmh = self._spd.update(_u16(p, 4), _u16(p, 6)) * self.wheel_m * 3.6
        elif self.profile == "cad":
            self.cadence = self._cad.update(_u16(p, 4), _u16(p, 6)) * 60.0
        elif self.profile == "spd":
            self.speed_kmh = self._spd.update(_u16(p, 4), _u16(p, 6)) * self.wheel_m * 3.6
