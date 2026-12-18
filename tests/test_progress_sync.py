"""Progress sync uses a real local app and a loopback accounts server."""
import asyncio
from datetime import date, timedelta
import json
import time

from aiohttp.test_utils import TestClient, TestServer

from simbici import account, config, motivation, progress_sync, server, training
from simbici.accounts.progress import records
from test_accounts import GOOD, run
from test_accounts_apps import CB, bearer
from test_online_activities import code, grant, ride
from test_ride_uploads import ENDPOINT

API = "/api/progress"


def archive():
    return dict(earned={}, rides=[], goals={}, ftp=[])


def test_permissions_private_archive_and_retention(tmp_path):
    async def test(e):
        await e.register()
        await e.login()
        basic = await grant(e)
        assert (await e.c.post(API, headers=bearer(basic["activity_token"]), json=archive())).status == 403
        acc = await grant(e, progress=True)
        assert (await e.c.post(API, headers=bearer(acc["token"]), json=archive())).status == 401
        h = bearer(acc["activity_token"])
        assert (await e.c.post(API, headers=h, json={"rides": [{}]})).status == 400
        doc = ride(e)
        r = training.ride_record(doc["summary"]["id"], doc)
        r.update(name="<script>wrong()</script>", lat=1, samples=[1], finish_m=r["distance_m"])
        data = dict(archive(), rides=[r])
        for _ in range(2):
            result = await e.c.post(API, headers=h, json=data)
            assert result.status == 200
            saved = await result.json()
            assert len(saved["rides"]) == 1
            assert "samples" not in saved["rides"][0] and "lat" not in saved["rides"][0]
        page = await (await e.c.get("/account/achievements")).text()
        assert page.count('<article class="award ') == len(motivation.ACHIEVEMENTS)
        assert "First pedal strokes" in page and "Badge" in page
        assert "<script>wrong" not in page and "&lt;script&gt;" in page
        assert "First pedal strokes" in await (await e.c.get("/account")).text()
        export = await (await e.post("/account/export", current=GOOD)).json()
        assert export["progress"] == saved
        other = await e.browser()
        assert (await other.get("/account/achievements", allow_redirects=False)).status != 200
        e.clock.t += 40 * 86400
        assert (await (await e.c.post(API, headers=h, json=archive())).json())["rides"] == saved["rides"]
        assert e.acc.store.delete_user(e.user()["id"])
        assert e.count("rider_progress") == 0
    run(test, tmp_path)


def test_merge_goals_records_and_earned_dates():
    today = date.today()
    day = today.isoformat()
    goals = dict(week={"rides": 2}, month={"rides": 3}, since=day)
    a = dict(id="one", route_id="hill", date=day, curve=[250]*len(training.CURVE_DURATIONS),
             finish_m=1000, distance_m=1000, avg_power=220, elapsed_s=200)
    b = dict(a, id="two", elapsed_s=210, avg_power=230)
    first = progress_sync.merge(None, dict(archive(), goals=goals, rides=[a]), today)
    early = (today - timedelta(days=60)).isoformat()
    second = progress_sync.merge(first, dict(archive(), rides=[b, dict(b, id="short", distance_m=5)],
                                             earned={"first-ride": dict(date=early, ride="old")}), today)
    assert second["goals"] == goals
    assert second["earned"]["first-ride"]["date"] == early
    assert second["best"] == 1 and "goal-week" in second["earned"]
    fast, power = list(records(second["rides"]))[0]
    assert (fast["id"], power["id"]) == ("one", "two")
    cleared = progress_sync.merge(second, dict(archive(), base=goals), today)
    assert not cleared["goals"]["week"]
    assert progress_sync.merge(cleared, dict(archive(), base=goals, goals=goals), today)["goals"] == cleared["goals"]


async def wait(c, status):
    for _ in range(120):
        data = await (await c.get(ENDPOINT)).json()
        if data.get("progress_status") == status:
            return
        await asyncio.sleep(.025)
    raise AssertionError(data)


