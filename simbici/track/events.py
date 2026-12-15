"""The track events and their timing.

  f200     flying 200 m: wind-up laps (2.5 by default), timed over the last 200 m, from the
           200 m line to the finish line
  500      500 m time trial: standing start on the finish line, 2 laps
  kilo     1 km time trial: standing start on the finish line, 4 laps
  ip3000   individual pursuit, 3 km: standing start on the home straight's pursuit line, 12 laps
  ip4000   individual pursuit, 4 km: 16 laps
  hour     the hour record (or 10 to 60 minutes): standing start, as far as you can
  derny    derny pacing: no clock, the derny's session (derny.py)
  free     free ride: laps with no clock, for as long as you like (or 30 to 120 minutes),
           optionally with a workout from the library (as on the road, ERG or not)
  scratch, elimination, tempo, points, keirin
           bunch races against computer riders (races.py, bunch.py): a standing start in
           the bunch after the countdown, no clock of their own

Positions are metres along the black line from where the ride starts ("pos"); a standing
start is held for a countdown, and the clock starts at the end of it whether you are moving
or not, as in a start gate. Crossing times are interpolated between ride ticks.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Optional

from ..ghost import Ghost
from .velodrome import Velodrome

COUNTDOWN_S = 5.0
WINDUPS = (1.5, 2.0, 2.5, 3.0, 3.5)
HOUR_MINUTES = (10, 20, 30, 60)
SESSION_MINUTES = (0, 30, 45, 60, 90, 120)     # free rides and derny sessions (0: until you stop)
RACE_IDS = ("scratch", "elimination", "tempo", "points", "keirin")     # races.py
EVENT_IDS = ("f200", "500", "kilo", "ip3000", "ip4000", "hour", "derny", "free") + RACE_IDS
NAMES = {"f200": "Flying 200 m", "500": "500 m", "kilo": "Kilo", "ip3000": "Pursuit 3 km",
         "ip4000": "Pursuit 4 km", "hour": "Hour", "derny": "Derny", "free": "Free ride",
         "scratch": "Scratch race", "elimination": "Elimination", "tempo": "Tempo race",
         "points": "Points race", "keirin": "Keirin"}


@dataclass
class EventSpec:
    id: str
    start_mark: str = "finish"         # where the ride starts (a velodrome mark)
    standing: bool = True              # held for a countdown, clock from the gate
    timed_m: Optional[float] = None    # the timed distance (None: by time, or no clock)
    windup_m: float = 0.0              # flying 200: metres ridden before the timing starts
    duration_s: Optional[float] = None # hour: the clock runs this long
    split_m: float = 250.0             # a split every this many metres of the timed distance
    options: dict = field(default_factory=dict)

    @property
    def key(self) -> str:
        """What personal bests are kept by (the hour per duration)."""
        if self.id == "hour":
            return f"hour-{int(round((self.duration_s or 3600) / 60))}"
        return self.id

    @property
    def race(self) -> bool:
        """A bunch race (races.py)."""
        return self.id in RACE_IDS

    @property
    def timed(self) -> bool:
        return self.timed_m is not None or self.duration_s is not None

    def start_s(self, velo: Velodrome) -> float:
        """Where on the track (s from the finish line) the ride starts."""
        if self.id == "f200":         # wind-up laps before the 200 m line
            return (velo.marks["200m"] - self.windup_m) % velo.length
        if self.race:                 # the race's laps back from the finish (a keirin's 5.5)
            return (velo.marks["finish"] - float(self.options.get("laps", 0)) * velo.length) % velo.length
        return velo.marks[self.start_mark]

    @property
    def total_m(self) -> Optional[float]:
        """Metres from the start to the end of the event (None: by time, or open)."""
        if self.timed_m is None:
            return None
        return self.windup_m + self.timed_m


def make(event_id: str, options: Optional[dict] = None) -> EventSpec:
    """An event from its id and the rider's options (untrusted input: cleaned here)."""
    o = options if isinstance(options, dict) else {}
    if event_id == "f200":
        try:
            w = float(o.get("windup_laps", 2.5))
        except (TypeError, ValueError):
            w = 2.5
        w = min(WINDUPS, key=lambda x: abs(x - w))
        return EventSpec("f200", standing=False, timed_m=200.0, windup_m=w * 250.0, split_m=100.0,
                         options={"windup_laps": w})
    if event_id == "500":
        return EventSpec("500", timed_m=500.0)
    if event_id == "kilo":
        return EventSpec("kilo", timed_m=1000.0)
    if event_id in ("ip3000", "ip4000"):
        return EventSpec(event_id, start_mark="pursuit_home", timed_m=float(event_id[2:]))
    if event_id == "hour":
        try:
            m = int(o.get("minutes", 60))
        except (TypeError, ValueError):
            m = 60
        m = min(HOUR_MINUTES, key=lambda x: abs(x - m))
        return EventSpec("hour", duration_s=m * 60.0, options={"minutes": m})
    if event_id == "derny":
        return EventSpec("derny", start_mark="pursuit_back", standing=False, split_m=250.0)
    if event_id == "free":
        try:
            m = int(o.get("minutes", 0))
        except (TypeError, ValueError):
            m = 0
        m = min(SESSION_MINUTES, key=lambda x: abs(x - m))
        return EventSpec("free", standing=False, split_m=250.0, options={"minutes": m})
    if event_id in RACE_IDS:
        from .races import RaceSpec
        spec = RaceSpec.clean(event_id, o)
        return EventSpec(event_id, standing=True, split_m=250.0, options={**spec.options(), "seed": spec.seed})
    raise ValueError(f"unknown track event {event_id!r}")


