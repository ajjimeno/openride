"""Bunch races on the track (openride/track/races.py, bunch.py): drafting in the bunch, laps
gained and lost, eliminations, tempo and points scoring, the keirin's derny, the results and
their tie-breaks, and whole races against seeded bots."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from openride.config import Settings
from openride.track import api as track_api
from openride.track import draft
from openride.track import events as E
from openride.track import races as R
from openride.track import records
from openride.track.bunch import Bunch, SPRINT_LANE, TrackBot
from openride.track.field import BIKE_M, Rider, shelter_for
from openride.track.gearing import Gear
from openride.track.session import TrackSession
from openride.track.velodrome import standard

DT = 0.25
L = 250.0


class Devices:
    trainer = None

    def __init__(self, power=250.0):
        self.power = power
        self.cadence = 0.0

    def readings(self):
        return {"power": self.power, "cadence": self.cadence, "hr": 0, "speed": 0}


def race(kind: str, tmp_path: Path, power=250.0, max_s=4000.0, each=None, ftp=250, **opts):
    st = Settings()
    st.ftp_w = ftp
    dev = Devices(power if not callable(power) else 0.0)
    s = TrackSession(st, dev, tmp_path, E.make(kind, {"seed": 7, **opts}), Gear(54, 14))
    s.state = "riding"
    s.started_at = 1_765_000_000.0
    while s.state == "riding" and s.elapsed < max_s:
        if callable(power):
            dev.power = power(s)
        s.tick(DT)
        dev.cadence = s.fixed_gear.cadence(s.speed)
        if each:
            each(s)
    return s


def entries(n: int) -> list:
    return [R.Entry("me", "You", me=True)] + [R.Entry(f"b{i}", f"Bot {i}") for i in range(1, n)]


# ------------------------------------------------------------- drafting --
class Wheel:
    kind, length = "rider", BIKE_M

    def __init__(self, pos, lane=0.0):
        self.pos, self.lane, self.speed = pos, lane, 12.0


def test_bunch_drafting_by_gap_and_lane():
    me = Rider(pos=0.0, lane=0.0)
    front = BIKE_M / 2                       # your front wheel
    on = shelter_for(me, [Wheel(front + 0.5 + BIKE_M)])            # half a metre off its back wheel
    far = shelter_for(me, [Wheel(front + 5.0 + BIKE_M)])
    assert on == pytest.approx(draft.wheel_draft(0.5)) and 0.28 < on < 0.33
    assert 0 < far < on / 2
    # beside its line: less, then none
    assert shelter_for(me, [Wheel(front + 0.5 + BIKE_M, lane=0.3)]) == pytest.approx(on)
    half = shelter_for(me, [Wheel(front + 0.5 + BIKE_M, lane=0.675)])
    assert half == pytest.approx(on / 2, rel=0.01)
    assert shelter_for(me, [Wheel(front + 0.5 + BIKE_M, lane=1.0)]) == 0.0
    # beside you or behind you: nothing; the best wheel counts, not the sum
    assert shelter_for(me, [Wheel(front), Wheel(-3.0)]) == 0.0
    assert shelter_for(me, [Wheel(front + 0.5 + BIKE_M), Wheel(front + 3 + BIKE_M)]) == pytest.approx(on)


def test_you_draft_behind_any_bot_in_a_race(tmp_path):
    s = TrackSession(Settings(), Devices(), tmp_path, E.make("scratch", {"seed": 3, "bots": 6}), Gear(54, 14))
    bot = s.bunch.bots[2]
    bot.lane, bot.pos = 1.6, s.pos + BIKE_M / 2 + 0.6 + BIKE_M     # 0.6 m ahead, up the track
    others = [b for b in s.bunch.bots if b is not bot]
    for b in others:
        b.pos -= 30.0                                               # the rest out of the way
    s.lane = 1.6
    assert s.field.shelter(s.me()) == pytest.approx(draft.wheel_draft(0.6))
    s.lane = 0.0
    assert s.field.shelter(s.me()) == 0.0


def test_bots_draft_each_other_and_ride_as_a_bunch(tmp_path):
    seen = []

    def each(s):
        if s.elapsed > 60:
            bots = [b for b in s.bunch.bots if not b.gone]
            seen.append((sum(b.draft for b in bots) / len(bots), max(b.lane for b in bots)))
    race("scratch", tmp_path, power=150.0, laps=12, bots=10, each=each, max_s=600)
    avg = sum(d for d, _ in seen) / len(seen)
    assert avg > 0.12                       # most of the bunch is on a wheel most of the time
    assert max(lane for _, lane in seen) > 0.7      # and riders move up the track to come past


def test_trainer_feels_the_bunch_shelter_eased_in(tmp_path):
    s = TrackSession(Settings(), Devices(), tmp_path, E.make("scratch", {"seed": 3}), Gear(54, 14))
    s.speed = 12.0
    alone = s.trainer_params(0.0, v_t=9.0)[0]
    s.bike.cda = s.base_cda * 0.7               # onto a wheel: the physics feels it at once...
    assert s.trainer_params(0.0, v_t=9.0)[0] == pytest.approx(alone)    # ...the trainer not yet
    s.bike.cda = s.base_cda
    s.field.shelter = lambda me: 0.3            # tucked in behind a wheel from now on
    s.state, s.elapsed = "riding", 30.0         # (past the start gate)
    grades = []
    for _ in range(24):
        s.tick(DT)
        s.accel = 0.0                           # the drag alone, not the inertia
        grades.append(s.trainer_params(0.0, v_t=9.0)[0])
    s.trainer_cda = s.base_cda * 0.7
    sheltered = s.trainer_params(0.0, v_t=9.0)[0]
    drop = alone - sheltered
    assert drop > 1.0
    steps = [a - b for a, b in zip([alone] + grades, grades)]
    assert all(x >= -1e-9 for x in steps)              # it eases down...
    assert max(steps) < 0.12 * drop                     # ...a little every tick, no jerk
    assert grades[3] > sheltered + 0.7 * drop           # a second in: still mostly the old drag
    assert grades[-1] < sheltered + 0.4 * drop          # six seconds in: mostly the wheel's


# ------------------------------------------------------- laps on the bunch --
def test_lap_gain_and_loss_detection():
    bunch = {f"b{i}": 1000.0 - 2 * i for i in range(6)}          # 990..1000
    # away 200 m ahead: not yet round
    assert R.lap_changes({**bunch, "x": 1200.0}) == {}
    # come round to the bunch's last wheel from behind: a lap gained
    assert R.lap_changes({**bunch, "x": 990.0 + L - 2.0}) == {"x": 1}
    # dropped, 200 m behind: not lapped yet; caught by the bunch's front: a lap lost
    assert R.lap_changes({**bunch, "y": 800.0}) == {}
    assert R.lap_changes({**bunch, "y": 1000.0 - L + 1.0}) == {"y": -1}
    # dropped riders a few metres behind the bunch have not gained anything
    assert R.lap_changes({**bunch, "z": 960.0}) == {}
    # no bunch (fewer than 3 together): nobody gains or loses
    assert R.lap_changes({"a": 0.0, "b": 100.0, "c": 200.0}) == {}


def test_lap_gains_score_and_put_you_back_with_the_bunch():
    spec = R.RaceSpec.clean("points", {"laps": 20, "seed": 1})
    sc = R.Scoring(spec, entries(5))
    sc.lap_change("me", +1, 100.0)
    assert sc.entries["me"].laps == 1 and sc.entries["me"].points == 20
    assert sc.race_pos("me", 1250.0) == 1000.0             # a lap further round, the bunch's race
    sc.lap_change("b1", -1, 120.0)
    assert sc.entries["b1"].points == -20 and sc.race_pos("b1", 750.0) == 1000.0
    # tempo: 4 points a lap; scratch: laps only
    t = R.Scoring(R.RaceSpec.clean("tempo", {"seed": 1}), entries(3))
    t.lap_change("b2", +1, 1.0)
    assert t.entries["b2"].points == 4
    s = R.Scoring(R.RaceSpec.clean("scratch", {"seed": 1}), entries(3))
    s.lap_change("b2", +1, 1.0)
    assert s.entries["b2"].points == 0 and s.entries["b2"].laps == 1


def test_you_gain_a_lap_by_riding_away_and_lose_one_by_sitting_up(tmp_path):
    strong = race("points", tmp_path, power=lambda s: 420.0 if s.elapsed > 30 else 250.0, laps=30, bots=8,
                  strength=70, max_s=900)
    me = strong.bunch.score.entries["me"]
    assert me.laps >= 1 and me.lap_points >= 20
    weak = race("points", tmp_path, power=90.0, laps=30, bots=8, strength=110, max_s=1200)
    me = weak.bunch.score.entries["me"]
    assert me.laps <= -1 and me.lap_points <= -20
    cues = [c["kind"] for c in weak.cues]
    assert "lap_lost" in cues or any(c["kind"] == "lap_lost" for c in weak.cues)


def test_bots_attack_and_gain_laps_in_a_points_race(tmp_path):
    s = race("points", tmp_path, power=210.0, laps=40, bots=12, seed=2)
    res = s.race_result()
    assert any(r["laps"] > 0 and not r["me"] for r in res["results"])        # a bot took a lap
    assert len(res["sprints"]) == 3                                           # laps 10, 20, 30


# ---------------------------------------------------------- elimination --
def test_elimination_order_and_the_final():
    spec = R.RaceSpec.clean("elimination", {"bots": 4, "every": 2, "seed": 1})
    assert spec.laps == 8                       # 5 riders: out on laps 2, 4, 6, final on 8
    sc = R.Scoring(spec, entries(5))
    t = 0.0
    for j in range(1, 9):
        order = ["me", "b1", "b2", "b3", "b4"] if j % 2 == 0 else ["b4", "b3", "b2", "b1", "me"]
        for eid in order:                     # (the odd laps' order doesn't matter: no line)
            if sc.entries[eid].active:
                t += 1
                sc.cross(eid, j, t)
    assert sc.eliminated == ["b4", "b3", "b2"]
    assert sc.over
    res = sc.results()
    assert [r["id"] for r in res] == ["me", "b1", "b2", "b3", "b4"]
    assert [r["status"] for r in res] == ["fin", "fin", "out", "out", "out"]
    assert res[2]["out_at"] == 6 and res[4]["out_at"] == 2


def test_elimination_waits_for_the_last_rider_and_a_lapped_rider_is_pulled():
    spec = R.RaceSpec.clean("elimination", {"bots": 5, "every": 2, "seed": 1})
    sc = R.Scoring(spec, entries(6))
    for i, eid in enumerate(["me", "b1", "b2", "b3", "b4"]):
        sc.cross(eid, 2, float(i))
    assert sc.eliminated == []                 # b5 hasn't crossed yet
    sc.lap_change("b5", -1, 10.0)              # ...and is lapped: pulled out
    assert sc.eliminated == ["b5"]
    assert sc.entries["b5"].out_at is not None
    # the line resolves with the riders left: not another elimination on the same line
    assert len(sc.eliminated) == 1


def test_an_elimination_race_with_bots(tmp_path):
    s = race("elimination", tmp_path, power=260.0, bots=7, every=2)
    res = s.race_result()
    outs = [r for r in res["results"] if r["status"] == "out"]
    assert len(outs) == 6 and res["laps_total"] == 14
    # the first out is last in the result, the last out third
    assert [r["out_at"] for r in outs] == sorted((r["out_at"] for r in outs), reverse=True)
    assert [r["status"] for r in res["results"][:2]] == ["fin", "fin"]


def test_you_are_out_and_the_bots_race_it_out(tmp_path):
    s = race("elimination", tmp_path, power=120.0, bots=6, strength=110)
    me = s.bunch.score.entries["me"]
    assert me.out_at is not None and s.state == "finished"
    res = s.race_result()
    assert res["status"] == "out" and res["place"] > 2
    assert sum(1 for r in res["results"] if r["status"] == "fin") == 2      # raced out to the end


# ------------------------------------------------------ tempo and points --
def test_tempo_points_every_lap_after_the_neutral_laps():
    spec = R.RaceSpec.clean("tempo", {"laps": 10, "neutral": 4, "seed": 1})
    sc = R.Scoring(spec, entries(3))
    for j in range(1, 11):
        first = "b1" if j % 2 else "b2"
        for k, eid in enumerate([first] + [x for x in ("me", "b1", "b2") if x != first]):
            sc.cross(eid, j, j * 10 + k)
    # points on laps 5..10: b1 on 5, 7, 9; b2 on 6, 8, 10
    assert sc.entries["b1"].points == 3 and sc.entries["b2"].points == 3 and sc.entries["me"].points == 0
    res = sc.results()
    assert [r["id"] for r in res][:2] == ["b2", "b1"]      # tied on points: the last lap's placing


def test_points_race_sprints_with_a_double_final():
    spec = R.RaceSpec.clean("points", {"laps": 30, "sprint_every": 10, "seed": 1})
    assert [spec.line_kind(j, 30) for j in (9, 10, 20, 29, 30)] == [None, "sprint", "sprint", None, "finish"]
    assert [spec.sprint_points(10, 30, p) for p in range(1, 6)] == [5, 3, 2, 1, 0]
    assert [spec.sprint_points(30, 30, p) for p in range(1, 6)] == [10, 6, 4, 2, 0]
    sc = R.Scoring(spec, entries(5))
    t = 0.0
    for j in range(1, 31):
        order = ["b1", "b2", "b3", "b4", "me"] if j < 30 else ["me", "b4", "b3", "b2", "b1"]
        for eid in order:
            t += 0.1
            sc.cross(eid, j, t)
    e = sc.entries
    assert e["b1"].points == 10 and e["b2"].points == 6 + 2 and e["me"].points == 10
    assert e["b4"].points == 2 + 6 and e["b3"].points == 4 + 4
    # sprint points can't be won twice on one line (a lap gained puts you back behind it)
    sc2 = R.Scoring(spec, entries(3))
    sc2.cross("b1", 10, 1.0)
    sc2.lap_change("b1", +1, 2.0)
    sc2.cross("b1", 10, 3.0)
    assert sc2.entries["b1"].points == 5 + 20


def test_points_race_results_tie_break_on_the_final_sprint():
    spec = R.RaceSpec.clean("points", {"laps": 20, "seed": 1})
    sc = R.Scoring(spec, entries(4))
    e = sc.entries
    e["b1"].points, e["b2"].points, e["me"].points, e["b3"].points = 12, 12, 30, 12
    for k, eid in enumerate(["b3", "b2", "me", "b1"]):
        sc.entries[eid].finish = k + 1
    res = [r["id"] for r in sc.results()]
    assert res == ["me", "b3", "b2", "b1"]
    # lap points are points: +20 for a lap beats a pile of sprints
    e["b1"].points += 20
    assert [r["id"] for r in sc.results()][:2] == ["b1", "me"]


def test_scratch_results_laps_first_then_the_line():
    sc = R.Scoring(R.RaceSpec.clean("scratch", {"laps": 10, "seed": 1}), entries(4))
    sc.entries["b3"].laps = 1
    sc.entries["b1"].laps = -1
    for k, eid in enumerate(["b1", "me", "b2", "b3"]):
        sc.cross(eid, 10, float(k))
    assert [r["id"] for r in sc.results()] == ["b3", "me", "b2", "b1"]
    assert sc.over


# -------------------------------------------------------------- keirin --
def test_keirin_derny_schedule_and_pull_off():
    spec = R.RaceSpec.clean("keirin", {"seed": 1, "laps": 40})
    assert spec.laps == 5.5 and spec.total_m == 1375.0
    assert R.RaceSpec.keirin_pull_at() == 750.0                 # 625 m (2.5 laps) to go
    assert R.RaceSpec.keirin_kmh(0.0) == 30.0 and R.RaceSpec.keirin_kmh(750.0) == 50.0
    assert R.RaceSpec.keirin_kmh(375.0) == pytest.approx(40.0)
    # the race starts half a lap before the finish line: 5.5 laps end on it
    v = standard()
    ev = E.make("keirin", {"seed": 1})
    assert (ev.start_s(v) + 1375.0) % L == pytest.approx(v.marks["finish"])
    sc = R.Scoring(spec, entries(2))
    assert sc.final_j == 6 and sc.line_at(1) == 125.0 and sc.line_at(6) == 1375.0


def test_keirin_behind_the_derny(tmp_path):
    log = []

    def follow(s):
        """You sit on the wheel ahead of you in the line until the derny is off, then sprint."""
        b = s.bunch
        if b.derny is not None and b.derny.mode == "lead":
            ahead = min((o for o in b.riders() if o is not b.me and o.pos > b.me.pos),
                        key=lambda o: o.pos, default=None)
            gap = (ahead.pos - ahead.length - (b.me.pos + BIKE_M / 2)) if ahead else 10.0   # (front wheel)
            return max(0.0, min(600.0, 150.0 + 120.0 * (gap - 1.0) + 30 * (ahead.speed - s.speed if ahead else 0)))
        return 700.0

    def each(s):
        d = s.bunch.derny
        log.append((d.mode, d.pos, d.speed, [b.pos for b in s.bunch.bots], d.gone))
    s = race("keirin", tmp_path, power=follow, bots=6, each=each)
    leading = [x for x in log if x[0] == "lead"]
    # it rides up to about 50 km/h and pulls off at 750 m (2.5 laps to go)
    assert max(x[2] for x in leading) * 3.6 == pytest.approx(50.0, abs=2.0)
    off = next(x for x in log if x[0] == "off")
    assert off[1] == pytest.approx(750.0, abs=6.0)
    # nobody passed it while it led
    for mode, dpos, _, bots, _ in leading:
        assert all(p <= dpos - 2.1 + 0.01 for p in bots)
    assert log[-1][4] or s.bunch.derny.mode == "off"
    res = s.race_result()
    assert res["status"] == "fin" and res["laps_total"] == 6
    assert all(r["status"] == "fin" for r in res["results"])
    # drawn places: single file behind the derny
    assert s.bunch.me_slot in range(1, 8)


def test_keirin_riders_come_round_you_if_you_lose_the_derny(tmp_path):
    """You at the front, soft-pedalling: the line behind you comes round you and chases the
    derny (still never past it)."""
    log = []

    def each(s):
        d = s.bunch.derny
        if d.mode == "lead":
            log.append((s.bunch.me.pos, d.pos, [b.pos for b in s.bunch.bots]))
    s = race("keirin", tmp_path, power=60.0, bots=5, each=each, max_s=120, seed=3)
    me0, _, bots0 = log[0]
    assert all(p < me0 for p in bots0)                          # (you drawn first behind the derny)
    me1, d1, bots1 = log[-1]
    assert sum(p > me1 for p in bots1) >= 4                     # they came round you
    gaps = [dp - max(ps) for _, dp, ps in log]
    worst = max(range(len(gaps) // 2), key=lambda i: gaps[i])
    assert min(gaps[worst:]) < gaps[worst] - 15.0               # and chase the derny down
    assert all(p <= dp - 2.1 + 0.01 for _, dp, ps in log for p in ps)


def test_passing_the_derny_gets_you_relegated(tmp_path):
    s = race("keirin", tmp_path, power=600.0, bots=4)
    res = s.race_result()
    mine = next(r for r in res["results"] if r["me"])
    assert mine["status"] == "rel" and mine["place"] == len(res["results"])
    assert "relegated" in [c["kind"] for c in s.cues] or s.bunch.score.entries["me"].relegated


# -------------------------------------------------------- whole races --
def test_a_seeded_race_finishes_the_same_every_time(tmp_path):
    a = race("scratch", tmp_path, power=230.0, laps=6, bots=6).race_result()
    b = race("scratch", tmp_path, power=230.0, laps=6, bots=6).race_result()
    assert a["results"] == b["results"]
    assert [r["status"] for r in a["results"]] == ["fin"] * 7
    places = [r["finish"] for r in a["results"]]
    assert sorted(places) == list(range(1, 8))
    c = race("scratch", tmp_path, power=230.0, laps=6, bots=6, seed=8).race_result()
    assert [r["name"] for r in c["results"]] != [r["name"] for r in a["results"]]


def test_bots_hold_their_line_in_the_last_200_m(tmp_path):
    moves = []

    def each(s):
        b = s.bunch
        for bot in b.bots:
            r = b.score.race_pos(bot.id, bot.pos)
            togo = b.score.line_at(b.score.final_j) - r
            if 0 < togo < 190 and b.score.entries[bot.id].active:
                prev = getattr(bot, "_t_lane", None)
                if prev is not None:
                    moves.append((prev, bot.lane))
                bot._t_lane = bot.lane
    race("scratch", tmp_path, power=200.0, laps=8, bots=10, each=each)
    assert moves
    for a, b in moves:
        assert b >= a - 1e-6                       # nobody moves down
        if a <= SPRINT_LANE:
            assert b == pytest.approx(a, abs=0.25)      # below the sprinter's line: kept (lane change already under way)


def test_bots_never_ride_through_each_other(tmp_path):
    worst = []

    def each(s):
        bots = [b for b in s.bunch.bots if not b.gone]
        for a in bots:
            for o in bots:
                if o is a or abs(o.lane - a.lane) >= 0.5:
                    continue
                d = (o.pos - a.pos + L / 2) % L - L / 2
                if 0 < d < BIKE_M:
                    worst.append(d)
    race("points", tmp_path, power=200.0, laps=20, bots=14, each=each, max_s=500)
    assert not worst


def test_a_race_is_saved_with_its_result_and_counted(tmp_path, monkeypatch):
    s = race("scratch", tmp_path, power=300.0, laps=3, bots=4, strength=60)
    s.state = "finished"
    aid = s.save()
    saved = json.loads((tmp_path / f"{aid}.json").read_text(encoding="utf-8"))["summary"]
    assert saved["activity_type"] == "track"
    r = saved["track"]["race"]
    assert r["kind"] == "scratch" and r["of"] == 5 and r["place"] == 1 and r["status"] == "fin"
    assert saved["track"]["result"] is None                  # no clock of its own: not a PB
    assert records.personal_bests(tmp_path) == {}
    st = records.race_stats(tmp_path)
    assert st["scratch"]["races"] == 1 and st["scratch"]["wins"] == 1 and st["scratch"]["best"] == 1


def test_stopping_early_is_a_dnf(tmp_path):
    s = race("points", tmp_path, power=220.0, laps=20, bots=6, max_s=120)
    assert s.state == "riding"
    s.state = "finished"                     # the rider ended the ride
    res = s.race_result()
    assert res["status"] == "dnf" and res["place"] == 7
    assert all(r["status"] == "fin" for r in res["results"] if not r["me"])


def test_race_options_are_cleaned():
    r = R.RaceSpec.clean("points", {"bots": 99, "strength": 5, "laps": "x", "sprint_every": 0, "seed": -4})
    assert r.bots == 20 and r.strength == 50 and r.laps == 40 and r.sprint_every == 2 and r.seed == 0
    assert R.RaceSpec.clean("scratch", None).laps == 20
    assert R.RaceSpec.clean("elimination", {"bots": 8, "every": 3}).laps == 24
    with pytest.raises(ValueError):
        R.RaceSpec.clean("madison", {})
    ev = E.make("tempo", {"laps": 12, "bots": 3, "seed": 5})
    assert ev.race and ev.options["laps"] == 12 and ev.options["seed"] == 5 and not ev.timed


def test_api_starts_a_race_and_remembers_the_choice_without_the_seed(tmp_path, monkeypatch):
    monkeypatch.setattr(track_api.config, "activities_dir", lambda: tmp_path)

    class Core:
        settings = Settings()
        devices = Devices()

        def get_workout(self, wid):
            raise KeyError(wid)
    core = Core()
    core.settings.save = lambda: None
    s = track_api.make_session(core, {"event": "points", "options": {"bots": 5, "laps": 20, "seed": 9}})
    assert s.bunch is not None and s.bunch.spec.bots == 5 and s.bunch.spec.seed == 9
    kept = core.settings.track["options"]["points"]
    assert kept["bots"] == 5 and kept["laps"] == 20 and "seed" not in kept
    st = s.track_state()
    race_ = st["race"]
    assert race_["laps"] == 20 and race_["laps_to_go"] == 20 and len(race_["riders"]) == 5
    assert len(race_["standings"]) == 6 and race_["me"]["slot"] >= 1
    assert st["phase"] == "countdown"
    assert isinstance(TrackBot, type)
