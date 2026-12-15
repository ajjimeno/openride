"""The bunch on the track: computer riders who ride a race with you (races.py has the rules).

What comes from the road race (openride/race/bots.py), unchanged:
  * the riders: names, countries and kit colours (generate_bots), their weight;
  * the legs: ``BotBrain`` picks every bot's power each tick from what it sees (a BotContext):
    on a wheel it matches the speed ahead and digs into its anaerobic reserve (W') rather than
    lose it, at the front it pulls for 15-40 s and then swings off, it chases a gap that opens,
    bridges to a group up to 60 m ahead, and sprints for lines (the sprinters) and for the
    finish (everyone with W' left); W' drains above FTP and refills below it;
  * aggression from each bot's rank in the field, and who is a sprinter (the median rule);
  * the physics: BikeModel.step with the air drag less the draft, here a track bike's.
What the track adds (here): the lanes (up the track to pass, down when it is clear, up the
banking to watch on the last lap and swooping down to sprint, holding your line in the last
200 m), drafting by gap *and* lane (draft.py), the attacks to gain a lap and the bunch's answer
(chase or let it go), the elimination's fight not to be last over the line, the keirin's derny,
and riders kept from riding through each other.

Positions are those of field.py: metres along the black line in your ride's frame; a bot's
``pos`` is its front wheel (like the derny's), yours is your bike's middle.
"""
from __future__ import annotations

import math
import random
from dataclasses import replace
from typing import Optional

from ..physics import BikeModel
from ..race.bots import BotBrain, BotContext, generate_bots
from ..race.events import Category
from . import races
from .field import BIKE_M, DERNY_M, Field, Rider, shelter_for
from .races import RaceSpec, Scoring
from .velodrome import LINES, MEASUREMENT, Velodrome

CDA, CRR, BIKE_KG = 0.22, 0.0025, 7.5     # a track bike (session.py DEFAULTS)
SPRINT_LANE = LINES["sprinter"] - MEASUREMENT   # the sprinter's line, 0.65 m above the black line
MAX_LANE = 5.5
LANE_STEP = 0.8            # one rider's width further up the track
LANE_RATE = 0.9            # m/s across the track
SWOOP_RATE = 1.8           # diving down the banking into a sprint
ALONGSIDE_M = 2.4          # front to front: riders this close are beside each other
ROW_M = 2.2                # the start: a row every this many metres
GRID_LANES = (0.0, 0.8, 1.6, 2.4)
KEEP_M = 0.15              # nobody rides into the wheel ahead: at least this gap
OUT_S = 15.0               # an eliminated rider rides up the track and off
ATTACK_RATE = {"points": 1 / 1500, "tempo": 1 / 1800, "scratch": 1 / 3600}   # per bot per second
CHASE_P = {"points": 0.45, "tempo": 0.4, "scratch": 0.6}
BREAK_M = 15.0             # this far clear of the bunch's front: a break...
GIVE_UP_M = 90.0           # a move let go and this far clear: the bunch no longer thinks of chasing it
BUNCH_SHARE = 0.4          # ...of a bunch with at least this share of the riders still in
SIT_UP_S = 8.0             # after an intermediate sprint the sprinters sit up: the bunch regroups
DERNY_UP, DERNY_DOWN = 1.0, 0.6     # m/s^2: the keirin derny
DERNY_OFF_S = 12.0


def wrap(d: float, lap: float) -> float:
    """A distance along the track into [-lap/2, lap/2)."""
    return (d + lap / 2) % lap - lap / 2


def make_profiles(n: int, seed: int, ftp: float, strength: int):
    """n riders (the road race's names, countries and kits) with FTPs spread evenly from 88% to
    112% of `strength` % of your FTP, shuffled."""
    target = max(50.0, ftp * strength / 100.0)
    cat = Category(id="T", name="Track", min_wkg=1.0, max_wkg=6.0)
    profs = generate_bots(cat, n, seed)
    rng = random.Random(f"track-bots:{n}:{seed}")
    f = [0.88 + 0.24 * (i + 0.5) / n for i in range(n)]
    rng.shuffle(f)
    return [replace(p, ftp_w=int(min(1500, max(50, round(target * x)))), bike_weight_kg=BIKE_KG)
            for p, x in zip(profs, f)]


