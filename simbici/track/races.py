"""Bunch races on the track: the rules, the scoring and the results (no physics here: the riders
are bunch.py's).

  scratch      N laps, first over the line wins (a rider a lap up beats the bunch)
  elimination  the Devil: every `every` laps the last rider over the line is out, until the
               last two sprint for the win
  tempo        after `neutral` laps, 1 point to the first rider over the line every lap;
               4 points for gaining a lap (4 off for losing one)
  points       a sprint every `sprint_every` laps for 5-3-2-1 points, double in the final sprint;
               +20 for gaining a lap, -20 for losing one
  keirin       a derny leads the field for 3 laps from 30 to 50 km/h and pulls off with 2.5 laps
               (625 m) to go; then it is a sprint. Positions behind the derny are drawn and
               nobody may pass it before it pulls off

Distances are "race positions": metres of the race a rider has ridden, measured at the front
wheel from the start line (the race starts on a line `total` metres before the finish).
A rider who gains a lap is a lap further round physically but rides on with the bunch: their
race position is their position less a lap (``Scoring.laps``), so laps to go, lines and sprints
are the bunch's for everybody.

The tie-breaks are the track's: the points race and the tempo race by points, then the placing
in the final sprint; the scratch race by laps gained, then the order over the line; the
elimination by the final sprint, then the reverse order of elimination; the keirin by the
order over the line, a relegated rider last.
"""
from __future__ import annotations

import math
import random
import time
from dataclasses import dataclass, field
from typing import Optional

from .events import RACE_IDS
from .velodrome import LENGTH

BOT_COUNTS = (2, 20)            # bots in a race (the smallest for trying it out)
STRENGTHS = (50, 150)           # the bots' average FTP, % of yours
POINTS = (5, 3, 2, 1)           # a points race sprint (doubled in the final one)
LAP_POINTS = {"points": 20, "tempo": 4}
KEIRIN_LAPS = 5.5
KEIRIN_PULL_M = 625.0           # the derny pulls off with 2.5 laps to go
KEIRIN_KMH = (30.0, 50.0)       # the derny's speed from the start to the pull-off
DEFAULT_LAPS = {"scratch": 20, "tempo": 20, "points": 40}
LAP_CHOICES = {"scratch": (5, 10, 15, 20, 30, 40, 60), "tempo": (10, 20, 30, 40),
               "points": (20, 30, 40, 60, 80, 100)}
BUNCH_GAP_M = 12.0              # riders closer than this (front to front) ride in one group
CATCH_M = 1.0 + 1.75            # caught: within a metre of the last wheel (a bike length + 1 m)


def _int(v, lo, hi, default) -> int:
    try:
        x = int(round(float(v)))
    except (TypeError, ValueError, OverflowError):
        return default
    return max(lo, min(hi, x))


