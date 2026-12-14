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


# -------------------------------------------------------------- the event index --
def test_event_list_parses_only_changed_files(hub, monkeypatch):
    from openride.race import events as evmod
    eids = [hub.create_event(body(name=f"Race {i}"), identity=ORG)["event"]["id"] for i in range(3)]
    store = hub.store
    store.list(now=NOW)
    parsed = []
    real = evmod.Event.from_dict
    monkeypatch.setattr(evmod.Event, "from_dict", staticmethod(lambda d: parsed.append(d["id"]) or real(d)))
    monkeypatch.setattr(store, "LIST_TTL_S", 0.0)       # every list() checks the directory
    assert len(store.list(now=NOW)) == 3 and parsed == []
    ev = store.get(eids[0])
    parsed.clear()
    ev.name = "Renamed"
    store.update(ev)
    assert {e.name for e in store.list(now=NOW)} == {"Renamed", "Race 1", "Race 2"}
    assert parsed == [eids[0]]
    store.delete(eids[1])
    assert len(store.list(now=NOW)) == 2
    # a file changed behind the store's back is seen too (its stamp changed)
    p = store.dir / f"{eids[2]}.json"
    doc = json.loads(p.read_text(encoding="utf-8"))
    doc["name"] = "Edited by hand"
    p.write_text(json.dumps(doc), encoding="utf-8")
    assert "Edited by hand" in {e.name for e in store.list(now=NOW)}


def test_event_list_gets_are_served_from_the_index(hub, monkeypatch):
    from aiohttp.test_utils import TestClient, TestServer
    from openride.race import events as evmod
    hub.create_event(body(), identity=ORG)

    async def go():
        c = TestClient(TestServer(hub.app()))
        await c.start_server()
        try:
            assert (await c.get("/api/events")).status == 200
            calls = []
            real = evmod.Event.from_dict
            monkeypatch.setattr(evmod.Event, "from_dict", staticmethod(lambda d: calls.append(1) or real(d)))
            for _ in range(20):
                assert (await c.get("/api/race/info")).status == 200
                assert (await c.get("/api/events")).status == 200
            assert calls == []
        finally:
            await c.close()
    asyncio.run(go())


# ------------------------------------------------------------- spectator limit --
def test_spectators_cannot_lock_entrants_out(hub, monkeypatch):
    monkeypatch.setattr(RaceHub, "MAX_SPECTATORS", 3)
    eid = hub.create_event(body(), identity=ORG)["event"]["id"]
    tok = hub.signup(eid, prof("x"), identity=ANN)["entry_token"]
    for _ in range(3):
        hub.subscribe(eid, lambda m: None)
    with pytest.raises(RaceError) as e:
        hub.subscribe(eid, lambda m: None)
    assert e.value.status == 429
    got = []
    hub.subscribe(eid, got.append, ANN.id, tok)          # the entrant still gets in
    assert got[0]["type"] == "welcome" and got[0]["role"] == "rider"


# ------------------------------------------------------- the same road for all --
def test_race_rolling_resistance_ignores_local_surfaces_and_settings(tmp_path):
    from openride.ble.devices import DeviceManager
    from openride.config import Settings
    from openride.route import Route
    from openride.session import RACE_CRR, RideSession
    from test_race_engine import road
    from openride.race.bots import CRR
    st = Settings()
    st.crr = 0.0025                                     # someone's fast tyres
    s = RideSession(Route(road(2000)), st, DeviceManager(), tmp_path)
    s.scenery = {"surface": [[0, 1e6, "gravel"]]}       # as if their OSM cache had it
    s.state = "riding"
    s.tick(0.1)
    assert s.bike.crr > st.crr * 2 and s.crr_factor(100) > 1    # a free ride: the surface counts
    s.race_event_id = "00000000abcd"
    s.tick(0.1)
    assert s.bike.crr == RACE_CRR == CRR and s.crr_factor(100) == 1.0


