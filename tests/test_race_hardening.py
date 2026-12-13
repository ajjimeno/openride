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
