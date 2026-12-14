"""Same road for everyone (docs/racing.md): route fingerprints on the race server, race
copies on joining, the hello check, old events, and group rides."""
import asyncio
import json

import pytest
from aiohttp import WSMsgType
from aiohttp.test_utils import TestClient, TestServer

import openride.server as server
from openride import group as groups
from openride.race import protocol as P
from openride.race.client import LocalRaceClient, RaceController, RaceError, RemoteRaceClient, clean_results
from openride.race.hub import ROUTE_MISMATCH, RaceHub
from openride.race.profiles import JsonProfileStore, RiderProfile
from openride.route import RouteStore, copy_ids, route_fingerprint

NOW = 1_800_000_000.0
ME = RiderProfile(id="u-me", name="Ann", weight_kg=70, ftp_w=245)


def road(rid="feed0001", climb=0.0, name="Hill road", n=201):
    pts = [[-37.0 + i * 0.00009, 146.0, round(100.0 + i * climb, 2), i * 10.0] for i in range(n)]
    return {"id": rid, "name": name, "distance_m": pts[-1][3], "ascent_m": climb * n, "loop": False,
            "has_gpx_elevation": True, "points": pts, "ele_dem": None}


class Clock:
    def __init__(self, t=NOW):
        self.t = t

    def __call__(self):
        return self.t


def setup(tmp_path, local=None):
    """An in-process hub (as the server's own openride) and a controller whose local
    routes are ``local``."""
    hub = RaceHub(tmp_path / "race", JsonProfileStore(tmp_path / "profiles.json"), clock=Clock())
    store = RouteStore(tmp_path / "routes")
    (tmp_path / "routes").mkdir(exist_ok=True)
    for r in local or []:
        store.save(r)
    ctl = RaceController(LocalRaceClient(hub), tmp_path / "tokens.json", lambda: ME, routes=store)
    return hub, ctl, store


async def make_event(ctl, route, **kw):
    ev = (await ctl.create_event({"name": "Race", "route_id": route["id"], "start_in_s": 3600,
                                  "bots_per_category": 0, **kw}, route))["event"]
    await ctl.signup(ev["id"])
    return ev


def test_event_and_results_carry_the_route_hash(tmp_path):
    async def go():
        hub, ctl, _ = setup(tmp_path)
        ev = await make_event(ctl, road(climb=0.5))
        assert ev["route_hash"] == route_fingerprint(road(climb=0.5))
        assert hub.get_event(ev["id"])["event"]["route_hash"] == ev["route_hash"]
        # stored by fingerprint (not by id), served by id + hash
        assert hub.route_blobs.get(ev["route_hash"])["points"] == road(climb=0.5)["points"]
        assert not (tmp_path / "race" / "routes" / "feed0001.json").exists()
        assert hub.get_route("feed0001", ev["route_hash"])["id"] == "feed0001"
        with pytest.raises(RaceError):
            hub.get_route("feed0002", ev["route_hash"])          # the hash is not that id's
        # results say which road they were ridden on, and survive the client's cleaning
        assert clean_results({"route_hash": ev["route_hash"]})["route_hash"] == ev["route_hash"]
        assert clean_results({"route_hash": "sha256:nope"})["route_hash"] == ""
        await ctl.close()
    asyncio.run(go())


def test_own_identical_route_is_ridden(tmp_path):
    async def go():
        hub, ctl, store = setup(tmp_path, [road(climb=0.5, name="Mine")])
        ev = await make_event(ctl, road(climb=0.5))
        j = await ctl.join(ev["id"])
        assert j["route_id"] == "feed0001" and len(list(store.dir.glob("*.json"))) == 1
        assert ctl.joined["route_id"] == "feed0001"
        await ctl.close()
    asyncio.run(go())


