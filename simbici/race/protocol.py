"""The race wire format: constants and validators shared by the race server and simbici.

Everything received from the network goes through one of the ``clean_*`` functions here
before it is used, like ``group.clean`` for group rides: the hub cleans what riders send,
the client cleans what the hub sends. They return a new dict holding only known fields,
every number finite and clamped, or None when the message is unusable.
See docs/racing.md for the message flow.
"""
from __future__ import annotations

import math
import re
from typing import Any, Optional

from .profiles import CATEGORY_ID, COLOUR, COUNTRY, PROFILE_ID

PROTO = 1                 # bumped on incompatible changes; sent in hello / welcome
CLIENT = re.compile(r"^[0-9A-Za-z.+_-]{1,32}$")    # a simbici version in the hello
TICK_S = 0.25             # the hub advances the race this often
BROADCAST_S = 0.5         # ... and sends a tick to every subscriber this often
SEND_EVERY = 0.5          # a rider's simbici sends its state this often
STALE_S = 60.0            # a racing rider not heard from for this long is DNF
LATE_JOIN_S = 300.0       # a real rider may still sign up / start this long after their start
WAITING_ROOM_S = 600.0    # the waiting room (field, countdown) opens this long before the gun
LATE_START_S = 300.0      # a hub that was down at the start time and is later than this cancels
MAX_RACE_S = 6 * 3600.0   # a race still running after this is closed (everyone left is DNF)
CLOSE_AFTER_S = 1200.0    # after the first finisher, the race closes this long after ...
MAX_SPEED_KMH = 120.0     # ... and real riders claiming more are clamped
# Header names: the server reads both spellings (names.first); clients send names.wire(...), the
# older spelling, so a server from before the rename still understands them.
ADMIN_HEADER = "X-Simbici-Admin"      # an event's admin token (update / cancel)
ENTRY_HEADER = "X-Simbici-Entry"      # a rider's entry token (withdraw)
CREATE_HEADER = "X-Simbici-Create-Key"   # the server's create key, when it has one
WS_BAD_TOKEN = 4401       # websocket close codes
WS_NO_EVENT = 4404
WS_REPLACED = 4409        # the same rider connected again (from another simbici): this one is closed
CREDENTIAL = re.compile(r"^[A-Za-z0-9_.~+/=-]{16,256}$")   # a rider's sign-up credential
WS_BAD_HELLO = 4400
WS_ROUTE_MISMATCH = 4412  # a rider's route fingerprint is not the event's (or the event's route changed)
ROUTE_HASH = re.compile(r"^sha256:[0-9a-f]{64}$")   # = route.ROUTE_HASH

RIDER_STATES = ("waiting", "racing", "finished", "dnf", "dns")
PHASES = ("waiting", "racing", "finished")
CLIENT_STATES = ("ready", "riding", "paused", "finished")   # a RideSession's states
ROLES = ("rider", "spectator")
EVENT_ID = re.compile(r"^[a-f0-9]{12}$")


def _num(d: dict, k: str, lo: float, hi: float, nd: int = 1, default: float = 0.0) -> float:
    try:
        v = float(d.get(k))
    except (TypeError, ValueError, OverflowError):
        return default
    if not math.isfinite(v):
        return default
    return round(min(hi, max(lo, v)), nd)


def _opt_num(d: dict, k: str, lo: float, hi: float, nd: int = 1) -> Optional[float]:
    if d.get(k) is None:
        return None
    try:
        v = float(d.get(k))
    except (TypeError, ValueError, OverflowError):
        return None
    return round(min(hi, max(lo, v)), nd) if math.isfinite(v) else None


def _id(v: Any) -> Optional[str]:
    v = str(v if v is not None else "")
    return v if PROFILE_ID.match(v) else None


# ------------------------------------------------------------ rider -> hub --
def clean_hello(d: Any) -> Optional[dict]:
    """{"type": "hello", "event_id", "role": "rider"|"spectator", "rider_id", "token", "proto",
    "route_hash", "auth", "client"}. ``route_hash`` (riders): route.route_fingerprint of the
    road they ride, None when missing (older simbicis); a malformed one makes the hello bad.
    ``client``: the simbici version that says hello ("" from simbicis before it was sent),
    for the operator's logs.
    ``auth`` (riders): the credential the rider signs in with (an accounts server checks it
    again on every hello, auth.bearer reads it), "" when missing (older simbicis)."""
    if not isinstance(d, dict) or d.get("type") != "hello":
        return None
    eid, role = str(d.get("event_id") or ""), d.get("role")
    if not EVENT_ID.match(eid) or role not in ROLES:
        return None
    client = d.get("client")
    out = {"event_id": eid, "role": role, "rider_id": None, "token": None,
           "proto": int(_num(d, "proto", 0, 1000, 0, PROTO)),
           "client": client if isinstance(client, str) and CLIENT.match(client) else ""}
    if role == "rider":
        rid, tok = _id(d.get("rider_id")), str(d.get("token") or "")
        if rid is None or not 8 <= len(tok) <= 128:
            return None
        out.update(rider_id=rid, token=tok)
        auth = d.get("auth")
        out["auth"] = auth if isinstance(auth, str) and len(auth) <= 256 else ""
        h = d.get("route_hash")
        if h not in (None, ""):
            if not ROUTE_HASH.match(str(h)):
                return None
            out["route_hash"] = str(h)
    out.setdefault("route_hash", None)
    return out


