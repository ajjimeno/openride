"""Competitions end to end with the real parts (no fakes): RaceHub + RaceEngine + bots,
reached through the RaceController as openride does, in-process (LocalRaceClient) and
over HTTP + websocket (RemoteRaceClient against RaceHub.app()), and the local server's
/api/race/* with its in-process hub."""
from __future__ import annotations

import asyncio
import json
import time

import pytest
from aiohttp.test_utils import TestClient, TestServer

import openride.server as server
from openride.race.client import LocalRaceClient, RaceController, RemoteRaceClient
from openride.race.hub import RaceError, RaceHub
from openride.race.profiles import JsonProfileStore, RiderProfile
from openride.route import RouteStore, route_fingerprint

NOW = 1_800_000_000.0


def road(rid="e2e0abcd01", km=2.0, loop=False):
    """A straight, gently rising road north, ``km`` long (points every 10 m)."""
    n = int(km * 100) + 1
    pts = [[-37.0 + i * 10 / 111_320, 146.0, 100.0 + i * 0.1, i * 10.0] for i in range(n)]
    if loop:
        pts[-1][:2] = pts[0][:2]
    return {"id": rid, "name": "E2E road", "distance_m": pts[-1][3], "ascent_m": n * 0.1, "loop": loop,
            "has_gpx_elevation": True, "points": pts}


class Clock:
    def __init__(self, t=NOW):
        self.t = t

    def __call__(self):
        return self.t


ME = RiderProfile(id="u-me", name="Ann", weight_kg=70, ftp_w=245, country="AU")   # 3.5 W/kg: B


def controller(tmp_path, client):
    (tmp_path / "routes").mkdir(parents=True, exist_ok=True)
    return RaceController(client, tmp_path / "race_tokens.json", lambda: ME, routes=RouteStore(tmp_path / "routes"))


@pytest.mark.parametrize("fmt", ["road", "tt"])
def test_in_process_race_against_bots_to_the_results(tmp_path, fmt):
    """Create, sign up, join, the waiting room, the gun, racing bots, our finish, results."""
    async def go():
        clock = Clock()
        hub = RaceHub(tmp_path / "race", JsonProfileStore(tmp_path / "profiles.json"), clock=clock)
        hub.profiles.save(RiderProfile(id="club-bot", name="Club Bot", weight_kg=68, ftp_w=250, is_bot=True))
        ctl = controller(tmp_path, LocalRaceClient(hub))
        got_results = []
        ctl.on_results = lambda eid, res: got_results.append((eid, res))
        ev = (await ctl.create_event({"name": "Lunch race", "route_id": "e2e0abcd01", "format": fmt,
                                      "start_in_s": 120, "bots_per_category": 3, "tt_interval_s": 10,
                                      "bot_difficulty": "easy"}, road()))["event"]
        eid = ev["id"]
        assert (await ctl.signup(eid))["entry"]["category"] == "B"
        clock.t += 60                                              # the waiting room is open
        await hub.run_once()
        j = await ctl.join(eid)
        # we have no route e2e0abcd01 here: the race's road is kept as a separate race copy
        copy = ctl.routes.get(j["route_id"])
        assert j["route_id"] != "e2e0abcd01" and copy["name"] == "E2E road (race copy)"
        assert route_fingerprint(copy) == ev["route_hash"] == route_fingerprint(road())
        await hub.run_once()
        v = ctl.view(0.0)
        ids = [r["id"] for r in v["riders"]]
        assert v["phase"] == "waiting" and len(ids) == 13 and "u-me" in ids and "club-bot" in ids
        assert all(r["state"] == "waiting" for r in v["riders"])
        # the preview engine gives our start before the gun, also in a time trial
        start = ctl.feed.start_offset_s
        assert start is not None and ctl.my_start_local() == ev["start_at"] + start
        if fmt == "tt":
            offsets = sorted(f["start_offset_s"] for f in ctl.feed.field.values())
            assert offsets[-1] >= 10 * 12 * 0.9                     # staggered, 10 s apart
        # race: we ride a steady 10 m/s from our start; bots ride on the hub
        clock.t = ev["start_at"]
        me_d, steps = 0.0, 0
        while not got_results and steps < 4000:
            clock.t += 0.5
            steps += 1
            await hub.run_once()
            t = clock.t - ev["start_at"] - start
            if t >= 0 and me_d < ev["distance_m"]:
                me_d = min(ev["distance_m"], me_d + 5.0)
                hub.rider_state(eid, "u-me", {"state": "finished" if me_d >= ev["distance_m"] else "riding",
                                              "distance": me_d, "speed_kmh": 36.0, "power": 250, "elapsed": t})
            if steps == 300:
                v = ctl.view(me_d)
                racing = [r for r in v["riders"] if r["state"] == "racing"]
                assert racing and all(r["color"].startswith("#") for r in v["riders"])
                assert [r["pos"] for r in v["riders"]] == list(range(1, 14))
                ctl.set_follow(racing[0]["id"])
                assert ctl.view(me_d)["follow"] == racing[0]["id"]
                assert ctl.draft_gaps(me_d) == [] or fmt == "road"
        assert got_results and got_results[0][0] == eid
        res = got_results[0][1]
        assert res["route_hash"] == ev["route_hash"]                # the road the times were ridden on
        assert len(res["overall"]) == 13 and not res["provisional"]
        mine = next(r for r in res["overall"] if r["id"] == "u-me")
        assert mine["state"] == "finished" and 190 < mine["time_s"] < 215
        assert ctl.summary_block(res)["pos"] == mine["pos"]
        assert (await ctl.results(eid))["event_id"] == eid
        if fmt == "tt":
            assert res["points"] == {} and all(r["points"] == 0 for r in res["overall"])
        assert hub.get_event(eid)["phase"] == "finished"
        await ctl.close()
        await hub.close()
    asyncio.run(go())