@pytest.mark.parametrize("local", ["missing", "stale", "edited"])
def test_race_copy_downloaded_and_used(tmp_path, local):
    """No local route, an older version (other elevations) or a hand-edited one (one point
    moved): the race server's road is copied beside it and ridden; ours is untouched."""
    race = road(climb=0.5)
    mine = {"missing": None, "stale": road(climb=0.3, name="Mine"),
            "edited": {**road(climb=0.5, name="Mine"), "points": [list(p) for p in race["points"]]}}[local]
    if local == "edited":
        mine["points"][100][2] += 3.0
    async def go():
        hub, ctl, store = setup(tmp_path, [mine] if mine else [])
        ev = await make_event(ctl, race)
        j = await ctl.join(ev["id"])
        assert j["route_id"] == copy_ids(ev["route_hash"])[0]
        copy = store.get(j["route_id"])
        assert copy["name"] == "Hill road (race copy)" and route_fingerprint(copy) == ev["route_hash"]
        assert copy["copy_of"] == {"id": "feed0001", "route_hash": ev["route_hash"], "kind": "race copy"}
        if mine:
            assert store.get("feed0001")["points"] == mine["points"]          # never overwritten
        assert ctl.feed.status == "connected"            # the hub accepted our road
        # joining again (or another race on that road) reuses the copy
        await ctl.leave(withdraw=False)
        assert (await ctl.join(ev["id"]))["route_id"] == j["route_id"]
        assert len(list(store.dir.glob("*.json"))) == (2 if mine else 1)
        await ctl.close()
    asyncio.run(go())


def test_tampered_server_route_is_refused(tmp_path):
    async def go():
        hub, ctl, store = setup(tmp_path)
        ev = await make_event(ctl, road(climb=0.5))
        real = hub.get_route

        def tampered(rid, route_hash=None):
            d = json.loads(json.dumps(real(rid, route_hash)))
            d["points"][50][2] -= 20          # a flatter climb
            return d
        hub.get_route = tampered
        with pytest.raises(RaceError) as e:
            await ctl.join(ev["id"])
        assert e.value.status == 502 and "fingerprint" in e.value.message
        assert ctl.joined is None and list(store.dir.glob("*.json")) == []
        # damaged on the server's disk: never served as the race's road
        hub.get_route = real
        p = hub.route_blobs._path(ev["route_hash"])
        d = json.loads(p.read_text(encoding="utf-8"))
        d["points"][3][2] = 999.0
        p.write_text(json.dumps(d), encoding="utf-8")
        with pytest.raises(RaceError) as e:
            await ctl.join(ev["id"])
        assert e.value.status == 404
        await ctl.close()
    asyncio.run(go())


def test_different_routes_with_one_id_never_mixed(tmp_path):
    """Two creators, two different roads, the same route id: each event keeps its own."""
    async def go():
        hub, ctl, store = setup(tmp_path)
        a = await make_event(ctl, road(climb=0.5, name="A"))
        b = await make_event(ctl, road(climb=1.5, name="B"))
        assert a["route_hash"] != b["route_hash"]
        assert hub.get_route("feed0001", a["route_hash"])["name"] == "A"
        assert hub.get_route("feed0001", b["route_hash"])["name"] == "B"
        assert route_fingerprint(hub._event_route(hub._event(a["id"]))) == a["route_hash"]
        assert route_fingerprint(hub._event_route(hub._event(b["id"]))) == b["route_hash"]
        ja = await ctl.join(a["id"])
        jb = await ctl.join(b["id"])
        assert ja["route_id"] != jb["route_id"]
        assert route_fingerprint(store.get(ja["route_id"])) == a["route_hash"]
        assert route_fingerprint(store.get(jb["route_id"])) == b["route_hash"]
        await ctl.close()
    asyncio.run(go())