class TrackBot:
    """A computer rider on the track (field.TrackRider). The bunch sets its power, draft and
    lane target every tick; ``tick`` moves it."""

    kind = "rider"
    length = BIKE_M

    def __init__(self, profile, brain: BotBrain, pos: float, lane: float, velo: Velodrome):
        self.id, self.name = profile.id, profile.name
        self.kit = profile.kit or ["#888888", "#222222"]
        self.ftp = brain.ftp
        self.brain = brain
        self.model = BikeModel(mass_kg=profile.weight_kg + BIKE_KG, cda=CDA, crr=CRR)
        self.velo = velo
        self.pos, self.prev = pos, pos
        self.lane = self.lane_target = lane
        self.lane_rate = LANE_RATE
        self.speed = self.power = self.draft = 0.0
        self.held = True
        self.out_t: Optional[float] = None    # eliminated (or finished): riding off since then
        self.gone = False
        self.launch_m = 300.0                 # where it starts its final sprint (set by the bunch)
        self.launched = False
        self.danger_until = 0.0
        self.want_line = -1                   # tempo: the lap whose point it goes for
        self.sit_until = 0.0                  # sitting up after a sprint until then
        self.watch = 1.6                      # how far up the banking it watches from, last lap

    def tick(self, dt: float, me: Rider, elapsed: float) -> None:
        if self.held or dt <= 0 or self.gone:
            return
        self.model.cda = CDA * (1.0 - self.draft)
        v1 = self.model.step(self.speed, self.power, 0.0, dt)
        self.pos += (self.speed + v1) / 2 * dt * self.velo.lane_ratio(self.lane)
        self.speed = v1
        r = self.lane_rate * dt
        self.lane += max(-r, min(r, self.lane_target - self.lane))

    def state(self, me: Rider) -> dict:
        return {"kind": "rider", "id": self.id, "name": self.name, "kit": self.kit, "pos": round(self.pos, 2),
                "lane": round(self.lane, 2), "speed_kmh": round(self.speed * 3.6, 1), "power": round(self.power),
                "mode": self.brain.mode, **({"out": True} if self.out_t is not None else {})}


class KeirinDerny:
    """The keirin's derny: leads the field from the line, 30 km/h rising to 50 km/h, and pulls
    up the track and off with 2.5 laps to go."""

    kind = "derny"
    length = DERNY_M

    def __init__(self, pos: float, velo: Velodrome):
        self.pos, self.velo = pos, velo
        self.speed = 0.0
        self.lane = self.lane_target = 0.0
        self.mode = "lead"           # lead | off
        self.held = True
        self.off_t: Optional[float] = None
        self.gone = False
        self.cues: list[str] = []

    def tick(self, dt: float, me: Rider, elapsed: float) -> None:
        if self.held or dt <= 0 or self.gone:
            return
        if self.mode == "lead":
            want = RaceSpec.keirin_kmh(self.pos) / 3.6
            if self.pos >= RaceSpec.keirin_pull_at():
                self.mode, self.off_t = "off", elapsed
                self.cues.append("derny_off")
        else:
            want = 0.6 * self.speed
            self.lane_target = 4.5
            if elapsed - self.off_t > DERNY_OFF_S:
                self.gone = True
        dv = want - self.speed
        a = DERNY_UP if dv > 0 else DERNY_DOWN
        v1 = max(0.0, self.speed + max(-a * dt, min(a * dt, dv)))
        self.pos += (self.speed + v1) / 2 * dt * self.velo.lane_ratio(self.lane)
        self.speed = v1
        self.lane += max(-0.8 * dt, min(0.8 * dt, self.lane_target - self.lane))

    def state(self, me: Rider) -> dict:
        return {"kind": "derny", "pos": round(self.pos, 2), "lane": round(self.lane, 2),
                "speed_kmh": round(self.speed * 3.6, 1), "mode": self.mode}


class _Me:
    """You, as the bots see you (front wheel position, like theirs)."""
    kind = "rider"
    length = BIKE_M
    id = "me"

    def __init__(self):
        self.pos = self.lane = self.speed = 0.0