def test_offline_restart_and_new_computer(tmp_path, monkeypatch):
    async def test(e):
        e.clock.t = int(time.time())
        await e.register()
        await e.login()
        url = str(e.c.make_url("")).rstrip("/")
        for pc in ("one", "two"):
            monkeypatch.setenv("SIMBICI_HOME", str(tmp_path / pc))
            config.Settings(accounts_url=url).save()
            await account.exchange(url, await code(e, progress=True), CB)
            if pc == "one":
                doc = ride(e)
                (config.activities_dir() / (doc["summary"]["id"] + ".json")).write_text(json.dumps(doc), encoding="utf-8")
                m = motivation.Motivation()
                m.set_goals({"week": {"rides": 1}}, date.today())
                m.save()
                training.FtpHistory().accept(190, 205)
                async def offline(self):
                    raise ConnectionRefusedError
                with monkeypatch.context() as mp:
                    mp.setattr(progress_sync.ProgressSync, "sync", offline)
                    async with TestClient(TestServer(server.make_app(sim=True))) as c:
                        await c.post(ENDPOINT, json={"action": "progress", "enabled": True})
                        await wait(c, "retry")
                        assert (await (await c.get(ENDPOINT)).json())["progress_retry"] > time.time()
                assert not e.count("rider_progress")
            async with TestClient(TestServer(server.make_app(sim=True))) as c:
                if pc == "two":
                    assert not (await (await c.get(ENDPOINT)).json())["progress"]
                    await c.post(ENDPOINT, json={"action": "progress", "enabled": True})
                await wait(c, "synced")
                status = await (await c.get(ENDPOINT)).json()
                assert status["progress_last"] and not status["progress_retry"]
                result = await (await c.get("/api/motivation")).json()
                assert result["goals"]["week"] == {"rides": 1}
                assert result["progress"]["week"]["met"]
                assert "first-ride" in motivation.Motivation().earned_ids
                assert training.FtpHistory().changes[0]["to"] == 205
                assert not e.count("activities")
                await c.post(ENDPOINT, json={"action": "progress", "enabled": False})
                assert not (await (await c.get(ENDPOINT)).json())["progress"]
    run(test, tmp_path)


def test_legacy_route_finish_and_checkpoint(tmp_path, monkeypatch):
    monkeypatch.setenv("SIMBICI_HOME", str(tmp_path))
    (config.routes_dir() / "abcd01.json").write_text('{"distance_m":1000}', encoding="utf-8")
    for n, distance in enumerate((1000, 950, 2000)):
        aid = f"20260101-12300{n}"
        summary = dict(route_id="abcd01", id=aid, distance_m=distance, elapsed_s=150, out_and_back=n == 2)
        (config.activities_dir() / f"{aid}.json").write_text(json.dumps({"summary": summary}), encoding="utf-8")
    rides = progress_sync.snapshot(None, "20260101-123002")["rides"]
    assert [r["finish_m"] for r in rides] == [1000, 0]
    assert progress_sync.snapshot(None, None)["rides"][-1]["finish_m"] == 2000


def test_same_second_and_copied_recordings():
    today = date.today()
    r = dict(id="20261215-123456", date=str(today), distance_m=10000,
             curve=[None] * len(training.CURVE_DURATIONS))
    for first, second in [(r, dict(r, distance_m=20000)),
                          (dict(r, recording_id="a"*32), dict(r, recording_id="b"*32))]:
        one = progress_sync.merge(None, dict(archive(), rides=[first]), today)
        two = progress_sync.merge(one, dict(archive(), rides=[second]), today)
        retry = progress_sync.merge(two, dict(archive(), rides=[first, second]), today)
        assert len(retry["rides"]) == 2
        assert sum(x["distance_m"] for x in retry["rides"]) == first["distance_m"] + second["distance_m"]


def test_erase_only_progress_and_block_stale_devices(tmp_path):
    async def test(e):
        await e.register()
        await e.login()
        h = bearer((await grant(e, progress=True))["activity_token"])
        pending = await code(e, progress=True)
        store = e.acc.store
        in_flight = store.take_app_code_row(await code(e, progress=True), CB)
        assert (await e.c.post("/api/activities", headers=h, json=ride(e))).status == 201
        assert (await e.c.post(API, headers=h, json=archive())).status == 200
        path = "/account/erase"
        assert (await e.c.post(path, data={"current": GOOD, "confirm": "DELETE"})).status == 403
        assert (await e.post(path, current=GOOD)).status == 400
        assert (await e.post(path, current="wrong", confirm="DELETE")).status == 400
        assert e.count("rider_progress") == 1
        assert (await e.post(path, current=GOOD, confirm="DELETE")).status == 303
        assert e.count("rider_progress") == 0 and e.count("activities") == 1
        assert (await e.c.post(API, headers=h, json=archive())).status == 403
        assert (await e.c.get("/api/activities", headers=h)).status == 200
        exchanged = await e.c.post("/api/connect/token", json={"code": pending, "redirect_uri": CB})
        assert not (await exchanged.json()).get("progress_allowed")
        assert store.create_app_token(in_flight["user_id"], "simbici", activity_token="unused",
                                      progress=True, code_hash=in_flight["code_hash"]) is None
        assert (await e.c.get("/account", allow_redirects=False)).status == 200
    run(test, tmp_path)