def test_hello_with_another_road_is_refused(tmp_path):
    async def go():
        hub, ctl, _ = setup(tmp_path)
        ev = await make_event(ctl, road(climb=0.5))
        t = ctl.tokens(ev["id"])
        rid, eid, other = t["rider_id"] if t.get("rider_id") else ME.id, ev["id"], route_fingerprint(road(climb=2))
        got = []
        with pytest.raises(RaceError) as e:
            hub.subscribe(eid, got.append, rid, t["entry"], route_hash=other)
        assert e.value.status == 412 and e.value.message == ROUTE_MISMATCH
        hub.subscribe(eid, got.append, rid, t["entry"], route_hash=ev["route_hash"])    # the right road
        hub.subscribe(eid, got.append, rid, t["entry"])                                 # an older openride
        hub.subscribe(eid, got.append, None, None, route_hash=other)                    # spectators: exempt

        c = TestClient(TestServer(hub.app()))
        await c.start_server()
        try:
            hello = {"type": "hello", "event_id": eid, "role": "rider", "rider_id": rid, "token": t["entry"],
                     "proto": P.PROTO, "route_hash": other}
            ws = await c.ws_connect("/api/race/ws")
            await ws.send_json(hello)
            msgs = [json.loads(m.data) for m in [m async for m in ws] if m.type == WSMsgType.TEXT]
            assert ws.close_code == P.WS_ROUTE_MISMATCH == 4412
            assert msgs == [{"type": "error", "message": ROUTE_MISMATCH}]
            ws = await c.ws_connect("/api/race/ws")
            await ws.send_json({**hello, "route_hash": "sha256:short"})               # malformed: a bad hello
            [m async for m in ws]
            assert ws.close_code == P.WS_BAD_HELLO
            ws = await c.ws_connect("/api/race/ws")
            await ws.send_json({**hello, "route_hash": ev["route_hash"]})
            assert (await ws.receive_json(timeout=5))["type"] == "welcome"
            await ws.close()
        finally:
            await c.close()
        await ctl.close()
    asyncio.run(go())


def test_remote_join_refuses_a_feed_on_another_road(tmp_path):
    """A rider whose openride rides another road is closed with WS_ROUTE_MISMATCH and the
    view says why; re-joining downloads the race's road."""
    async def go():
        hub = RaceHub(tmp_path / "srv", JsonProfileStore(tmp_path / "p.json"), create_key="k3y")
        srv = TestClient(TestServer(hub.app()))
        await srv.start_server()
        (tmp_path / "routes").mkdir()
        store = RouteStore(tmp_path / "routes")
        ctl = RaceController(RemoteRaceClient(str(srv.make_url("")).rstrip("/"), "k3y"), tmp_path / "t.json",
                             lambda: ME, routes=store)
        try:
            race = road(climb=0.5)
            ev = (await ctl.create_event({"name": "Ride", "route_id": race["id"], "start_in_s": 3600}, race))["event"]
            await ctl.signup(ev["id"])
            store.save(race)
            j = await ctl.join(ev["id"])
            assert j["route_id"] == "feed0001" and ctl.feed.route_hash == ev["route_hash"]
            for _ in range(50):
                if ctl.feed.status == "connected":
                    break
                await asyncio.sleep(0.05)
            assert ctl.feed.status == "connected"
            # the organiser changes the road before the start: we are told and dropped
            new = road(climb=1.0)
            out = await ctl.update_event(ev["id"], {"route_id": new["id"]}, new)
            assert out["event"]["route_hash"] == route_fingerprint(new) != ev["route_hash"]
            for _ in range(50):
                if ctl.feed.status == "closed":
                    break
                await asyncio.sleep(0.05)
            v = ctl.view(0.0)
            assert v["status"] == "closed" and v["error"] == ROUTE_MISMATCH
            store.save(race)                  # our own route is still the old road
            j = await ctl.join(ev["id"])          # re-join: the new road, as a race copy
            assert j["route_id"] == copy_ids(route_fingerprint(new))[0]
            assert store.get("feed0001")["points"] == race["points"]
        finally:
            await ctl.close()
            await srv.close()
    asyncio.run(go())