class Bunch:
    """A bunch race: the bots, the keirin's derny, the officials (races.Scoring), the tactics.

    ``step(t0, t1, me_front0, me_front1, lane, speed)`` after your own tick moves everyone else
    and scores what happened; ``state()`` is for the HUD and the 3D view."""

    def __init__(self, spec: RaceSpec, velo: Velodrome, ftp: float, go_at: float, me_name: str = "You"):
        self.spec, self.velo, self.L = spec, velo, velo.length
        self.go_at = go_at
        self.rng = random.Random(f"bunch:{spec.seed}")
        n = spec.bots
        profiles = make_profiles(n, spec.seed, ftp, spec.strength)
        # the start: drawn places (keirin: single file behind the derny; else rows of four)
        slots = races.draw(n + 1, spec.seed)
        if spec.kind == "keirin":
            grid = [(-k * ROW_M, 0.0) for k in range(n + 1)]
        else:
            grid = [(-(k // len(GRID_LANES)) * ROW_M, GRID_LANES[k % len(GRID_LANES)]) for k in range(n + 1)]
        self.me_start = grid[slots[0]]           # (front, lane)
        self.me_slot = slots[0] + 1
        self.bots: list[TrackBot] = []
        for i, p in enumerate(profiles):
            brain = BotBrain(p, 1.0, random.Random(spec.seed * 1_000_003 + i))
            brain.model = BikeModel(mass_kg=brain.mass, cda=CDA, crr=CRR)     # its sums: a track bike
            front, lane = grid[slots[i + 1]]
            b = TrackBot(p, brain, front, lane, velo)
            b.launch_m = self.rng.uniform(220.0, 480.0) if self.rng.random() < 0.4 else 300.0
            b.watch = self.rng.uniform(1.4, 2.4)
            self.bots.append(b)
        self._traits()
        self.derny: Optional[KeirinDerny] = None
        others: list = list(self.bots)
        if spec.kind == "keirin":
            self.derny = KeirinDerny(1.0 + DERNY_M, velo)
            others.insert(0, self.derny)
        self.field = Field(others)
        self.me = _Me()
        self.me.pos, self.me.lane = self.me_start
        self.me_in = True                 # you ride with them (False once you are done)
        self.score = Scoring(spec, [races.Entry("me", me_name, me=True)] + [races.Entry(b.id, b.name) for b in self.bots])
        self.by_id = {b.id: b for b in self.bots}
        self.move: Optional[dict] = None     # riders clear of the bunch: {"riders", "t0", "chase", "chasers", "check"}
        self.cues: list[dict] = []
        self.clock = 0.0                  # race clock (s since the gun)
        self.closed = False               # raced out (finish): the result is final

    def _traits(self) -> None:
        """Aggression from each bot's FTP rank, and who sprints for lines (as the road engine)."""
        bots = sorted(self.bots, key=lambda b: (b.ftp, b.id))
        for i, b in enumerate(bots):
            frac = i / (len(bots) - 1) if len(bots) > 1 else 0.5
            b.brain.aggression = 0.5 + 1.5 * frac
        aggs = sorted(b.brain.aggression for b in bots)
        med = aggs[len(aggs) // 2]
        for b in bots:
            b.brain.sprinter = b.brain.aggression > med or len(bots) == 1

    # ------------------------------------------------------------ reading ---
    def riders(self) -> list:
        """Everyone on the boards: you (while racing), the bots still there, the derny."""
        out = [self.me] if self.me_in else []
        out += [b for b in self.bots if not b.gone]
        if self.derny is not None and not self.derny.gone:
            out.append(self.derny)
        return out

    def race_pos(self) -> dict:
        """Race positions of everyone still racing (not out, not finished)."""
        sc = self.score
        out = {}
        if self.me_in and sc.entries["me"].active:
            out["me"] = sc.race_pos("me", self.me.pos)
        for b in self.bots:
            if sc.entries[b.id].active:
                out[b.id] = sc.race_pos(b.id, b.pos)
        return out

    def my_race_pos(self) -> float:
        return self.score.race_pos("me", self.me.pos)

    def finish_front(self) -> float:
        """Where your front wheel crosses the finish (your frame: laps gained count)."""
        sc = self.score
        return sc.line_at(sc.final_j) + sc.entries["me"].laps * self.L

    # --------------------------------------------------------------- tick ---
    def step(self, t0: float, t1: float, f0: float, f1: float, lane: float, speed: float) -> list[dict]:
        """Your front wheel went from f0 to f1 between ride clocks t0 and t1."""
        self.me.pos, self.me.lane, self.me.speed = f1, lane, speed
        if t1 <= self.go_at or self.score.over:
            return self.take_cues()
        start = max(t0, self.go_at)
        h = t1 - start
        self.clock = t1 - self.go_at
        for b in self.bots:
            b.held = False
            b.prev = b.pos
        if self.derny is not None:
            self.derny.held = False
        self._decide(h)
        self.field.tick(h, Rider(f1 - BIKE_M / 2, lane, speed, self.L), self.clock)
        if self.derny is not None:
            for c in self.derny.cues:
                self.cues.append({"kind": c})
            self.derny.cues = []
            if self.derny.gone and self.derny in self.field.others:
                self.field.others.remove(self.derny)
        self._keep_apart()
        self._lines(start, t1, f0, f1)
        self._laps(t1)
        self._breaks()
        self._keirin_rules()
        self._out()
        return self.take_cues()

    def _lines(self, t0: float, t1: float, f0: float, f1: float) -> None:
        sc = self.score
        ev = []
        movers = [("me", f0, f1)] if self.me_in else []
        movers += [(b.id, b.prev, b.pos) for b in self.bots if not b.gone]
        for eid, a, b in movers:
            if not sc.entries[eid].active:
                continue
            r0, r1 = sc.race_pos(eid, a), sc.race_pos(eid, b)
            for j in range(sc.line_index(r0) + 1, sc.line_index(r1) + 1):
                x = sc.line_at(j)
                tc = t1 if r1 <= r0 else t0 + (t1 - t0) * (x - r0) / (r1 - r0)
                ev.append((tc, j, eid))
        for tc, j, eid in sorted(ev):
            sc.cross(eid, j, tc)
            b = self.by_id.get(eid)
            if b is not None and b.brain.mode == "sprint" and self.spec.line_kind(j, sc.final_j) == "sprint":
                b.sit_up = True

    def _laps(self, t: float) -> None:
        if self.spec.kind == "keirin":
            return
        for eid, d in races.lap_changes(self.race_pos(), self.L).items():
            self.score.lap_change(eid, d, t)
            if eid in self.by_id and d > 0:
                self.by_id[eid].brain.ease_off()      # lap gained: back in the bunch
            if self.move is not None and eid in self.move["riders"]:
                self.move["riders"].discard(eid)
                if not self.move["riders"]:
                    self._end_move()

    def _out(self) -> None:
        """Eliminated or finished bots ride up the track and off; gone after OUT_S."""
        for b in self.bots:
            e = self.score.entries[b.id]
            if b.out_t is None and not e.active:
                b.out_t = self.clock
            if b.out_t is not None and not b.gone and self.clock - b.out_t > OUT_S:
                b.gone = True
                if b in self.field.others:
                    self.field.others.remove(b)

    # ----------------------------------------------------------- tactics ---
    def _neighbours(self, me, everyone):
        """For one rider: [(d front to front, other)] of the others within half a lap."""
        L = self.L
        return [(wrap(o.pos - me.pos, L), o) for o in everyone if o is not me]

    def _decide(self, h: float) -> None:
        sc, spec, el = self.score, self.spec, self.clock
        everyone = self.riders()
        rp = self.race_pos()
        bunch = races.main_bunch(rp) or []
        order = sorted(rp, key=lambda x: -rp[x])
        rank = {eid: i for i, eid in enumerate(order)}
        final_line = sc.line_at(sc.final_j)
        derny_leads = self.derny is not None and self.derny.mode == "lead" and not self.derny.gone
        for b in self.bots:
            if b.gone:
                continue
            e = sc.entries[b.id]
            near = self._neighbours(b, everyone)
            # power: the road race's brain
            r = sc.race_pos(b.id, b.pos)
            to_finish = final_line - r
            ahead = [(d - o.length, o) for d, o in near if d > 0.3 and abs(o.lane - b.lane) < 0.6]
            ahead.sort(key=lambda x: x[0])
            behind = [(-d - b.length, o) for d, o in near if d < -0.3 and abs(o.lane - b.lane) < 0.6]
            behind.sort(key=lambda x: x[0])
            ga, oa = ahead[0] if ahead and ahead[0][0] < 200 else (None, None)
            gb = behind[0][0] if behind and behind[0][0] < 200 else None
            group = 1 + sum(1 for d, o in near if abs(d) < 15)
            b.draft = shelter_for(Rider(b.pos - BIKE_M / 2, b.lane, b.speed, self.L),
                                  [o for o in everyone if o is not b])
            if not e.active:              # out, or over the line: soft-pedal off the track
                b.power = 0.4 * b.ftp if self.clock - (b.out_t or self.clock) < OUT_S else 0.0
                b.lane_target, b.lane_rate = MAX_LANE, LANE_RATE
                continue
            to_line, kind = self._line_for(b, r, rank.get(b.id, 99))
            ctx = BotContext(t=el, elapsed=el, distance=max(0.0, r), to_finish_m=to_finish, speed=b.speed,
                             grade=0.0, draft=b.draft, gap_ahead_m=ga, gap_behind_m=gb,
                             speed_ahead=oa.speed if oa is not None else None, group_size=group,
                             climb_left_m=None, to_sprint_m=to_line, sprint_kind=kind, fmt="road", lap_m=self.L)
            self._moves(b, r, to_finish, rp, bunch, derny_leads, h)
            b.power = b.brain.power(ctx, h)
            if derny_leads:
                b.power = self._on_the_wheel(b, ctx, oa, ga)
            if getattr(b, "sit_up", False):          # just sprinted for a line: sit up a moment
                b.sit_up, b.sit_until = False, el + SIT_UP_S
                b.brain.ease_off()
            if el < b.sit_until and b.brain.mode not in ("attack", "sprint"):
                b.power = min(b.power, 0.55 * b.ftp)
            self._lane(b, near, to_finish, derny_leads, oa, ga)

    def _derny_chain(self) -> list:
        """The line still on the derny: from its wheel back, each rider within a few metres of
        the one in front."""
        d = self.derny
        chain, last = [], d
        for o in sorted((x for x in self.riders() if x is not d and x.pos <= d.pos), key=lambda x: -x.pos):
            if last.pos - last.length - o.pos > 6.0:
                break
            chain.append(o)
            last = o
        return chain

    def _on_the_wheel(self, b: TrackBot, ctx: BotContext, wheel, gap) -> float:
        """Behind the keirin's derny: hold the wheel in front, accelerating with it from the start.
        Behind a rider who has lost the line, ride up to the back of the line instead. (The road
        brain paces a race, not a motorbike.)"""
        d = self.derny
        chain = self._derny_chain()
        if b not in chain:
            # off the line: ride up to its back (the derny if nobody's on it), round anyone who
            # lost it, unless still stuck on such a rider's wheel in their lane
            stuck = wheel is not None and gap is not None and gap < 3.0 and abs(wheel.lane - b.lane) < 0.5
            if not stuck:
                wheel = chain[-1] if chain else d
                gap = wheel.pos - wheel.length - b.pos
        if wheel is None or gap is None or gap > 30.0:
            wheel, gap = d, d.pos - d.length - b.pos
        want = max(0.0, min(wheel.speed + 2.5, wheel.speed + 0.6 * (gap - 0.5)))
        p = b.brain.power_for(want, ctx, accel_to=want)
        br = b.brain
        cap = b.ftp if br.w < 0.1 * br.w_max else 1.8 * b.ftp
        return max(0.0, min(cap, p))

    def _line_for(self, b: TrackBot, r: float, rank: int) -> tuple[Optional[float], Optional[str]]:
        """The next line worth sprinting for (points race sprints; a tempo lap's point for the
        bots that go for it this lap), within a kilometre."""
        sc, spec = self.score, self.spec
        j = sc.line_index(r) + 1
        if j >= sc.final_j:
            return None, None
        if spec.kind == "points":
            nxt = (j + spec.sprint_every - 1) // spec.sprint_every * spec.sprint_every
            if nxt < sc.final_j and sc.line_at(nxt) - r < 1000:
                return sc.line_at(nxt) - r, "sprint"
        if spec.kind == "tempo" and j > spec.neutral:
            if b.want_line != j and b.want_line != -j:     # decide once a lap: go for it or not
                go = rank < 6 and self.rng.random() < 0.3 * b.brain.aggression
                b.want_line = j if go else -j
            if b.want_line == j:
                return sc.line_at(j) - r, "sprint"
        return None, None

    def _moves(self, b: TrackBot, r: float, to_finish: float, rp: dict, bunch: list,
               derny_leads: bool, h: float) -> None:
        """Moves the brain doesn't make on its own: attacks to gain a lap, the long sprint, the
        fight not to be last over an elimination line."""
        spec, sc, el, br = self.spec, self.score, self.clock, b.brain
        w = br.w / br.w_max
        if derny_leads:                       # lost the line behind the derny: close the gap
            d = self.derny
            ahead = [o for o in self.riders() if o is not b and b.pos < o.pos <= d.pos]
            if (not ahead or min(o.pos for o in ahead) - b.pos > 8.0) and d.pos - b.pos > 10.0 \
                    and el >= b.danger_until and w > 0.3 and br.mode == "ride":
                br.attack_now(el, 15.0, 1.15)
                b.danger_until = el + 15.0
            return
        # the final sprint: some go long
        if not b.launched and to_finish < b.launch_m and w > 0.3:
            b.launched = True
            if b.launch_m > 300 and br.mode != "sprint":
                br.attack_now(el, 40.0, br.sprint_x * 0.85)
        if spec.kind == "elimination":
            j = sc.line_index(r) + 1
            if sc.spec.line_kind(j, sc.final_j) == "elim" and sc.line_at(j) - r < 220 and el >= b.danger_until:
                act = sorted((x for x in rp), key=lambda x: rp[x])
                if b.id in act[:2] and w > 0.08:      # last or second last: move up
                    br.attack_now(el, 8.0, 1.35)
                    b.danger_until = el + 10.0
            return
        rate = ATTACK_RATE.get(spec.kind)
        if not rate or b.id not in bunch or br.mode != "ride" or w < 0.7 or el < 45:
            return
        if to_finish < 1500 or (self.move is not None and len(self.move["riders"]) >= 3):
            return
        j = sc.line_index(r) + 1
        if spec.kind in ("points", "tempo") and sc.spec.line_kind(j, sc.final_j) == "sprint" and sc.line_at(j) - r < 400:
            return
        front = sorted(bunch, key=lambda x: -rp[x])
        if front.index(b.id) > max(2, len(front) // 3):     # attacks come from the front of the bunch
            return
        if self.rng.random() < rate * br.aggression * h:
            br.attack_now(el, self.rng.uniform(60.0, 150.0), self.rng.uniform(1.12, 1.3))

    def _lane(self, b: TrackBot, near, to_finish: float, derny_leads: bool, wheel, gap) -> None:
        """Where on the track: on the line in a queue, up to pass, back down when it's clear,
        up the banking to watch on the last lap, a swoop into the sprint, and in the last 200 m
        hold your line."""
        mode = b.brain.mode
        b.lane_rate = LANE_RATE
        if derny_leads:                      # the keirin behind the derny: single file...
            d = self.derny
            dropped = (d.pos > 60.0 and wheel is not None and wheel is not d and gap is not None
                       and gap < 6.0 and wheel not in self._derny_chain())    # the wheel ahead lost the line
            if dropped:                      # ...but round a rider who has lost the wheel in front
                b.lane_target = self._pass_lane(b, near)
                b.lane_rate = LANE_RATE
                return
            # back down onto the line once past (nobody below from just behind to a few bikes ahead)
            down = not self._occupied(near, -0.5, b.lane - 0.1, -4.0, 8.0)
            b.lane_target = 0.0 if down else b.lane
            return
        if to_finish < 200:                  # the last 200 m: hold your line (no moving down;
            if b.lane <= SPRINT_LANE + 0.05:     # below the sprinter's line, stay there)
                b.lane_target = b.lane
                return
            want_up = wheel is not None and gap is not None and gap < 2.0 and mode == "sprint"
            b.lane_target = self._pass_lane(b, near) if want_up else b.lane
            return
        faster = mode in ("attack", "sprint", "chase", "bridge", "pull") or (
            wheel is not None and b.speed > wheel.speed + 0.4)
        blocked = wheel is not None and gap is not None and gap < 2.5 and abs(wheel.lane - b.lane) < 0.6
        if mode == "swing":                  # a turn done: up the track, let the line come through
            b.lane_target = min(MAX_LANE, max(b.lane_target, 1.2)) if self._clear_above(b, near, 1.2) else b.lane
            return
        if blocked and faster:
            b.lane_target = self._pass_lane(b, near)
            return
        if b.brain.sprinter and 200 < to_finish < 450 and mode not in ("sprint", "attack"):
            watch = b.watch                                   # up the banking, watching
            if b.lane < watch and self._clear_above(b, near, watch):
                b.lane_target = watch
                return
            if b.lane >= watch - 0.05:
                b.lane_target = b.lane
                return
        if mode in ("sprint", "attack"):
            b.lane_rate = SWOOP_RATE         # dive down the banking into it
        b.lane_target = self._lowest_clear(b, near)

    def _occupied(self, near, lo: float, hi: float, back: float, front: float) -> list:
        return [o for d, o in near if back <= d <= front and lo <= o.lane <= hi]

    def _clear_above(self, b: TrackBot, near, to: float) -> bool:
        return not self._occupied(near, b.lane + 0.1, to + 0.5, -ALONGSIDE_M, ALONGSIDE_M)

    def _clear_below(self, b: TrackBot, near, to: float) -> bool:
        return not self._occupied(near, to - 0.5, b.lane - 0.1, -4.0, ALONGSIDE_M)

    def _lowest_clear(self, b: TrackBot, near) -> float:
        """The lowest lane it can move down to without cutting anyone up: nobody beside it or
        just behind it below (no dangerous moves)."""
        cand = 0.0
        for _ in range(8):
            below = self._occupied(near, cand - 0.5, b.lane - 0.1, -4.0, ALONGSIDE_M)
            if not below:
                return min(b.lane, cand)
            cand = max(o.lane for o in below) + LANE_STEP
            if cand >= b.lane:
                return b.lane
        return b.lane

    def _pass_lane(self, b: TrackBot, near) -> float:
        """A free lane up the track to come past (passing is on the outside)."""
        cand = b.lane + LANE_STEP
        for _ in range(8):
            if not self._occupied(near, cand - 0.5, cand + 0.5, -ALONGSIDE_M, 6.0):
                break
            cand += LANE_STEP
        cand = min(MAX_LANE, cand)
        return cand if self._clear_above(b, near, cand) else b.lane

    def _keep_apart(self) -> None:
        """Nobody rides through the wheel ahead in their line (bots only: you're never moved)."""
        L = self.L
        ev = self.riders()
        bots = sorted((b for b in self.bots if not b.gone), key=lambda b: -(b.pos % L))   # front first
        for _ in range(6):                      # a push can cascade down a line
            moved = False
            for b in bots:
                for o in ev:
                    if o is b or abs(o.lane - b.lane) >= 0.5:
                        continue
                    d = wrap(o.pos - b.pos, L)
                    if 0.0 < d < o.length + KEEP_M - 1e-6:      # (d: the same lap, whoever is laps up)
                        b.pos += d - o.length - KEEP_M
                        b.speed = min(b.speed, o.speed)
                        moved = True
            if not moved:
                break

    def _breaks(self) -> None:
        """Riders clear of the bunch are a move: the bunch chases it (two strong riders at a time
        lead the chase, fresh ones taking over, until it is caught) or lets it go (nobody chases
        or bridges across), and thinks again every minute while the move is within GIVE_UP_M:
        more likely to chase the bigger it is, near the end, and with the points leaders in it.
        Groups dropped behind the bunch chase to get back on."""
        kind = self.spec.kind
        if kind not in CHASE_P:
            return
        rp = self.race_pos()
        bunch = races.main_bunch(rp)
        el, sc = self.clock, self.score
        if not bunch or len(bunch) < BUNCH_SHARE * len(rp):     # strung out: no bunch to break from
            self._end_move()
            return
        front, back = max(rp[x] for x in bunch), min(rp[x] for x in bunch)
        clear = sorted(x for x in rp if x not in bunch and rp[x] > front + BREAK_M)
        mv = self.move
        if mv is not None and not any(rp[x] > front + 5.0 for x in mv["riders"] if x in rp):
            self._end_move()                                    # caught (or gone a lap up)
            mv = None
        if clear:
            if mv is None:
                mv = self.move = {"riders": set(clear), "t0": el, "chase": False, "chasers": [], "check": el}
            mv["riders"] |= set(clear)
            gap = max(rp[x] for x in mv["riders"] if x in rp) - front
            if el >= mv["check"] and not mv["chase"] and (mv["t0"] == el or gap < GIVE_UP_M):
                to_finish = sc.line_at(sc.final_j) - front
                p = CHASE_P[kind] if mv["t0"] == el else CHASE_P[kind] * 0.4 + 0.05 * (el - mv["t0"]) / 60.0
                if len(mv["riders"]) >= 0.25 * len(rp):
                    p += 0.3
                if kind == "points":
                    lead = sorted(sc.entries.values(), key=lambda e: -e.points)[:3]
                    if any(sc.entries[x] in lead and sc.entries[x].points > 0 for x in mv["riders"]):
                        p += 0.35
                if to_finish < 2500:
                    p += 0.3
                mv["chase"] = self.rng.random() < p
                mv["check"] = el + 60.0
                me = "me" in mv["riders"]
                if mv["chase"] or mv["t0"] == el:
                    self.cues.append({"kind": "chase" if mv["chase"] else "let_go", "id": clear[0], "me": me})
            if mv["chase"]:
                mv["chasers"] = [c for c in mv["chasers"] if c in self.by_id and self.by_id[c].brain.mode == "attack"]
                cands = [self.by_id[y] for y in sorted(bunch, key=lambda y: -rp[y])[:6]
                         if y in self.by_id and y not in mv["chasers"]]
                cands.sort(key=lambda c: -(c.ftp * c.brain.w / c.brain.w_max))
                for c in cands[:max(0, 2 - len(mv["chasers"]))]:
                    if c.brain.w / c.brain.w_max > 0.35:
                        c.brain.attack_now(el, 40.0, 1.12)
                        mv["chasers"].append(c.id)
            else:
                for y in bunch:
                    if y in self.by_id:
                        self.by_id[y].brain.suppress(el + 5.0)
        # dropped groups chase back on (within half a lap: further back they are being lapped)
        for g in races.groups(rp):
            lead = g[0]
            if set(g) & set(bunch) or not (back - 125.0 < rp[lead] < back - BREAK_M) or lead not in self.by_id:
                continue
            b = self.by_id[lead]
            if b.brain.mode == "ride" and b.brain.w / b.brain.w_max > 0.5 and el >= b.danger_until:
                b.brain.attack_now(el, 25.0, 1.1)
                b.danger_until = el + 45.0

    def _end_move(self) -> None:
        mv, self.move = self.move, None
        if mv is None:
            return
        for c in mv["chasers"] + sorted(mv["riders"]):
            if c in self.by_id:
                self.by_id[c].brain.ease_off()

    def _keirin_rules(self) -> None:
        """Nobody passes the derny before it pulls off: you are relegated if you do."""
        d = self.derny
        if d is None or d.mode != "lead":
            return
        for b in self.bots:                  # (the bots know the rule)
            if not b.gone and b.pos > d.pos - d.length - KEEP_M:
                b.pos, b.speed = d.pos - d.length - KEEP_M, min(b.speed, d.speed)
        if self.me_in and self.me.pos > d.pos - d.length + 0.3:
            self.score.relegate("me")

    def take_cues(self) -> list[dict]:
        out = self.cues + self.score.take_cues()
        self.cues = []
        return out

    # ---------------------------------------------------------- the end ---
    def leave(self, abandon: bool) -> None:
        """You are done (over the line, out, or you stopped): the bots race on without you."""
        if abandon:
            self.score.abandon("me")
        self.me_in = False

    def finish(self, max_s: float = 1800.0, dt: float = 0.5) -> None:
        """Race the rest out without you (the result needs everyone's place)."""
        self.closed = True
        self.leave(abandon=self.score.entries["me"].active)
        t = self.go_at + self.clock
        end = t + max_s
        while not self.score.over and t < end:
            self.step(t, t + dt, self.me.pos, self.me.pos, self.me.lane, 0.0)
            t += dt
        self.take_cues()

    # ------------------------------------------------------------ report ---
    def standings(self) -> list[dict]:
        return self.score.results(self.race_pos())

    def state(self) -> dict:
        sc, spec = self.score, self.spec
        me = sc.entries["me"]
        r = self.my_race_pos()
        j = sc.line_index(r)
        to_go = max(0, sc.final_j - j)
        out = {
            "kind": spec.kind, "laps": sc.final_j, "lap": min(sc.final_j, j + 1), "laps_to_go": to_go,
            "bell": to_go == 1 and me.active, "clock": round(self.clock, 1), "over": sc.over,
            "riders": [b.state(None) for b in self.bots if not b.gone],
            "standings": [{k: v for k, v in x.items() if k in ("place", "id", "name", "me", "points", "laps", "status")}
                          for x in self.standings()],
            "eliminated": [sc.entries[x].name for x in sc.eliminated],
            "me": {"points": me.points, "laps": me.laps, "out": me.out_at is not None, "relegated": me.relegated,
                   "finish": me.finish, "slot": self.me_slot},
            "to_line_m": round(sc.line_at(j + 1) - r, 1) if to_go else 0.0,
        }
        nk = spec.line_kind(j + 1, sc.final_j) if to_go else None
        out["next_line"] = nk
        if spec.kind == "points" and to_go:
            nxt = min(sc.final_j, (j // spec.sprint_every + 1) * spec.sprint_every)
            out["sprint_in"] = nxt - j
            out["final_sprint"] = nxt == sc.final_j
        if self.derny is not None and not self.derny.gone:
            out["derny"] = self.derny.state(None)
            out["derny"]["pull_in_m"] = round(max(0.0, RaceSpec.keirin_pull_at() - self.derny.pos), 1)
        # in a break: how far round on the bunch you are (the gain-a-lap drill, for real)
        rp = self.race_pos()
        bunch = races.main_bunch(rp)
        if bunch and "me" in rp and "me" not in bunch:
            back, front = min(rp[x] for x in bunch), max(rp[x] for x in bunch)
            if rp["me"] > front:
                out["on_bunch"] = {"gained_m": round(rp["me"] - front, 1), "to_catch_m": round(back - (rp["me"] - self.L), 1)}
        out["last_sprint"] = [{"line": s["line"], "names": [sc.entries[x].name for x in s["places"][:4]]}
                              for s in sc.sprints[-1:]]
        return out

    def result(self) -> dict:
        sc = self.score
        res = self.score.results()
        mine = next(x for x in res if x["me"])
        return {"kind": self.spec.kind, "place": mine["place"], "of": len(res), "status": mine["status"],
                "points": mine["points"], "laps": mine["laps"], "results": res,
                "eliminated": [sc.entries[x].name for x in sc.eliminated],
                "sprints": [{"line": s["line"], "names": [sc.entries[x].name for x in s["places"][:4]]} for s in sc.sprints],
                "laps_total": sc.final_j, "seed": self.spec.seed}


__all__ = ["Bunch", "TrackBot", "KeirinDerny", "make_profiles", "SPRINT_LANE"]