def test_conflict_resolution_and_home_binding(tmp_path, monkeypatch):
    monkeypatch.setenv("SIMBICI_HOME", str(tmp_path / "shared"))

    async def test(e):
        e.clock.t = int(time.time())
        await e.register()
        await e.login()
        url = str(e.c.make_url("")).rstrip("/")
        config.Settings(accounts_url=url).save()
        acc = await account.exchange(url, await code(e, progress=True), CB)
        h = bearer(acc["activity_token"])
        base = dict(week={"rides": 2}, month={"rides": 10}, since=str(date.today()))
        payload = dict(archive(), goals=base)
        assert (await e.c.post(API, headers=h, json=payload)).status == 200
        enable = {"action": "progress", "enabled": True}
        async with TestClient(TestServer(server.make_app(sim=True))) as c:
            await c.post(ENDPOINT, json=enable)
            await wait(c, "synced")
            remote = dict(base, week={"rides": 3})
            assert (await e.c.post(API, headers=h, json=dict(payload, base=base, goals=remote))).status == 200
            m = motivation.Motivation()
            m.set_goals(dict(base, month={"rides": 15}), date.today())
            m.save()
            await c.post(ENDPOINT, json=enable)
            await wait(c, "synced")
            merged = motivation.Motivation().data["goals"]
            assert merged == dict(remote, month={"rides": 15})
            remote = dict(merged, week={"rides": 4})
            await e.c.post(API, headers=h, json=dict(payload, base=merged, goals=remote))
            m = motivation.Motivation()
            m.set_goals(dict(merged, week={"rides": 5}), date.today())
            m.save()
            await c.post(ENDPOINT, json=enable)
            await wait(c, "goalConflict")
            diff = (await (await c.get(ENDPOINT)).json())["goal_conflict"]
            assert diff == {"week": {"rides": {"here": 5, "online": 4}}}
            choice = dict(action="resolveGoals", choice="online", conflict=diff)
            assert (await c.post(ENDPOINT, json=choice)).status == 200
            await wait(c, "synced")
            assert motivation.Motivation().data["goals"] == remote
            account.clear()
            account.save(dict(acc, id="acct-99"))
            assert (await (await c.get(ENDPOINT)).json())["owner_mismatch"]
            assert (await c.post(ENDPOINT, json=enable)).status == 400
            account.save(acc)
            assert (await c.post(ENDPOINT, json=enable)).status == 200
    run(test, tmp_path)


def test_progress_delta_refresh_and_storage_limit(tmp_path, monkeypatch):
    async def test(e):
        await e.register()
        await e.login()
        auth = bearer((await grant(e, progress=True))["activity_token"])
        row = dict(id="first", date=str(date.today()), curve=[250]*len(training.CURVE_DURATIONS))
        first = await e.c.post(API, headers=auth, json=dict(archive(), rides=[row]))
        cached = (await first.json())["rides"]
        headers = {**auth, progress_sync.REVISION: first.headers[progress_sync.REVISION]}
        other = dict(row, id="second")
        sent = progress_sync.clean(dict(archive(), rides=[row, other]))
        delta = progress_sync.request_body(sent, cached)
        assert [r["id"] for r in json.loads(delta)["rides"]] == ["second"]
        response = await e.c.post(API, headers=headers, json=json.loads(delta))
        assert response.headers[progress_sync.DELTA] == "1"
        raw = await response.read()
        assert json.loads(raw)["rides"] == []
        assert progress_sync.response_data(raw, True, cached, sent)["rides"] == sent["rides"]
        stale = await e.c.post(API, headers=headers, json=archive())
        assert progress_sync.DELTA not in stale.headers
        assert (await stale.json())["rides"] == sent["rides"]
        with monkeypatch.context() as m:
            m.setattr(progress_sync, "LIMIT", len(await stale.read()) + 1)
            full = await e.c.post(API, headers=auth, json=dict(archive(), rides=[dict(row, id="third")]))
            assert full.status == 413
        assert (await (await e.c.post(API, headers=auth, json=archive())).json())["rides"] == sent["rides"]
    run(test, tmp_path)


def test_concurrent_archive_writers(tmp_path, monkeypatch):
    import threading

    async def test(e):
        await e.register()
        await e.login()
        auth = bearer((await grant(e, progress=True))["activity_token"])
        original = progress_sync.merge
        barrier = threading.Barrier(2, timeout=5)

        def merge(old, incoming, today):
            if not old:
                barrier.wait()
            return original(old, incoming, today)

        monkeypatch.setattr(progress_sync, "merge", merge)
        row = dict(date=str(date.today()), curve=[None]*len(training.CURVE_DURATIONS))
        results = await asyncio.gather(*(e.c.post(API, headers=auth, json=dict(archive(), rides=[dict(row, id=k)]))
                                         for k in ("one", "two")))
        assert all(r.status == 200 for r in results)
        saved = await (await e.c.post(API, headers=auth, json=archive())).json()
        assert [r["id"] for r in saved["rides"]] == ["one", "two"]
    run(test, tmp_path)