def test_old_events_without_a_hash_still_work(tmp_path):
    async def go():
        hub, ctl, store = setup(tmp_path)
        old = road(climb=0.5, rid="01d0001d")
        hub.routes.save(old)                          # how servers stored routes before: by id
        ev = await make_event(ctl, old)
        e = hub._event(ev["id"])
        e.route_hash = ""                             # an event from before fingerprints
        hub.store.update(e)
        hub._pending[e.id] = e
        assert hub.get_event(e.id)["event"]["route_hash"] == ""
        assert hub._route(e).length == old["points"][-1][3]           # the engine still gets its road
        j = await ctl.join(e.id)                      # copied by id when missing, as before
        assert j["route_id"] == "01d0001d" and store.get("01d0001d")["points"] == old["points"]
        # an edit (no new route) keeps the old event unchecked; any hello is accepted
        hub.update_event(e.id, {"name": "Renamed"}, ctl.tokens(e.id)["admin"])
        assert hub._event(e.id).route_hash == ""
        t = ctl.tokens(e.id)
        hub.subscribe(e.id, lambda m: None, t.get("rider_id") or ME.id, t["entry"],
                      route_hash=route_fingerprint(road(climb=3)))
        await ctl.close()
    asyncio.run(go())


def test_patch_with_a_new_road_before_the_start(tmp_path):
    async def go():
        hub, ctl, _ = setup(tmp_path)
        ev = await make_event(ctl, road(climb=0.5))
        tok = ctl.tokens(ev["id"])["admin"]
        same = hub.update_event(ev["id"], {"name": "Same road"}, tok)["event"]
        assert same["route_hash"] == ev["route_hash"]
        edited = road(climb=0.7)                          # the organiser's route, edited since
        changed = hub.update_event(ev["id"], {"route_id": edited["id"]}, tok, route=edited)["event"]
        assert changed["route_hash"] == route_fingerprint(edited)
        assert hub.get_route(edited["id"], changed["route_hash"])["points"] == edited["points"]
        assert hub.get_route(edited["id"], ev["route_hash"])["points"] == road(climb=0.5)["points"]  # kept
        with pytest.raises(RaceError):
            hub.update_event(ev["id"], {"route_id": edited["id"]}, tok, route={"id": edited["id"], "points": []})
        assert hub._event(ev["id"]).route_hash == changed["route_hash"]
        await ctl.close()
    asyncio.run(go())


# ------------------------------------------------------------------ group rides --
def test_group_ride_route_copy(tmp_path, monkeypatch):
    """The host's rider carries its route's fingerprint; a joiner with a different route of
    that id gets a verified group copy and is seen as riding with the host."""
    monkeypatch.setattr(server.config, "home", lambda: tmp_path)
    host = road(climb=0.5)
    me_core = server.App.__new__(server.App)
    (tmp_path / "routes").mkdir()
    me_core.routes = RouteStore(tmp_path / "routes")
    me_core.routes.save(road(climb=0.2, name="Mine"))           # same id, another road

    class Link:
        def __init__(self, data):
            self.data = data

        async def fetch_route(self, rid, route_hash=None):
            return json.loads(json.dumps(self.data))
    me_core.link = Link(host)

    async def go():
        fp = route_fingerprint(host)
        meta = await me_core.copy_group_route(host["id"], fp)
        assert meta["id"] == copy_ids(fp)[0] and meta["name"] == "Hill road (group copy)"
        assert route_fingerprint(me_core.routes.get(meta["id"])) == fp
        assert me_core.routes.get(host["id"])["name"] == "Mine"
        assert (await me_core.copy_group_route(host["id"], fp))["id"] == meta["id"]       # reused
        bad = {**host, "points": [list(p) for p in host["points"]]}
        bad["points"][7][2] += 10
        me_core.link = Link(bad)
        with pytest.raises(ValueError):
            await me_core.copy_group_route(host["id"], route_fingerprint(road(climb=0.9)))
        # no fingerprint (an older host): our own route of that id, as before
        assert (await me_core.copy_group_route(host["id"], None))["id"] == host["id"]
    asyncio.run(go())

    # the rider list carries the fingerprint; "same road" is by fingerprint when both have one
    r = groups.clean({"id": "x1", "route_id": "feed0001", "route_hash": route_fingerprint(host)})
    assert r["route_hash"] == route_fingerprint(host)
    assert groups.clean({"id": "x1", "route_hash": "sha256:bad"})["route_hash"] is None
    assert groups.same_route({"route_id": "aa1111", "route_hash": "sha256:" + "1" * 64},
                             {"route_id": "bb2222", "route_hash": "sha256:" + "1" * 64})
    assert not groups.same_route({"route_id": "aa1111", "route_hash": "sha256:" + "1" * 64},
                                 {"route_id": "aa1111", "route_hash": "sha256:" + "2" * 64})
    assert groups.same_route({"route_id": "aa1111", "route_hash": None}, {"route_id": "aa1111"})