def test_remote_race_server_with_the_real_engine(tmp_path):
    """openride's RemoteRaceClient against a real race server app (real time, short)."""
    async def go():
        hub = RaceHub(tmp_path / "srv", JsonProfileStore(tmp_path / "srv-profiles.json"), create_key="k3y")
        srv = TestClient(TestServer(hub.app()))
        await srv.start_server()
        ctl = controller(tmp_path, RemoteRaceClient(str(srv.make_url("")).rstrip("/"), "k3y"))
        try:
            ev = (await ctl.create_event({"name": "Remote", "route_id": "e2e0abcd01", "start_in_s": 2,
                                          "bots_per_category": 5}, road()))["event"]
            await ctl.signup(ev["id"])
            await ctl.join(ev["id"])
            ticks = []
            for _ in range(100):
                await asyncio.sleep(0.1)
                tk = ctl.feed.tick if ctl.feed else None
                if tk and tk["phase"] == "racing" and tk["t"] > 2:
                    ticks.append(tk)
                    break
                if tk is not None and ctl.my_start_local() and time.time() >= ctl.my_start_local():
                    ctl.feed_session({"state": "riding", "distance": 3.0, "speed_kmh": 20, "power": 200, "elapsed": 1})
            assert ticks, "no racing tick from the race server"
            rows = ticks[-1]["riders"]
            assert len(rows) == 21 and any(r["is_bot"] if "is_bot" in r else r["id"].startswith("bot-") for r in rows)
            assert any(r["distance"] > 0 for r in rows if r["id"].startswith("bot-"))
            assert ctl.feed.status == "connected" and abs(ctl.feed.offset) < 1.0
            v = ctl.view(3.0)
            me = ctl.rider_id()             # the race server's id for us, not the profile's
            assert me.startswith("rk-") and v["phase"] == "racing" and len(v["riders"]) == 21 and v["me"] == me
            live = await ctl.live(ev["id"])
            assert live["phase"] == "racing" and len(live["riders"]) == 21
            await ctl.say("nice_pull")                             # a preset message, back to everyone
            for _ in range(50):
                if ctl.view(3.0)["messages"]:
                    break
                await asyncio.sleep(0.05)
            msg = ctl.view(3.0)["messages"][0]
            assert msg["rider_id"] == me and msg["text"] == "Nice pull!" and msg["name"] == "Ann"
            with pytest.raises(RaceError):
                await ctl.say("free text")
            # a private ride: unlisted, joined by its invite code by another openride
            priv = await ctl.create_event({"name": "Ride with friends", "route_id": "e2e0abcd01", "start_in_s": 600,
                                           "visibility": "private"})
            code = priv["invite_code"]
            assert priv["event"]["id"] not in [e["id"] for e in (await ctl.client.list_events())["events"]]
            mine = next(e for e in (await ctl.list_events())["events"] if e["id"] == priv["event"]["id"])
            assert mine["visibility"] == "private" and mine["me"]["admin"] and mine["me"]["invite"] == code
            friend = controller(tmp_path / "friend", RemoteRaceClient(str(srv.make_url("")).rstrip("/")))
            found = await friend.find_invite(code.lower())
            assert found["event"]["id"] == priv["event"]["id"]
            with pytest.raises(RaceError) as e:
                await friend.signup(priv["event"]["id"])
            assert e.value.status == 403
            await friend.signup(priv["event"]["id"], invite=code)
            assert friend.rider_id() not in ("", me)
            await friend.close()
            await ctl.leave()                                      # racing: withdraws (DNF)
            for _ in range(20):
                row = next(r for r in hub.live(ev["id"])["riders"] if r["id"] == me)
                if row["state"] == "dnf":
                    break
                await asyncio.sleep(0.1)
            assert row["state"] == "dnf"
        finally:
            await ctl.close()
            await srv.close()
    asyncio.run(go())