@dataclass
class RaceSpec:
    kind: str
    bots: int = 10
    strength: int = 95          # %: the bots' average FTP against yours
    laps: float = 20.0
    every: int = 2              # elimination: a rider out every this many laps
    sprint_every: int = 10      # points race: a sprint every this many laps
    neutral: int = 4            # tempo race: laps before the first point
    seed: int = 0

    @classmethod
    def clean(cls, kind: str, d) -> "RaceSpec":
        """A race from the rider's options (untrusted input: cleaned here)."""
        if kind not in RACE_IDS:
            raise ValueError(f"unknown race {kind!r}")
        d = d if isinstance(d, dict) else {}
        r = cls(kind)
        r.bots = _int(d.get("bots", r.bots), *BOT_COUNTS, r.bots)
        r.strength = _int(d.get("strength", r.strength), *STRENGTHS, r.strength)
        r.every = _int(d.get("every", r.every), 1, 5, r.every)
        r.sprint_every = _int(d.get("sprint_every", r.sprint_every), 2, 20, r.sprint_every)
        r.neutral = _int(d.get("neutral", r.neutral), 0, 10, r.neutral)
        seed = d.get("seed")
        r.seed = _int(seed, 0, 2 ** 31 - 1, 0) if seed is not None else int(time.time() * 1000) % 2 ** 31
        if kind == "keirin":
            r.laps = KEIRIN_LAPS
        elif kind == "elimination":
            r.laps = float(r.every * r.bots)          # bots + you: one out per line, then the final
        else:
            r.laps = float(_int(d.get("laps", DEFAULT_LAPS[kind]), 2, 200, DEFAULT_LAPS[kind]))
            if kind == "tempo":
                r.neutral = min(r.neutral, int(r.laps) - 1)
        return r

    @property
    def total_m(self) -> float:
        return self.laps * LENGTH

    def options(self) -> dict:
        """What is kept with the ride (and offered next time)."""
        out = {"bots": self.bots, "strength": self.strength, "laps": self.laps}
        if self.kind == "elimination":
            out["every"] = self.every
        if self.kind == "points":
            out["sprint_every"] = self.sprint_every
        if self.kind == "tempo":
            out["neutral"] = self.neutral
        return out

    # ------------------------------------------------------------- lines ---
    def line_kind(self, j: int, final_j: int) -> Optional[str]:
        """What happens on the finish line at the end of race lap `j`: "finish", "sprint"
        (points / tempo), "elim", or None."""
        if j == final_j:
            return "finish"
        if self.kind == "points" and j % self.sprint_every == 0:
            return "sprint"
        if self.kind == "tempo" and j > self.neutral:
            return "sprint"
        if self.kind == "elimination" and j % self.every == 0:
            return "elim"
        return None

    def sprint_points(self, j: int, final_j: int, place: int) -> int:
        """Points for `place` (1 = first) on line `j`."""
        if self.kind == "tempo":
            return 1 if place == 1 and j > self.neutral else 0
        if self.kind == "points" and (j == final_j or j % self.sprint_every == 0):
            if place > len(POINTS):
                return 0
            return POINTS[place - 1] * (2 if j == final_j else 1)
        return 0

    # ------------------------------------------------------------ keirin ---
    @staticmethod
    def keirin_pull_at() -> float:
        """Race position (the derny's front) where it pulls off."""
        return KEIRIN_LAPS * LENGTH - KEIRIN_PULL_M

    @staticmethod
    def keirin_kmh(race_pos: float) -> float:
        """The derny's schedule: 30 km/h from the line, up to 50 km/h at the pull-off."""
        f = max(0.0, min(1.0, race_pos / RaceSpec.keirin_pull_at()))
        return KEIRIN_KMH[0] + (KEIRIN_KMH[1] - KEIRIN_KMH[0]) * f


@dataclass
class Entry:
    id: str
    name: str
    me: bool = False
    laps: int = 0               # laps gained (+) or lost (-)
    points: int = 0
    lap_points: int = 0         # of `points`, from gaining or losing laps
    out_at: Optional[int] = None      # elimination: the line they went out on
    out_n: int = 0                    # ... and the order (1 = the first out)
    finish: Optional[int] = None      # place over the finish line (1 = first)
    finish_t: Optional[float] = None
    dnf: bool = False
    relegated: bool = False
    sprints: list = field(default_factory=list)   # [(line, place, points)]

    @property
    def active(self) -> bool:
        return self.out_at is None and not self.dnf and self.finish is None