def test_unused_stored_routes_are_swept(tmp_path):
    import os
    from openride.race import hub as H

    async def go():
        hub, ctl, _ = setup(tmp_path)
        ev = await make_event(ctl, road(climb=0.5))
        tok = ctl.tokens(ev["id"])["admin"]
        new = hub.update_event(ev["id"], {"route_id": "feed0001"}, tok, route=road(climb=0.7))["event"]
        orphan = hub.route_blobs.put(road("feed0002", climb=0.9))       # no event uses it
        old = hub.clock() - 31 * 86400
        for p in hub.route_blobs.dir.glob("*.json"):
            os.utime(p, (old, old))
        assert ev["route_hash"] != new["route_hash"]
        # the replaced road and the orphan go; the event's road stays
        assert sorted(hub.sweep_routes()) == sorted([ev["route_hash"], orphan])
        assert hub.route_blobs.get(new["route_hash"])["id"] == "feed0001"
        # a fresh unused file is kept (it may be an event being created) ...
        fresh = hub.route_blobs.put(road("feed0003", climb=0.2))
        os.utime(hub.route_blobs._path(fresh), (hub.clock() - 86400, hub.clock() - 86400))
        assert hub.sweep_routes() == []
        # ... and with route_keep_days 0 nothing is swept
        hub.policy.route_keep_days = 0
        os.utime(hub.route_blobs._path(fresh), (old, old))
        assert hub.sweep_routes() == []
        # a finished or cancelled event's road is still used (its results)
        hub.policy.route_keep_days = 30
        hub.cancel_event(ev["id"], tok)
        assert hub.sweep_routes() == [fresh]
        assert hub.route_blobs.get(new["route_hash"])
        # the scheduler sweeps by itself, once an hour
        hub._next_sweep = 0.0
        orphan = hub.route_blobs.put(road("feed0004", climb=0.3))
        os.utime(hub.route_blobs._path(orphan), (old, old))
        await hub.run_once()
        assert not hub.route_blobs._path(orphan).exists()
        assert hub._next_sweep == hub.clock() + H.ROUTE_SWEEP_EVERY_S
        await ctl.close()
    asyncio.run(go())


