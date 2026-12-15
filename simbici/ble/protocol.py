"""Pure byte-level encoders/decoders for the Bluetooth fitness profiles we use.

Kept free of any BLE library so they are easy to unit-test.

* FTMS (Fitness Machine Service 0x1826) - Zwift Hub, Wahoo KICKR, Tacx, Elite...
* HRS  (Heart Rate Service 0x180D)
* CPS  (Cycling Power Service 0x1818) - power meters, and most trainers too
"""
from __future__ import annotations

import struct
import time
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

# Zwift's own service (Zwift Hub / Ride / Play / Click). Newer controller firmware
# exposes the same characteristics under the 16-bit service 0xFC82.
ZWIFT_SERVICE = "00000001-19ca-4651-86e5-fa29dcdd09d1"
ZWIFT_RIDE_SERVICE = uuid16(0xFC82)

DEVICE_INFO_FIRMWARE = uuid16(0x2A26)   # Firmware Revision String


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


# Simulation grades we send: the field reaches +-327 %, but trainers model real roads and
# commonly accept +-40 % at most (the Supported Inclination Range trainers advertise is
# narrower still); past that they reject the command or saturate anyway.
SIM_GRADE_MIN, SIM_GRADE_MAX = -40.0, 40.0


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
    """Derives cadence from cumulative crank revolution / event time pairs.

    Power meters notify at 1-4 Hz whether or not the crank came round, so a notification
    without a new crank event is normal at low cadence (60 rpm at 4 Hz: 3 in 4 of them).
    The cadence only drops to 0 when no crank event has arrived for STALE_S seconds."""

    STALE_S = 2.5     # slower than 24 rpm is stopped

    def __init__(self):
        self.last: Optional[tuple[int, int]] = None
        self.rpm = 0.0
        self._event_at: Optional[float] = None    # monotonic time of the last new crank event

    def update(self, revs: int, t: int, now: Optional[float] = None) -> float:
        now = time.monotonic() if now is None else now
        if self.last is not None:
            dr = (revs - self.last[0]) & 0xFFFF
            dt = (t - self.last[1]) & 0xFFFF
            if dt > 0 and dr > 0:
                self.rpm = dr * 60.0 * 1024.0 / dt
                self._event_at = now
            elif self._event_at is None or now - self._event_at >= self.STALE_S:
                self.rpm = 0.0
        else:
            self._event_at = now
        self.last = (revs, t)
        return self.rpm


# ------------------------------------------------- Zwift controllers -----
#
# Zwift Ride (smart frame hoods), Zwift Play and Zwift Click. Protocol as
# documented by the open-source community (BikeControl, zwiftplay, qdomyos-zwift):
# subscribe to ASYNC (notify) and SYNC_TX (indicate), write "RideOn" to SYNC_RX.
# A bare "RideOn" without a public key makes the controller talk in plaintext.
# Every notification is <type byte><protobuf message>.

ZWIFT_ASYNC = "00000002-19ca-4651-86e5-fa29dcdd09d1"
ZWIFT_SYNC_RX = "00000003-19ca-4651-86e5-fa29dcdd09d1"
ZWIFT_SYNC_TX = "00000004-19ca-4651-86e5-fa29dcdd09d1"
ZWIFT_RIDE_ON = b"RideOn"
ZWIFT_MANUFACTURER_ID = 0x094A

# first byte of Zwift's manufacturer data -> (model, side)
ZWIFT_CONTROLLER_TYPES = {
    0x02: ("play", "right"), 0x03: ("play", "left"), 0x0E: ("play", ""),
    0x07: ("ride", "right"), 0x08: ("ride", "left"),
    0x09: ("click", ""),
    0x0A: ("click_v2", "right"), 0x0B: ("click_v2", "left"),
}
ZWIFT_MODEL_NAMES = {"play": "Zwift Play", "ride": "Zwift Ride", "click": "Zwift Click", "click_v2": "Zwift Click v2"}

MSG_PLAY = 0x07        # Zwift Play (firmware 1)
MSG_EMPTY = 0x15       # idle
MSG_BATTERY = 0x19
MSG_RIDE = 0x23        # Zwift Ride, Click v2, Play firmware 2
MSG_CLICK = 0x37       # Zwift Click (v1)

# Zwift Ride button bitmap. A bit is 0 while the button is held.
RIDE_BUTTON_BITS = {
    0x0001: "left", 0x0002: "up", 0x0004: "right", 0x0008: "down",
    0x0010: "a", 0x0020: "b", 0x0040: "y", 0x0080: "z",
    0x0100: "shift_up_left", 0x0200: "shift_down_left", 0x0400: "powerup_left", 0x0800: "onoff_left",
    0x1000: "shift_up_right", 0x2000: "shift_down_right", 0x4000: "powerup_right", 0x8000: "onoff_right",
}
PADDLE_THRESHOLD = 25          # Ride analog paddles report -100..100
PLAY_PADDLE_THRESHOLD = 90     # Play paddles report +-100 when pulled