class Scoring:
    """The race's officials: lines crossed, points, laps gained and lost, eliminations and the
    result. Feed it crossings in time order (``cross``) and lap changes (``lap_change``)."""

    def __init__(self, spec: RaceSpec, entries: list[Entry]):
        self.spec = spec
        self.entries = {e.id: e for e in entries}
        self.order: dict[int, list[str]] = {}      # line -> who crossed it, in order
        self.final_j = int(math.ceil(spec.laps - 1e-9))
        self.cues: list[dict] = []                 # for the HUD: points, eliminations, laps
        self.eliminated: list[str] = []            # in order
        self.sprints: list[dict] = []              # [{"line": j, "places": [ids]}]
        self.over = False
        self.elim_done: set[int] = set()           # elimination lines already decided

    # ---------------------------------------------------------- reading ---
    def active(self) -> list[Entry]:
        return [e for e in self.entries.values() if e.active]

    def racing(self) -> list[Entry]:
        """Still in the race: not out, not abandoned (finishers included)."""
        return [e for e in self.entries.values() if e.out_at is None and not e.dnf]

    def race_pos(self, eid: str, pos: float) -> float:
        """A rider's race position from their front wheel's position (laps gained come off)."""
        return pos - self.entries[eid].laps * LENGTH

    def line_index(self, race_pos: float) -> int:
        """How many lines a race position has crossed. The lines sit a lap apart back from the
        finish (a keirin's 5.5 laps: the first one half a lap from the start)."""
        first = self.spec.total_m - (self.final_j - 1) * LENGTH
        if race_pos < first - 1e-9:
            return 0
        return int(math.floor((race_pos - first) / LENGTH + 1e-9)) + 1

    def line_at(self, j: int) -> float:
        """Race position of the line at the end of race lap j."""
        return self.spec.total_m - (self.final_j - j) * LENGTH

    # ------------------------------------------------------------ input ---
    def cross(self, eid: str, j: int, t: float) -> None:
        """`eid` crossed the line at the end of race lap `j` at time `t`."""
        e = self.entries.get(eid)
        if e is None or not e.active or self.over:
            return
        who = self.order.setdefault(j, [])
        if eid in who:                 # a lap gained puts a rider back behind lines they crossed
            return
        who.append(eid)
        kind = self.spec.line_kind(j, self.final_j)
        place = len(who)
        if kind in ("sprint", "finish"):
            pts = self.spec.sprint_points(j, self.final_j, place)
            if pts:
                e.points += pts
                e.sprints.append((j, place, pts))
                self.cues.append({"kind": "points", "id": eid, "me": e.me, "points": pts, "line": j, "place": place})
            if kind == "sprint" and place == 1:
                self.sprints.append({"line": j, "places": who})
        if kind == "finish":
            e.finish, e.finish_t = place, t
            if e.me:
                self.cues.append({"kind": "finished", "id": eid, "me": True, "place": place})
            if not self.active():
                self.over = True
        elif kind == "elim":
            self._check_elim(j)

    def _check_elim(self, j: int) -> None:
        """Line j is an elimination: once every rider still in has crossed it, the last one is out."""
        if self.over or self.spec.line_kind(j, self.final_j) != "elim":
            return
        act = self.active()
        who = [x for x in self.order.get(j, []) if self.entries[x].active]
        if len(act) <= 2 or len(who) < len(act) or j in self.elim_done:
            return
        self.elim_done.add(j)
        self._eliminate(who[-1], j)

    def _eliminate(self, eid: str, j: int) -> None:
        e = self.entries[eid]
        if not e.active:
            return
        e.out_at = j
        self.eliminated.append(eid)
        e.out_n = len(self.eliminated)
        self.cues.append({"kind": "out", "id": eid, "me": e.me, "name": e.name, "line": j})
        left = self.active()
        if len(left) <= 1:            # pulled riders can leave one alone: the winner
            for w in left:
                w.finish, w.finish_t = 1, None
            self.over = True
        elif len(left) == 2:          # the final: a sprint on the next elimination line
            ahead = max([j] + [self.line_index_of(x.id) for x in left])
            nxt = (ahead // self.spec.every + 1) * self.spec.every
            if nxt < self.final_j:
                self.final_j = nxt
                self.spec.laps = float(nxt)
            self.cues.append({"kind": "final", "line": self.final_j})
        # lines further on may already have all their riders (someone pulled out of a lap behind)
        for k in sorted(self.order):
            if k > j:
                self._check_elim(k)

    def lap_change(self, eid: str, delta: int, t: float) -> None:
        """A rider gained (+1) or lost (-1) a lap on the bunch."""
        e = self.entries.get(eid)
        if e is None or not e.active or self.over:
            return
        e.laps += delta
        pts = LAP_POINTS.get(self.spec.kind, 0) * delta
        e.points += pts
        e.lap_points += pts
        self.cues.append({"kind": "lap_gained" if delta > 0 else "lap_lost", "id": eid, "me": e.me,
                          "name": e.name, "points": pts})
        if delta < 0 and self.spec.kind == "elimination":     # lapped: pulled out of the race
            self._eliminate(eid, max([1] + [self.line_index_of(x.id) for x in self.active()]))

    def line_index_of(self, eid: str) -> int:
        n = 0
        for j, who in self.order.items():
            if eid in who:
                n = max(n, j)
        return n

    def abandon(self, eid: str) -> None:
        """The rider stopped (ended the ride): out of the result, and the others race on."""
        e = self.entries.get(eid)
        if e is None or not e.active:
            return
        e.dnf = True
        for j in sorted(self.order):
            self._check_elim(j)
        if not self.active():
            self.over = True

    def relegate(self, eid: str) -> None:
        e = self.entries.get(eid)
        if e is not None and not e.relegated:
            e.relegated = True
            self.cues.append({"kind": "relegated", "id": eid, "me": e.me})

    def take_cues(self) -> list[dict]:
        out, self.cues = self.cues, []
        return out

    # ----------------------------------------------------------- result ---
    def results(self, race_pos: Optional[dict] = None) -> list[dict]:
        """Everyone in order, with their place. `race_pos` (id -> race position) orders the
        riders still racing (the live standings)."""
        rp = race_pos or {}
        k = self.spec.kind

        def fin(e: Entry) -> tuple:
            # finishers by their place; the others by how far round they are
            if e.finish is not None:
                return (0, e.finish)
            return (1, -rp.get(e.id, -1e9))

        def key(e: Entry):
            if e.dnf:
                return (3, 0, 0)
            if k == "elimination":
                if e.out_at is not None:
                    return (1, -e.out_n, 0)
                return (0, *fin(e))
            if k in ("points", "tempo"):
                return (0, -e.points, *fin(e))
            if k == "keirin":
                return (1 if e.relegated else 0, *fin(e))
            return (0, -e.laps, *fin(e))          # scratch

        out = []
        for i, e in enumerate(sorted(self.entries.values(), key=lambda e: (key(e), e.id)), 1):
            status = "dnf" if e.dnf else "out" if e.out_at is not None else "rel" if e.relegated else \
                "fin" if e.finish is not None else "racing"
            out.append({"place": i, "id": e.id, "name": e.name, "me": e.me, "points": e.points,
                        "laps": e.laps, "status": status, "out_at": e.out_at,
                        "finish": e.finish, **({"time_s": round(e.finish_t, 3)} if e.finish_t is not None else {})})
        return out


# ----------------------------------------------------------- the bunch ---
def groups(race_pos: dict) -> list[list[str]]:
    """Riders in groups by race position (front first): a gap over BUNCH_GAP_M starts a new one."""
    order = sorted(race_pos.items(), key=lambda kv: -kv[1])
    out: list[list[str]] = []
    prev = None
    for eid, p in order:
        if prev is None or prev - p > BUNCH_GAP_M:
            out.append([])
        out[-1].append(eid)
        prev = p
    return out


def main_bunch(race_pos: dict) -> Optional[list[str]]:
    """The bunch: the biggest group (the one further on if two are as big), 3 riders at least."""
    gs = groups(race_pos)
    if not gs:
        return None
    best = max(gs, key=len)
    return best if len(best) >= 3 else None


def lap_changes(race_pos: dict, lap: float = LENGTH) -> dict:
    """Who has just gained (+1) or lost (-1) a lap on the bunch.

    Gained: a rider ahead of the bunch has come round and caught its last wheel from behind
    (within CATCH_M of the back of the last rider, a lap up). Lost: the bunch's front has caught
    a rider from behind (a lap down)."""
    bunch = main_bunch(race_pos)
    if not bunch:
        return {}
    back = min(race_pos[x] for x in bunch)
    front = max(race_pos[x] for x in bunch)
    inside = set(bunch)
    out = {}
    for eid, p in race_pos.items():
        if eid in inside:
            continue
        if p - lap >= back - CATCH_M:
            out[eid] = 1
        elif front - lap >= p - CATCH_M:
            out[eid] = -1
    return out


def draw(n: int, seed: int) -> list[int]:
    """A draw for n start positions (keirin: who rides where behind the derny)."""
    order = list(range(n))
    random.Random(f"draw:{n}:{seed}").shuffle(order)
    return order


__all__ = ["RACE_IDS", "RaceSpec", "Entry", "Scoring", "groups", "main_bunch", "lap_changes", "draw",
           "LAP_CHOICES", "DEFAULT_LAPS"]
