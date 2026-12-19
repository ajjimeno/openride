"""Repeat for solo rides: once, out and back (x N, ending at the top), N laps, until I stop."""
import asyncio
import json

import pytest

from simbici import ghost as ghosts
from simbici import segments
from simbici.ble.devices import DeviceManager
from simbici.config import Settings
from simbici.route import MAX_REPEAT, Route, out_and_back, ride_plan
from simbici.session import RideSession


def road(length=3000.0, climb_to=2000.0, grade=0.05, loop=False):
    """A straight road north, climbing `grade` up to `climb_to`, then flat."""
    pts = []
    for i in range(int(length // 10) + 1):
        d = i * 10.0
        pts.append([45.0 + d / 111_000.0, 7.0, 500.0 + min(d, climb_to) * grade, d])
    return {"id": "abc123", "name": "Hill", "distance_m": length, "ascent_m": climb_to * grade,
            "loop": loop, "points": pts}


def session(tmp_path, data, **kw):
    plan = ride_plan(data, **kw)
    s = RideSession(Route(plan.data), Settings(), DeviceManager(), tmp_path)
    s.set_plan(plan)
    s.devices.readings = lambda: {"power": 250, "cadence": 90, "hr": 0}
    s.state = "riding"
    return s, plan


def ride_to(s, d, speed=10.0):
    """Jump to just before `d` and ride over it."""
    s.distance, s.speed = d - 1.0, speed
    for _ in range(4):
        s.tick(0.25)


# ------------------------------------------------------------- the plans ---

def test_once_and_plain_out_and_back_are_as_before():
    d = road()
    once = ride_plan(d)
    assert once.data is d and once.finish_at is None and once.lap_m is None
    oab = ride_plan(d, True)
    assert oab.data == out_and_back(d) and not oab.data.get("loop") and oab.finish_at is None
    assert oab.summary(6000) == {}


def test_out_and_back_times_n_geometry():
    d = road()
    p = ride_plan(d, True, 3)
    r = Route(p.data)
    assert r.loop and r.length == pytest.approx(6000) and p.lap_m == pytest.approx(6000)
    assert p.finish_at == pytest.approx(18000) and p.laps == 3
    assert p.data["turnaround_m"] == pytest.approx(3000) and p.data["out_and_back"]
    assert "×3" in p.data["name"]
    # up, down, up, down, up, down: the same road each time, finishing at the start
    for lap in range(3):
        up, top, down = r.at(lap * 6000 + 1000), r.at(lap * 6000 + 3000), r.at(lap * 6000 + 5000)
        assert up.grade > 3 and down.grade < -3
        assert up.ele == pytest.approx(down.ele, abs=0.5) and top.ele == pytest.approx(600, abs=0.5)
    assert r.at(p.finish_at).lat == pytest.approx(d["points"][0][0])
    # a repeat other than once implies out and back
    assert ride_plan(d, False, 2).data.get("out_and_back")


def test_end_at_the_top_drops_the_last_way_down():
    d = road()
    p = ride_plan(d, True, 3, end_at_top=True)
    assert p.finish_at == pytest.approx(15000) and p.end_at_top
    assert Route(p.data).at(p.finish_at).ele == pytest.approx(600, abs=0.5)     # at the top
    assert not ride_plan(d, True, 1, end_at_top=True).end_at_top                # once: nothing to drop
    assert not ride_plan(d, True, 0, end_at_top=True).end_at_top                # until I stop: no end


def test_loop_laps_and_until_i_stop():
    d = road(loop=True)
    one = ride_plan(d, False, 1)
    assert one.data is d and one.finish_at == pytest.approx(3000) and one.lap_m is None
    three = ride_plan(d, True, 3)                       # out and back means nothing on a loop
    assert three.data is d and three.finish_at == pytest.approx(9000) and three.lap_m == pytest.approx(3000)
    forever = ride_plan(d, False, 0)
    assert forever.finish_at is None and forever.laps == 0 and forever.lap_m == pytest.approx(3000)
    assert ride_plan(d, False, "x").finish_at == pytest.approx(3000)            # junk: once
    assert ride_plan(d, False, 999).laps == MAX_REPEAT


# ---------------------------------------------------------- the session ---

def test_session_finishes_after_n_out_and_backs(tmp_path):
    s, p = session(tmp_path, road(), out_and_back_=True, repeat=2)
    assert s.snapshot()["ride_length"] == pytest.approx(12000)
    ride_to(s, 6000)                               # back at the start after the first: on we go
    assert s.state == "riding" and s.snapshot()["lap"] == {"n": 2, "of": 2}
    ride_to(s, 9000)                               # the top the second time
    assert s.state == "riding"
    ride_to(s, 12000)
    assert s.state == "finished" and s.distance == pytest.approx(12000)
    summ = s.summary()
    assert summ["distance_m"] == pytest.approx(12000) and summ["out_and_back"]
    assert summ["repeat"] == {"laps": 2, "laps_done": 2, "lap_m": 6000.0, "end_at_top": False}


def test_session_ending_at_the_top(tmp_path):
    s, p = session(tmp_path, road(), out_and_back_=True, repeat=3, end_at_top=True)
    ride_to(s, 9000)
    assert s.state == "riding"
    ride_to(s, 15000)
    assert s.state == "finished" and s.distance == pytest.approx(15000)
    assert s.snapshot()["lap"] == {"n": 3, "of": 3}
    assert s.summary()["repeat"]["laps_done"] == 3


def test_session_finishes_after_n_laps_of_a_loop(tmp_path):
    s, _ = session(tmp_path, road(loop=True), repeat=3)
    ride_to(s, 3000)
    ride_to(s, 6000)
    assert s.state == "riding" and s.snapshot()["lap"] == {"n": 3, "of": 3}
    ride_to(s, 9000)
    assert s.state == "finished" and s.summary()["repeat"]["laps_done"] == 3


def test_one_lap_of_a_loop_finishes_at_its_end(tmp_path):
    s, _ = session(tmp_path, road(loop=True), repeat=1)
    assert s.snapshot()["lap"] is None                       # nothing to count
    ride_to(s, 3000)
    assert s.state == "finished" and "repeat" not in s.summary()


def test_until_i_stop_never_finishes(tmp_path):
    s, _ = session(tmp_path, road(), out_and_back_=True, repeat=0)
    for d in (3000, 6000, 30000):
        ride_to(s, d)
    assert s.state == "riding" and s.snapshot()["ride_length"] is None
    assert s.snapshot()["lap"] == {"n": 6, "of": None}
    assert s.summary()["repeat"] == {"laps": 0, "laps_done": 5, "lap_m": 6000.0, "end_at_top": False}


def test_pacers_finish_where_the_ride_does(tmp_path):
    from simbici import pacer as pacers
    s, p = session(tmp_path, road(), out_and_back_=True, repeat=2)
    s.pacers = pacers.PacerGroup(s.route, s.finish_at or (None if s.route.loop else s.route.length))
    assert s.pacers.end_d == pytest.approx(12000)


# ------------------------------------------------------- climbs and laps ---

def test_climbs_come_round_on_every_repeat(tmp_path):
    s, _ = session(tmp_path, road(), out_and_back_=True, repeat=3, end_at_top=True)
    assert [c["id"] for c in s.climbs] == [c["id"] for c in segments.find_climbs(out_and_back(road())["points"])]
    c = s.climbs[0]
    for lap in range(3):
        st = s.segment_tracker.state(100.0 * lap, lap * 6000 + c["start_m"] + 100)
        assert st["phase"] == "on" and st["to_top_m"] == pytest.approx(c["end_m"] - c["start_m"] - 100, abs=1)
        down = s.segment_tracker.state(100.0 * lap + 50, lap * 6000 + 4000)    # on the way down
        assert down is None or down["phase"] == "next"
    # after the last top the ride ends: no "next climb" in a lap that won't be ridden
    assert s.segment_tracker.state(1000.0, 2 * 6000 + c["end_m"] + 10) is None


def test_each_repeat_is_timed_and_the_best_kept():
    climb = {"id": "0-2000", "name": "The climb", "category": "Cat 4", "length_m": 2000, "avg_grade": 5.0,
             "gain_m": 100, "start_m": 0.0, "end_m": 2000.0}
    lap = 6000.0
    samples, t, d = [], 0.0, 0.0
    for k in range(3):                        # each climb faster than the one before
        up = 400 - 50 * k
        for _ in range(int(up)):
            t += 1; d += 2000 / up; samples.append({"el": t, "dist": d, "power": 250})
        for _ in range(400):
            t += 1; d += 4000 / 400; samples.append({"el": t, "dist": d, "power": 100})
    res = segments.time_segments(samples, [climb], lap)
    assert res[0]["time_s"] == pytest.approx(300, abs=2) and res[0]["efforts"] == 3
    assert "efforts" not in segments.time_segments(samples[:500], [climb], lap)[0]


# --------------------------------------------------------------- ghosts ---

def test_a_longer_ride_is_a_ghost_timed_at_this_rides_end(tmp_path):
    def save(aid, dist, el, speed=10.0):
        samples = [{"el": float(i), "dist": i * speed} for i in range(int(el) + 1)]
        (tmp_path / f"{aid}.json").write_text(json.dumps({"summary": {
            "id": aid, "route_id": "r", "out_and_back": True, "distance_m": dist, "elapsed_s": el},
            "samples": samples}), encoding="utf-8")
    save("20261201-100000", 18000, 1800)            # 3 x out and back at 10 m/s
    save("20261202-100000", 6000, 700, speed=6000 / 700)   # once, slower
    c = ghosts.candidates(tmp_path, "r", True, 6000)
    assert [x["id"] for x in c] == ["20261201-100000", "20261202-100000"]
    assert c[0]["elapsed_s"] == pytest.approx(600) and c[0]["label"].startswith("10:00")
    c3 = ghosts.candidates(tmp_path, "r", True, 18000)
    assert [x["finished"] for x in c3] == [True, False]


# ----------------------------------------------------------- the server ---

def test_repeat_over_websocket(tmp_path, monkeypatch):
    import simbici.server as server
    from test_server import ROOT, FakeDem, client, upload
    monkeypatch.setenv("SIMBICI_HOME", str(tmp_path))
    monkeypatch.setattr(server, "DemSampler", FakeDem)
    monkeypatch.setattr("simbici.session.TICK_S", 0.02)
    gpx = ROOT / "simbici" / "samples" / "carson-pass.gpx"   # a climb, not a loop: end_at_top applies

    async def go():
        c = await client(sim=True)
        try:
            body = await (await upload(c, "/api/routes", gpx)).json()
            L = body["distance_m"]
            ws = await c.ws_connect("/ws")
            await ws.send_json({"cmd": "start_route", "route_id": body["id"], "out_and_back": True,
                                "repeat": 3, "end_at_top": True})
            session = state = None
            while state is None:
                msg = json.loads((await ws.receive(timeout=5)).data)
                if msg["type"] == "session":
                    session = msg
                elif msg["type"] == "state" and session:
                    state = msg
            if body.get("loop"):
                assert session["laps"] == 3 and session["finish_at"] == pytest.approx(3 * L, abs=1)
            else:
                assert session["laps"] == 3 and session["end_at_top"]
                assert session["finish_at"] == pytest.approx(5 * L, abs=1) and session["lap_m"] == pytest.approx(2 * L, abs=1)
                assert state["route_length"] == pytest.approx(2 * L, abs=1)
            assert state["ride_length"] == pytest.approx(session["finish_at"])
            assert state["lap"] == {"n": 1, "of": 3}
            assert isinstance(session["climbs"], list)
            g = await c.get(f"/api/ghosts?route_id={body['id']}&out_and_back=1&repeat=3&end_at_top=1")
            assert g.status == 200 and await g.json() == []
            await ws.send_json({"cmd": "end"})
            await ws.close()
        finally:
            await c.close()
    asyncio.run(go())


# ------------------------------------------------------ climbing left ---

def test_climb_left_matches_the_route_ascent_and_counts_down():
    from simbici.route import ascent, cumulative_ascent
    d = road()                                    # 100 m of climbing in the first 2 km
    r = Route(d)
    assert r.up[-1] == pytest.approx(ascent(r.ele)) == pytest.approx(100.0)
    assert cumulative_ascent([]) == []
    assert r.climb_left(0, r.length) == pytest.approx(100.0)
    assert r.climb_left(1000, r.length) == pytest.approx(50.0, abs=2.5)
    assert r.climb_left(2500, r.length) == 0.0
    # past the end: lap after lap
    assert r.climbed_to(r.length * 2) == pytest.approx(200.0)


def test_snapshot_climb_left_once_laps_and_out_and_back(tmp_path):
    d = road()
    s, _ = session(tmp_path, d)
    assert s.snapshot()["climb_left"] == 100
    ride_to(s, 1000)
    assert 45 <= s.snapshot()["climb_left"] <= 55
    # three laps of a loop: all three laps' climbing at the start
    loop = road(loop=True)
    s, _ = session(tmp_path, loop, repeat=3)
    assert s.snapshot()["climb_left"] == 300
    # until I stop: to the end of this lap
    s, _ = session(tmp_path, loop, repeat=0)
    assert s.snapshot()["climb_left"] == 100
    # out and back: the way back is downhill, nothing more to climb at the top
    s, _ = session(tmp_path, d, out_and_back_=True)
    assert s.snapshot()["climb_left"] == 100
    ride_to(s, 3000)
    assert s.snapshot()["climb_left"] == 0