def zwift_controller_type(manufacturer_data: dict) -> Optional[tuple[str, str]]:
    """(model, side) from a scan's manufacturer data ({company_id: bytes}), or None."""
    data = (manufacturer_data or {}).get(ZWIFT_MANUFACTURER_ID)
    if not data:
        return None
    return ZWIFT_CONTROLLER_TYPES.get(data[0])


def zwift_controller_name(model: str, side: str = "") -> str:
    name = ZWIFT_MODEL_NAMES.get(model, "Zwift controller")
    return f"{name} ({side})" if side else name


def _varint(data: bytes, o: int) -> tuple[int, int]:
    v = shift = 0
    while True:
        if o >= len(data):
            raise ValueError("truncated varint")
        b = data[o]
        o += 1
        v |= (b & 0x7F) << shift
        if not b & 0x80:
            return v, o
        shift += 7
        if shift > 63:
            raise ValueError("varint too long")


def pb_fields(data: bytes) -> list[tuple[int, int, object]]:
    """Minimal protobuf reader: [(field number, wire type, value)].
    Varints are returned raw (ints), length-delimited fields as bytes."""
    out, o = [], 0
    while o < len(data):
        key, o = _varint(data, o)
        field, wt = key >> 3, key & 7
        if wt == 0:
            v, o = _varint(data, o)
        elif wt == 2:
            n, o = _varint(data, o)
            if o + n > len(data):
                raise ValueError("truncated field")
            v, o = data[o:o + n], o + n
        elif wt == 5:
            v, o = data[o:o + 4], o + 4
        elif wt == 1:
            v, o = data[o:o + 8], o + 8
        else:
            raise ValueError(f"unsupported wire type {wt}")
        out.append((field, wt, v))
    return out


def zigzag(v: int) -> int:
    return (v >> 1) ^ -(v & 1)


@dataclass
class ZwiftMessage:
    kind: str                                   # buttons | battery | idle | other
    buttons: Optional[frozenset] = None         # buttons held right now (for kind == buttons)
    battery: Optional[int] = None


def _ride_buttons(msg: bytes) -> Optional[frozenset]:
    fields = pb_fields(msg)
    bitmap = next((v for f, wt, v in fields if f == 1 and wt == 0), None)
    if bitmap is None:
        return None    # no button state in this message
    held = {name for bit, name in RIDE_BUTTON_BITS.items() if not bitmap & bit}
    for f, wt, v in fields:
        if f == 3 and wt == 2:                  # analog paddle: location (enum), value (sint32)
            sub = {sf: sv for sf, swt, sv in pb_fields(v) if swt == 0}
            loc, value = sub.get(1, 0), zigzag(sub.get(2, 0))
            if abs(value) >= PADDLE_THRESHOLD and loc in (0, 1):
                held.add("paddle_left" if loc == 0 else "paddle_right")
    return frozenset(held)


def _play_buttons(msg: bytes) -> frozenset:
    # Each field is a status enum, ON (pressed) = 0. Encoders omit zero values,
    # so a missing field also means "pressed".
    f = {fn: v for fn, wt, v in pb_fields(msg) if wt == 0}
    pressed = lambda n: f.get(n, 0) == 0  # noqa: E731
    right = pressed(1)
    names = (["y", "z", "a", "b", "onoff_right", "side_right"] if right
             else ["up", "left", "right", "down", "onoff_left", "side_left"])
    held = {name for n, name in zip(range(2, 8), names[:4] + [names[5], names[4]]) if pressed(n)}
    if abs(zigzag(f.get(8, 0))) >= PLAY_PADDLE_THRESHOLD:
        held.add("paddle_right" if right else "paddle_left")
    return frozenset(held)


def _click_buttons(msg: bytes) -> frozenset:
    f = {fn: v for fn, wt, v in pb_fields(msg) if wt == 0}
    return frozenset(name for n, name in ((1, "plus"), (2, "minus")) if f.get(n, 0) == 0)


def parse_zwift_message(data: bytes) -> ZwiftMessage:
    """Decode one notification from a Zwift controller."""
    if not data:
        return ZwiftMessage("other")
    t, msg = data[0], bytes(data[1:])
    try:
        if t == MSG_RIDE:
            held = _ride_buttons(msg)
            return ZwiftMessage("buttons", held) if held is not None else ZwiftMessage("other")
        if t == MSG_PLAY:
            return ZwiftMessage("buttons", _play_buttons(msg))
        if t == MSG_CLICK:
            return ZwiftMessage("buttons", _click_buttons(msg))
        if t == MSG_BATTERY:
            f = {fn: v for fn, wt, v in pb_fields(msg) if wt == 0}
            level = f.get(2, f.get(1))   # Ride: field 2 (percent); Click/Play: field 1
            return ZwiftMessage("battery", battery=level if level is not None and 0 <= level <= 100 else None)
        if t == MSG_EMPTY:
            return ZwiftMessage("idle")
    except (ValueError, IndexError):
        pass
    return ZwiftMessage("other")