def clean_rider_state(d: Any) -> Optional[dict]:
    """A real rider's state, as their simbici sends it (the ``rider`` of a "state" message).

    ``distance`` is metres from the rider's own start line along the race (laps included),
    the same number as their RideSession.distance."""
    if not isinstance(d, dict):
        return None
    return {
        "state": d.get("state") if d.get("state") in CLIENT_STATES else "ready",
        "distance": _num(d, "distance", 0, 1e6, 1),
        "speed_kmh": _num(d, "speed_kmh", 0, MAX_SPEED_KMH, 1),
        "power": int(_num(d, "power", 0, 3000, 0)),
        "cadence": int(_num(d, "cadence", 0, 250, 0)),
        "hr": int(_num(d, "hr", 0, 250, 0)),
        "elapsed": _num(d, "elapsed", 0, 1e6, 1),    # the rider's own ride clock
    }


# ------------------------------------------------------------ hub -> rider --
def clean_field_entry(d: Any) -> Optional[dict]:
    """One competitor's fixed details (a "field" message row)."""
    if not isinstance(d, dict):
        return None
    rid, cat = _id(d.get("id")), str(d.get("category") or "")
    if rid is None or not CATEGORY_ID.match(cat):
        return None
    kit = d.get("kit")
    if not (isinstance(kit, list) and len(kit) == 2 and all(isinstance(c, str) and COLOUR.match(c) for c in kit)):
        kit = None
    country = str(d.get("country") or "")
    return {"id": rid, "name": (" ".join(str(d.get("name") or "").split()) or "Rider")[:24],
            "category": cat, "is_bot": bool(d.get("is_bot")),
            "country": country if COUNTRY.match(country) else None, "kit": kit,
            "wkg": _num(d, "wkg", 0, 15, 1),
            "start_offset_s": _num(d, "start_offset_s", 0, MAX_RACE_S, 1)}


def clean_tick_row(d: Any) -> Optional[dict]:
    """One competitor's live numbers (a "tick" message row)."""
    if not isinstance(d, dict):
        return None
    rid = _id(d.get("id"))
    if rid is None:
        return None
    return {"id": rid,
            "state": d.get("state") if d.get("state") in RIDER_STATES else "waiting",
            "distance": _num(d, "distance", 0, 1e6, 1),
            "speed_kmh": _num(d, "speed_kmh", 0, MAX_SPEED_KMH, 1),
            "power": int(_num(d, "power", 0, 3000, 0)),
            "wkg": _num(d, "wkg", 0, 40, 2),
            "lap": int(_num(d, "lap", 1, 1000, 0, 1)),
            "pos": int(_num(d, "pos", 0, 100000, 0)),
            "cat_pos": int(_num(d, "cat_pos", 0, 100000, 0)),
            "time_s": _opt_num(d, "time_s", 0, 1e6, 2),
            "gap_s": _opt_num(d, "gap_s", 0, 1e6, 1),
            "points": int(_num(d, "points", 0, 10000, 0)),
            "kom": int(_num(d, "kom", 0, 10000, 0)),
            "draft": int(_num(d, "draft", 0, 100, 0))}


def clean_tick(d: Any) -> Optional[dict]:
    """{"type": "tick", "phase", "t", "server_now", "riders": [TickRow...]}"""
    if not isinstance(d, dict) or d.get("type") != "tick" or d.get("phase") not in PHASES:
        return None
    rows = d.get("riders") if isinstance(d.get("riders"), list) else []
    return {"type": "tick", "phase": d["phase"], "t": _num(d, "t", -1e7, 1e6, 2),
            "server_now": _num(d, "server_now", 0, 1e11, 3),
            "riders": [r for r in map(clean_tick_row, rows[:1000]) if r]}


def clean_field(d: Any) -> Optional[dict]:
    """{"type": "field", "riders": [FieldEntry...]}"""
    if not isinstance(d, dict) or d.get("type") != "field":
        return None
    rows = d.get("riders") if isinstance(d.get("riders"), list) else []
    return {"type": "field", "riders": [r for r in map(clean_field_entry, rows[:1000]) if r]}