def test_remove_copies_keeps_own_routes_and_upcoming_races(tmp_path, monkeypatch):
    """Copies are marked in the route list; "Remove copies" deletes them, never the rider's
    own routes, nor the road of a joined race still to come, nor the route being ridden."""
    from openride.race.client import RACE_COPY_KEEP_S, needed_route_hashes
    from openride.route import copy_kind, remove_copies, save_copy
    mine = road(climb=0.3, name="Mine")

    async def go():
        hub, ctl, store = setup(tmp_path, [mine])
        ev = await make_event(ctl, road(climb=0.5))
        race_copy = (await ctl.join(ev["id"]))["route_id"]
        await ctl.leave(withdraw=False)
        t = ctl.tokens(ev["id"])
        assert t["route_hash"] == ev["route_hash"] and t["start_at"] == ev["start_at"]
        group = save_copy(store, road(climb=0.9), route_fingerprint(road(climb=0.9)), "group copy")
        old = {**road("feed0002", climb=0.7, name="Hill road (race copy)"),
               "copy_of": {"id": "feed0002", "route_hash": route_fingerprint(road("feed0002", climb=0.7))}}
        store.save(old)                                      # a copy from before "kind"
        kinds = {r["id"]: r["copy"] for r in store.list()}
        assert kinds == {"feed0001": "", race_copy: "race copy", group["id"]: "group copy", "feed0002": "race copy"}
        assert copy_kind(mine) == ""
        # the joined race is still to come: its copy stays
        keep = needed_route_hashes(tmp_path / "tokens.json", now=ev["start_at"] - 60)
        assert keep == {ev["route_hash"]}
        assert sorted(remove_copies(store, keep)) == sorted([group["id"], "feed0002"])
        assert {r["id"] for r in store.list()} == {"feed0001", race_copy}
        # long after the race (or withdrawn): it goes too; a route being ridden never does
        assert needed_route_hashes(tmp_path / "tokens.json", now=ev["start_at"] + RACE_COPY_KEEP_S + 1) == set()
        assert remove_copies(store, set(), {race_copy}) == []
        await ctl.withdraw(ev["id"])
        assert needed_route_hashes(tmp_path / "tokens.json", now=ev["start_at"] - 60) == set()
        assert remove_copies(store, set()) == [race_copy]
        assert [r["id"] for r in store.list()] == ["feed0001"]
        await ctl.close()
    asyncio.run(go())

    # the endpoint: the same, with the race tokens in openride's home
    monkeypatch.setattr(server.config, "home", lambda: tmp_path)
    core = server.App.__new__(server.App)
    core.routes = RouteStore(tmp_path / "routes")
    core.session, core.race_ctl = None, None
    save_copy(core.routes, road(climb=0.4), route_fingerprint(road(climb=0.4)), "group copy")

    async def call():
        res = await core.remove_route_copies(None)
        return json.loads(res.body)
    assert len(asyncio.run(call())["removed"]) == 1
    assert [r["id"] for r in core.routes.list()] == ["feed0001"]


def test_routes_tab_groups_copies_with_a_remove_button():
    from pathlib import Path
    js = (Path(server.__file__).parent / "web" / "app.js").read_text(encoding="utf-8")
    assert "r.copy ? COPIES" in js and "btn-remove-copies" in js and "/api/routes/remove-copies" in js


def test_hello_without_a_route_hash_logs_the_version_or_is_refused(tmp_path, caplog):
    """Older openrides send no route_hash: let in, with their version in the log line (so an
    operator sees when it is safe to require it); --require-route-hash refuses them."""
    async def go():
        hub, ctl, _ = setup(tmp_path)
        ev = await make_event(ctl, road(climb=0.5))
        t = ctl.tokens(ev["id"])
        rid = t.get("rider_id") or ME.id
        c = TestClient(TestServer(hub.app()))
        await c.start_server()
        hello = {"type": "hello", "event_id": ev["id"], "role": "rider", "rider_id": rid, "token": t["entry"],
                 "proto": P.PROTO}
        try:
            with caplog.at_level("INFO", logger="openride.race.hub"):
                for extra in ({"client": "0.0.9"}, {}):
                    ws = await c.ws_connect("/api/race/ws")
                    await ws.send_json({**hello, **extra})
                    assert (await ws.receive_json(timeout=5))["type"] == "welcome"
                    await ws.close()
            assert "no route_hash in the hello, openride 0.0.9" in caplog.text
            assert "openride unknown: sent no version" in caplog.text
            hub.require_route_hash = True
            ws = await c.ws_connect("/api/race/ws")
            await ws.send_json({**hello, "client": "0.0.9"})
            msgs = [json.loads(m.data) for m in [m async for m in ws] if m.type == WSMsgType.TEXT]
            assert ws.close_code == P.WS_ROUTE_MISMATCH and "newer openride" in msgs[0]["message"]
            ws = await c.ws_connect("/api/race/ws")                  # with the hash: fine
            await ws.send_json({**hello, "route_hash": ev["route_hash"]})
            assert (await ws.receive_json(timeout=5))["type"] == "welcome"
            await ws.close()
        finally:
            await c.close()
        await ctl.close()
    asyncio.run(go())
    assert P.clean_hello({"type": "hello", "event_id": "abcdef123456", "role": "spectator", "client": "x y"})["client"] == ""