# ------------------------------------------------------- accounts server hellos --
def test_accounts_hellos_need_a_sign_in_and_a_valid_entry_before_introspection(tmp_path, monkeypatch):
    from aiohttp import web
    from aiohttp.test_utils import TestClient, TestServer
    from openride.race import hub as hubmod
    from openride.race import protocol as P
    from openride.race.auth import AccountsAuth
    from test_race_hub import Clock, FakeEngine, fake_field, flat_route
    monkeypatch.setattr(RaceHub, "engine_factory", staticmethod(FakeEngine))
    monkeypatch.setattr(RaceHub, "field_factory", staticmethod(fake_field))
    monkeypatch.setattr(hubmod, "SIGN_IN_CHECKS_PER_MIN", 3)
    asked = []

    async def introspect(request):
        tok = (await request.json()).get("token")
        asked.append(tok)
        if tok == "ann-token-0123456789x":
            return web.json_response({"active": True, "id": "acct-42", "name": "Ann", "verified": True})
        return web.json_response({"active": False})

    async def go():
        app = web.Application()
        app.router.add_post("/api/introspect", introspect)
        acc = TestServer(app)
        await acc.start_server()
        auth = AccountsAuth(str(acc.make_url("")), "ik-secret")
        hub = RaceHub(tmp_path / "race", JsonProfileStore(tmp_path / "p.json"), clock=Clock(), auth=auth,
                      accounts_url="https://acc.example", policy=Policy(organisers=["acct-42"]))
        hub.routes.save(flat_route())
        c = TestClient(TestServer(hub.app()))
        await c.start_server()
        hdr = {"Authorization": "Bearer ann-token-0123456789x"}
        try:
            eid = (await (await c.post("/api/events", json=body(bots_per_category=0), headers=hdr)).json())["event"]["id"]
            r = await c.post(f"/api/events/{eid}/entries", json={"profile": prof("acct-42")}, headers=hdr)
            entry = (await r.json())["entry_token"]
            asked.clear()

            async def hello(**kw):
                w = await c.ws_connect("/api/race/ws")
                await w.send_json({"type": "hello", "event_id": eid, "role": "rider", "rider_id": "acct-42",
                                   "token": entry, "proto": P.PROTO, **kw})
                m = await w.receive_json(timeout=5)
                code = None if m["type"] == "welcome" else (await w.receive()).data
                await w.close()
                return m["type"], code

            assert await hello() == ("error", P.WS_BAD_TOKEN)                  # no sign-in
            assert await hello(auth="short") == ("error", P.WS_BAD_TOKEN)      # not a credential's shape
            for i in range(5):                                                  # a wrong entry token
                assert await hello(token="x" * 20, auth=f"random-{i:02d}-0123456789abcdef") == ("error", P.WS_BAD_TOKEN)
            assert asked == []                    # the accounts service was never asked
            assert hub._strikes_of("127.0.0.1") >= 7
            assert await hello(auth="ann-token-0123456789x") == ("welcome", None)
            for i in range(2):
                await hello(auth=f"random-{i:02d}-0123456789abcdef")
            assert len(asked) == 3
            assert await hello(auth="random-09-0123456789abcdef") == ("error", 1013)   # checks per address
            assert len(asked) == 3
        finally:
            await c.close()
            await acc.close()
            await auth.close()
    asyncio.run(go())


# ------------------------------------------------------- results after a DQ --
def test_disqualification_recomputes_gaps_and_category_places():
    from openride.race.hub import _apply_review
    from test_race_engine import engine, rider, road
    eng = engine(road(5000), real=[(rider("me", ftp=250, weight=75.0), None)], bots_per_category=3, drafting=False)
    while not eng.done:
        eng.tick(0.5)
        r = eng._by_id["me"]
        eng.update_real("me", {"state": "riding", "distance": r.rep_d + 25, "speed_kmh": 50, "power": 300})
    res = json.loads(json.dumps(eng.results()))
    cat = next(x["category"] for x in res["overall"] if x["id"] == "me")
    assert res["by_category"][cat][0]["id"] == "me"
    _apply_review(res, "me", "disqualify")
    rows = res["by_category"][cat]
    fin = [r for r in rows if r["state"] == "finished"]
    assert fin[0]["cat_pos"] == 1 and fin[0]["gap_s"] == 0.0
    for r in fin:
        assert r["gap_s"] == round(r["time_s"] - fin[0]["time_s"], 1)
    me = next(r for r in rows if r["id"] == "me")
    assert me["disqualified"] and me["gap_s"] is None and me["cat_pos"] == len(rows)
    overall = {r["id"]: r for r in res["overall"]}
    for r in rows:
        assert (overall[r["id"]]["cat_pos"], overall[r["id"]]["gap_s"]) == (r["cat_pos"], r["gap_s"])