def test_local_openride_with_its_in_process_hub(tmp_path, monkeypatch):
    """/api/race/* of the local server against the real in-process RaceHub: the waiting room
    of a race with bots reaches the browser in the ride snapshot."""
    monkeypatch.setenv("OPENRIDE_HOME", str(tmp_path))

    async def go():
        from openride import config
        RouteStore(config.routes_dir()).save(road())
        c = TestClient(TestServer(server.make_app(sim=True)))
        await c.start_server()
        try:
            core = c.server.app[server.CORE]
            st = await (await c.get("/api/race")).json()
            assert st["local"] and st["status"] == "ok" and isinstance(core.race_hub, RaceHub)
            r = await c.post("/api/race/events", json={"name": "Bots", "route_id": "e2e0abcd01", "start_in_s": 300,
                                                       "bots_per_category": 4, "format": "tt"})
            assert r.status == 201
            eid = (await r.json())["event"]["id"]
            assert (await c.post(f"/api/race/events/{eid}/signup", json={})).status == 200
            ws = await c.ws_connect("/ws")
            assert (await c.post(f"/api/race/events/{eid}/join")).status == 200
            seen = None
            for _ in range(80):
                m = json.loads((await ws.receive(timeout=5)).data)
                if m["type"] == "state" and m.get("race") and len(m["race"]["riders"]) == 17:
                    seen = m
                    break
            assert seen, "the waiting room's field never reached the browser"
            race = seen["race"]
            assert race["phase"] == "waiting" and seen["state"] == "ready"
            assert 300 < race["countdown_s"] <= 300 + 30 * 17 + 60     # our TT slot (30 s apart), known before the gun
            assert {r["category"] for r in race["riders"]} == {"A", "B", "C", "D"}
            await ws.close()
            assert (await c.post("/api/race/leave")).status == 200
            # a new profile_store setting reaches the in-process hub (the database plug-in point)
            core.settings.profile_store = f"json:{tmp_path / 'club.json'}"
            assert (await c.get("/api/race")).status == 200
            assert core.race_hub.profiles.path == tmp_path / "club.json"
        finally:
            await c.close()
    asyncio.run(go())


def test_time_trial_slot_follows_later_signups(tmp_path):
    """Our TT start moves when someone signs up in an earlier category: the client must
    take it from the latest field, not the welcome it got when it joined."""
    async def go():
        clock = Clock()
        hub = RaceHub(tmp_path / "race", JsonProfileStore(tmp_path / "profiles.json"), clock=clock)
        ctl = controller(tmp_path, LocalRaceClient(hub))
        cats = [{"id": "A", "name": "A", "min_wkg": 4.0, "bots": 3}, {"id": "B", "name": "B", "max_wkg": 4.0, "bots": 3}]
        ev = (await ctl.create_event({"name": "TT", "route_id": "e2e0abcd01", "start_in_s": 120, "format": "tt",
                                      "tt_interval_s": 30, "categories": cats}, road()))["event"]
        eid = ev["id"]
        assert (await ctl.signup(eid))["entry"]["category"] == "B"
        clock.t += 60
        await hub.run_once()
        await ctl.join(eid)
        await hub.run_once()
        before = ctl._my_offset()
        assert before == ctl.feed.start_offset_s == 90.0          # after A's three bots
        strong = RiderProfile(id="u-strong", name="Bea", weight_kg=60, ftp_w=300)
        hub.signup(eid, strong.to_dict(), "A", trusted=True)      # A gets one more starter
        await hub.run_once()
        assert ctl.feed.field["u-me"]["start_offset_s"] == 120.0
        assert ctl._my_offset() == 120.0 and ctl.my_start_local() == ev["start_at"] + 120.0 - ctl.feed.offset
        clock.t = ev["start_at"] + 1
        await hub.run_once()
        assert ctl._my_offset() == 120.0 == hub._live[eid].engine.start_offset("u-me")
        await ctl.close()
        await hub.close()
    asyncio.run(go())