def cross_time(t0: float, p0: float, t1: float, p1: float, mark: float) -> float:
    """When the rider passed `mark`, moving from p0 at t0 to p1 at t1 (linear in between)."""
    if p1 <= p0:
        return t1
    return t0 + (t1 - t0) * (mark - p0) / (p1 - p0)


class EventTimer:
    """The clock of one event. Feed it every tick with `update(t0, p0, t1, p1, power)`
    (ride clock and pos before and after the tick); it starts, splits and stops itself."""

    def __init__(self, spec: EventSpec, pb_trace: Optional[list] = None):
        self.spec = spec
        self.go_at = COUNTDOWN_S if spec.standing else None    # ride clock when the gate opens
        self.t_start: Optional[float] = None      # ride clock when timing started
        self.t_end: Optional[float] = None
        self.start_pos = 0.0 if spec.standing else spec.windup_m
        self.splits: list[dict] = []
        self.trace: list[list[float]] = []        # [event time, metres into the effort]
        self.max_power = 0.0
        self.energy = 0.0
        self.final_m: Optional[float] = None
        self.events: list[dict] = []              # cues for the HUD (start, split, finish)
        self.pb = Ghost([(t, d) for t, d in pb_trace]) if pb_trace else None

    # ------------------------------------------------------------ phases ---
    def holding(self, t: float) -> bool:
        """At the start gate: the countdown is still running."""
        return self.go_at is not None and t < self.go_at

    @property
    def running(self) -> bool:
        return self.t_start is not None and self.t_end is None

    @property
    def finished(self) -> bool:
        return self.t_end is not None

    def phase(self, t: float) -> str:
        if self.holding(t):
            return "countdown"
        if not self.spec.timed:
            return "open"
        if self.finished:
            return "done"
        if self.running:
            return "timed"
        return "windup"

    def remaining_m(self, pos: float) -> Optional[float]:
        """Metres to the end of the event (None: it ends by time, or never)."""
        total = self.spec.total_m
        return None if total is None else max(0.0, total - pos)

    # -------------------------------------------------------------- tick ---
    def update(self, t0: float, p0: float, t1: float, p1: float, power: float = 0.0) -> list[dict]:
        out: list[dict] = []
        sp = self.spec
        if not sp.timed or self.finished:
            return out
        if self.t_start is None:
            if sp.standing and t1 >= self.go_at:
                self.t_start = self.go_at
                self.trace.append([0.0, 0.0])
                out.append({"kind": "start"})
            elif not sp.standing and p1 >= self.start_pos > p0 - 1e-9 and p1 > p0:
                self.t_start = cross_time(t0, p0, t1, p1, self.start_pos)
                self.trace.append([0.0, 0.0])
                out.append({"kind": "start"})
            if self.t_start is None:
                return out
        self.max_power = max(self.max_power, power)
        a0, a1 = p0 - self.start_pos, p1 - self.start_pos     # metres into the effort
        # splits, then the finish
        end_m = sp.timed_m
        n = len(self.splits)
        nxt = (n + 1) * sp.split_m
        while nxt <= a1 + 1e-9 and (end_m is None or nxt < end_m - 1e-9):
            ts = cross_time(t0, a0, t1, a1, nxt) - self.t_start
            prev = self.splits[-1]["t"] if self.splits else 0.0
            pb_t = self.pb.time_at(nxt) if self.pb else None
            self.splits.append({"m": nxt, "t": round(ts, 3), "lap_s": round(ts - prev, 3),
                                "vs_pb": None if pb_t is None else round(ts - pb_t, 3)})
            out.append({"kind": "split", **self.splits[-1]})
            nxt += sp.split_m
        tf = None
        if end_m is not None and a1 >= end_m - 1e-9:
            tf, metres = cross_time(t0, a0, t1, a1, end_m), end_m
        elif sp.duration_s is not None and t1 - self.t_start >= sp.duration_s:
            tf = self.t_start + sp.duration_s
            metres = a0 + (a1 - a0) * ((tf - t0) / (t1 - t0) if t1 > t0 else 1.0)
        self.energy += power * max(0.0, (t1 if tf is None else tf) - max(t0, self.t_start))
        if tf is not None:
            self._finish(tf, metres, out)
        else:
            self.trace.append([round(t1 - self.t_start, 2), round(max(0.0, a1), 2)])
        return out

    def _finish(self, tf: float, metres: float, out: list) -> None:
        self.t_end = tf
        self.final_m = metres
        el = tf - self.t_start
        self.trace.append([round(el, 3), round(metres, 2)])
        prev = self.splits[-1] if self.splits else None
        pb_t = self.pb.time_at(metres) if self.pb and self.spec.timed_m else None
        self.splits.append({"m": round(metres, 1), "t": round(el, 3),
                            "lap_s": round(el - (prev["t"] if prev else 0.0), 3),
                            "vs_pb": None if pb_t is None else round(el - pb_t, 3)})
        out.append({"kind": "finish", "t": round(el, 3), "m": round(metres, 1)})

    # ----------------------------------------------------------- reading ---
    def clock(self, t: float) -> Optional[float]:
        """The event clock now (None before the start)."""
        if self.t_start is None:
            return None
        return (self.t_end if self.t_end is not None else t) - self.t_start

    def vs_pb(self, t: float, pos: float) -> Optional[float]:
        """Seconds behind (+) or ahead (-) of your best at this point of the effort."""
        if self.pb is None or not self.running:
            return None
        if self.spec.duration_s is not None:      # the hour: metres ahead of the best instead
            return None
        return self.pb.gap(t - self.t_start, pos - self.start_pos)

    def pb_metres_ahead(self, t: float, pos: float) -> Optional[float]:
        """Metres you are ahead (+) of your best at the same clock (for the hour and the ghost)."""
        if self.pb is None or self.t_start is None:
            return None
        return (pos - self.start_pos) - self.pb.distance_at(t - self.t_start)

    def ghost_pos(self, t: float) -> Optional[float]:
        """Where your best was at this clock, in the ride's frame (pos)."""
        if self.pb is None or self.t_start is None or self.finished:
            return None
        return self.start_pos + self.pb.distance_at(t - self.t_start)

    def result(self) -> Optional[dict]:
        if not self.finished:
            return None
        el = self.t_end - self.t_start
        m = self.final_m or 0.0
        trace = self.trace
        if len(trace) > 1500:                      # keep it small: about 1500 points at most
            k = math.ceil(len(trace) / 1500)
            trace = trace[::k] + ([trace[-1]] if (len(trace) - 1) % k else [])
        return {"time_s": round(el, 3), "distance_m": round(m, 1),
                "avg_kmh": round(m / el * 3.6, 2) if el > 0 else 0.0,
                "avg_power": round(self.energy / el) if el > 0 else 0,
                "max_power": round(self.max_power), "splits": self.splits, "trace": trace}
