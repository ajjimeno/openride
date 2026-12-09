"""Pure byte-level encoders/decoders for the Bluetooth fitness profiles we use.

Kept free of any BLE library so they are easy to unit-test.

* FTMS (Fitness Machine Service 0x1826) - Zwift Hub, Wahoo KICKR, Tacx, Elite...
* HRS  (Heart Rate Service 0x180D)
* CPS  (Cycling Power Service 0x1818) - power meters, and most trainers too
"""
from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import Optional


def uuid16(short: int) -> str:
    return f"0000{short:04x}-0000-1000-8000-00805f9b34fb"


FTMS_SERVICE = uuid16(0x1826)
FTMS_FEATURE = uuid16(0x2ACC)
FTMS_INDOOR_BIKE_DATA = uuid16(0x2AD2)
FTMS_SUPPORTED_POWER = uuid16(0x2AD8)
FTMS_CONTROL_POINT = uuid16(0x2AD9)
FTMS_STATUS = uuid16(0x2ADA)

HR_SERVICE = uuid16(0x180D)
HR_MEASUREMENT = uuid16(0x2A37)

CP_SERVICE = uuid16(0x1818)
CP_MEASUREMENT = uuid16(0x2A63)

# Zwift's own service (Zwift Hub / Ride / Click); used only to recognise devices.
ZWIFT_SERVICE = "00000001-19ca-4651-86e5-fa29dcdd09d1"


# ---------------------------------------------------------------- FTMS -----

@dataclass
class BikeData:
    speed_kmh: Optional[float] = None
    cadence_rpm: Optional[float] = None
    distance_m: Optional[int] = None
    resistance: Optional[int] = None
    power_w: Optional[int] = None
    heart_rate: Optional[int] = None


def parse_indoor_bike_data(data: bytes) -> BikeData:
    """FTMS Indoor Bike Data (0x2AD2)."""
    out = BikeData()
    if len(data) < 2:
        return out
    flags = struct.unpack_from("<H", data, 0)[0]
    o = 2

    def take(fmt: str):
        nonlocal o
        size = struct.calcsize(fmt)
        if o + size > len(data):
            raise IndexError
        v = struct.unpack_from(fmt, data, o)[0]
        o += size
        return v

    try:
        if not flags & 0x0001:           # bit0 "More Data" == 0 -> instantaneous speed present
            out.speed_kmh = take("<H") / 100.0
        if flags & 0x0002:               # average speed
            take("<H")
        if flags & 0x0004:               # instantaneous cadence (0.5 rpm)
            out.cadence_rpm = take("<H") / 2.0
        if flags & 0x0008:               # average cadence
            take("<H")
        if flags & 0x0010:               # total distance (uint24)
            if o + 3 > len(data):
                raise IndexError
            out.distance_m = data[o] | data[o + 1] << 8 | data[o + 2] << 16
            o += 3
        if flags & 0x0020:               # resistance level
            out.resistance = take("<h")
        if flags & 0x0040:               # instantaneous power
            out.power_w = take("<h")
        if flags & 0x0080:               # average power
            take("<h")
        if flags & 0x0100:               # expended energy: total, per hour, per minute
            take("<H"); take("<H"); take("<B")
        if flags & 0x0200:               # heart rate
            out.heart_rate = take("<B")
    except IndexError:
        pass  # truncated packet: keep what we have
    return out


# Control point op codes
OP_REQUEST_CONTROL = 0x00
OP_RESET = 0x01
OP_SET_TARGET_POWER = 0x05
OP_START = 0x07
OP_STOP = 0x08
OP_SET_SIM_PARAMS = 0x11
OP_RESPONSE = 0x80

RESULTS = {1: "success", 2: "op code not supported", 3: "invalid parameter",
           4: "operation failed", 5: "control not permitted"}


def cp_request_control() -> bytes:
    return bytes([OP_REQUEST_CONTROL])


def cp_start() -> bytes:
    return bytes([OP_START])


def cp_reset() -> bytes:
    return bytes([OP_RESET])


def cp_target_power(watts: float) -> bytes:
    return struct.pack("<Bh", OP_SET_TARGET_POWER, int(max(0, min(2000, round(watts)))))


def cp_simulation(grade_pct: float, wind_mps: float = 0.0, crr: float = 0.004, cw: float = 0.51) -> bytes:
    """Set Indoor Bike Simulation Parameters.

    wind: 0.001 m/s, grade: 0.01 %, crr: 0.0001, cw (wind resistance coeff.): 0.01 kg/m."""
    return struct.pack(
        "<BhhBB", OP_SET_SIM_PARAMS,
        int(max(-32768, min(32767, round(wind_mps * 1000)))),
        int(max(-32768, min(32767, round(grade_pct * 100)))),
        int(max(0, min(255, round(crr * 10000)))),
        int(max(0, min(255, round(cw * 100)))),
    )


def parse_cp_response(data: bytes) -> Optional[tuple[int, int]]:
    """Returns (request op code, result code) for a control point indication."""
    if len(data) >= 3 and data[0] == OP_RESPONSE:
        return data[1], data[2]
    return None


# ----------------------------------------------------------------- HRS -----

def parse_heart_rate(data: bytes) -> Optional[int]:
    if len(data) < 2:
        return None
    if data[0] & 0x01:
        if len(data) < 3:
            return None
        return struct.unpack_from("<H", data, 1)[0]
    return data[1]


# ----------------------------------------------------------------- CPS -----

@dataclass
class PowerData:
    power_w: int
    crank_revs: Optional[int] = None
    crank_time: Optional[int] = None   # 1/1024 s


def parse_cycling_power(data: bytes) -> Optional[PowerData]:
    if len(data) < 4:
        return None
    flags, power = struct.unpack_from("<Hh", data, 0)
    o = 4
    out = PowerData(power)
    try:
        if flags & 0x0001:
            o += 1                  # pedal power balance
        if flags & 0x0004:
            o += 2                  # accumulated torque
        if flags & 0x0010:
            o += 6                  # wheel revolution data
        if flags & 0x0020:
            out.crank_revs, out.crank_time = struct.unpack_from("<HH", data, o)
    except struct.error:
        pass
    return out


class CrankCadence:
    """Derives cadence from cumulative crank revolution / event time pairs."""

    def __init__(self):
        self.last: Optional[tuple[int, int]] = None
        self.rpm = 0.0
        self.stale = 0

    def update(self, revs: int, t: int) -> float:
        if self.last is not None:
            dr = (revs - self.last[0]) & 0xFFFF
            dt = (t - self.last[1]) & 0xFFFF
            if dt > 0 and dr > 0:
                self.rpm = dr * 60.0 * 1024.0 / dt
                self.stale = 0
            else:
                self.stale += 1
                if self.stale >= 3:   # no new crank events for ~3 s
                    self.rpm = 0.0
        self.last = (revs, t)
        return self.rpm
