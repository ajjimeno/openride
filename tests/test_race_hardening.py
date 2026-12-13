"""Race server hardening: each test pins one abuse or consistency defect that was fixed
(category bypass, late-join teleport, relay memory, implausible speed, event-list caching,
subscriber limits, race surfaces, accounts hellos, results after a disqualification)."""
import asyncio
import json

import pytest

from openride.race.hub import RaceError, RaceHub
from openride.race.policy import Policy
from openride.race.profiles import JsonProfileStore

from test_race_access import ANN, BOB, ORG, err, prof
from test_race_access import hub  # noqa: F401  (fixture)
from test_race_hub import NOW, body


# --------------------------------------------------------------- categories --
def test_profile_category_cannot_bypass_enforcement(hub):
    eid = hub.create_event(body(), identity=ORG)["event"]["id"]
    strong = prof("x", ftp=350, weight=70)                         # 5 W/kg: an A rider
    status, msg = err(hub.signup, eid, {**strong, "category": "D"}, "D", identity=BOB)
    assert status == 400 and "A" in msg
    out = hub.signup(eid, {**strong, "category": "D"}, "A", identity=BOB)
    assert out["entry"]["category"] == "A" and out["allowed_categories"] == ["A"]


# ----------------------------------------------------------- late-join teleport --
def test_late_first_report_starts_at_the_line():
    from openride.race import protocol as P
    from test_race_engine import engine, rider, road
    eng = engine(road(20000), real=[(rider("me", ftp=250, weight=75.0), None)], drafting=False,
                 bots_per_category=3)
    while eng.t < 290:
        eng.tick(0.5)
    st = P.clean_rider_state({"state": "riding", "distance": 1e6, "speed_kmh": 35, "power": 200})
    assert eng.update_real("me", st)
    me = next(r for r in eng.racers if r.e.id == "me")
    assert me.dist < 400                               # not the ~5.5 km of 290 s at the ceiling
    leader = max(r.dist for r in eng.racers if r.bot)
    assert leader > 2000


# ------------------------------------------------------------------ relay memory --
def _relay_route(i, n=2000):
    return {"id": "abcdef12", "name": f"R{i}", "distance_m": n * 5.0, "ascent_m": 0, "loop": False,
            "points": [[-37.0 + k * 1e-5, 145.0 + i * 1e-6, 100.0, k * 5.0] for k in range(n)], "ele_dem": None}


def test_relay_bounds_route_memory(monkeypatch):
    from openride import group
    from openride.group import Relay
    relay = Relay()
    monkeypatch.setattr(Relay, "ROUTE_BYTES_PER_ROOM", 200_000)
    monkeypatch.setattr(Relay, "ROUTE_BYTES_TOTAL", 500_000)
    rooms = [group.Room(relay) for _ in range(4)]
    for k, room in enumerate(rooms):
        relay.rooms[f"ROOM{k:06d}"] = room
        for i in range(8):
            room.keep_route(_relay_route(k * 10 + i))
        assert room.route_bytes <= Relay.ROUTE_BYTES_PER_ROOM
    assert relay.route_bytes == sum(r.route_bytes for r in rooms) <= Relay.ROUTE_BYTES_TOTAL
    assert rooms[-1].routes                                  # the newest room keeps its routes
    latest = rooms[-1].find_route("abcdef12")
    assert json.loads(latest)["name"] == "R37"


def test_relay_limits_new_rooms_per_address_and_makes_way(monkeypatch):
    from aiohttp.test_utils import TestClient, TestServer
    from openride.group import CODE_HEADER, Relay
    monkeypatch.setattr(Relay, "ROOMS_PER_ADDRESS", 3)
    monkeypatch.setattr(Relay, "MAX_ROOMS", 2)

    async def go():
        relay = Relay()
        c = TestClient(TestServer(relay.app()))
        await c.start_server()
        try:
            got = []
            for k in range(4):
                try:
                    ws = await c.ws_connect("/api/group/ws", headers={CODE_HEADER: f"ROOMCODE{k:02d}"})
                    await ws.close()
                    got.append("ok")
                except Exception as e:                       # WSServerHandshakeError
                    got.append(getattr(e, "status", e))
                await asyncio.sleep(0.05)
            # the third room evicts the longest-empty one instead of "the relay is full";
            # the fourth new room from the address within the hour is refused
            assert got == ["ok", "ok", "ok", 429] and len(relay.rooms) == 2
        finally:
            await c.close()
    asyncio.run(go())


# ------------------------------------------------------------- speed for the power --
def _ride(drafting, honest, clamp=False):
    import math as _m
    from openride.physics import BikeModel
    from openride.race import protocol as P
    from test_race_engine import engine, rider, road
    eng = engine(road(20000, lambda d: 100 + 300 * _m.sin(d / 3000.0)), real=[(rider("me", ftp=250, weight=75.0), None)],
                 drafting=drafting, bots_per_category=0)
    eng.speed_power_clamp = clamp
    bike = BikeModel(mass_kg=83, cda=0.32 * (0.55 if drafting else 1), crr=0.004)
    v = d = 0.0
    while not eng.done and eng.t < 3600:
        eng.tick(0.5)
        if honest:                      # openride's own physics at 300 W (full draft all the way)
            g, e = eng._at(min(d, 19999))
            v = bike.step(v, 300, g, 0.5, e)
            d += v * 0.5
            st = {"state": "riding", "distance": d, "speed_kmh": v * 3.6, "power": 300}
        else:                           # a modified client: modest power, as far as allowed
            st = {"state": "riding", "distance": 1e6, "speed_kmh": 40, "power": 220}
        eng.update_real("me", P.clean_rider_state(st))
    return eng


@pytest.mark.parametrize("drafting", [False, True])
def test_power_check_flags_speed_the_power_cannot_give(drafting):
    assert "me" in _ride(drafting, honest=False).implausible()
    assert _ride(drafting, honest=True).implausible() == {}


def test_power_check_clamp_holds_the_distance():
    free, held = _ride(False, honest=False), _ride(False, honest=False, clamp=True)
    t_free, t_held = free._by_id["me"].time_s, held._by_id["me"].time_s
    assert t_held is None or t_held > t_free * 1.3


def test_power_check_flag_reaches_results(hub):
    from test_race_hub import FakeEngine
    FakeEngine.implausible = lambda self: {ANN.id: {"claimed_m": 1000, "power_model_m": 600, "window_s": 60}}
    try:
        async def go():
            eid = hub.create_event(body(start_at=NOW + 5, bots_per_category=0), identity=ORG)["event"]["id"]
            hub.signup(eid, prof("x"), identity=ANN)
            hub.signup(eid, prof("y"), identity=BOB)
            hub.clock.t = NOW + 6
            await hub.run_once()
            for rid in (ANN.id, BOB.id):
                hub.clock.t += 0.5
                hub.rider_state(eid, rid, {"state": "riding", "distance": 2000, "power": 200})
            hub.clock.t += 1
            await hub.run_once()
            res = hub.results(eid)
            assert res["review"] == {ANN.id: ["speed_power"]}
            ev = hub.reviews.get(eid, ANN.id)
            assert ev["evidence"]["speed_power"]["claimed_m"] == 1000
        asyncio.run(go())
    finally:
        del FakeEngine.implausible


def test_policy_speed_power_action_is_checked():
    assert Policy.load(speed_power_action="clamp").speed_power_action == "clamp"
    with pytest.raises(ValueError):
        Policy.load(speed_power_action="ban")
