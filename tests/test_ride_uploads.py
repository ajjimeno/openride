"""Local queue and accounts service run over loopback. Nothing leaves this computer."""
import asyncio
import json
import time
from types import SimpleNamespace

from aiohttp.test_utils import TestClient, TestServer

from simbici import account, config, ride_uploads, server
from test_accounts import run
from test_accounts_apps import CB
from test_online_activities import code, ride

ENDPOINT = "/api/account/uploads"


async def setup(e):
    e.clock.t = int(time.time())
    await e.register()
    await e.login()
    url = str(e.c.make_url("")).rstrip("/")
    acc = await account.exchange(url, await code(e, gps=True), CB)
    settings = config.Settings(accounts_url=url)
    settings.save()
    doc = ride(e)
    aid = doc["summary"]["id"]
    (config.activities_dir() / f"{aid}.json").write_text(json.dumps(doc), encoding="utf-8")
    return settings, acc, SimpleNamespace(activity_id=aid, started_at=doc["summary"]["start"])


async def wait_status(c, aid, status):
    for _ in range(100):
        data = await (await c.get(ENDPOINT)).json()
        if data["jobs"].get(aid) == status:
            return
        await asyncio.sleep(.03)
    raise AssertionError(data)


def test_manual_offline_retry_survives_restart(tmp_path, monkeypatch):
    monkeypatch.setenv("SIMBICI_HOME", str(tmp_path / "home"))

    async def test(e):
        settings, acc, session = await setup(e)
        aid = session.activity_id

        async def offline(connection, raw):
            assert "lat" not in json.loads(raw)["samples"][0]
            raise ConnectionRefusedError

        with monkeypatch.context() as m:
            m.setattr(ride_uploads, "send", offline)
            async with TestClient(TestServer(server.make_app(sim=True))) as c:
                assert (await c.post(ENDPOINT, json={"action": "upload", "id": "../x"})).status == 400
                assert (await c.post(ENDPOINT, json={"action": "upload", "id": aid})).status == 200
                await wait_status(c, aid, "retry")
        queue = ride_uploads.RideUploads(settings)
        assert queue.status()["jobs"][aid] == "retry"
        assert acc["activity_token"] not in queue.path.read_text(encoding="utf-8")
        queue.state["jobs"][aid]["due"] = 0
        queue.persist()
        async with TestClient(TestServer(server.make_app(sim=True))) as c:
            await wait_status(c, aid, "uploaded")
            assert e.count("activities") == 1
            assert "lat" not in json.loads(e.acc.store.db.execute("SELECT detail FROM activities").fetchone()[0])["samples"][0]
            await c.post(ENDPOINT, json={"action": "upload", "id": aid})
            await wait_status(c, aid, "uploaded")
            assert e.count("activities") == 1
            await c.delete("/api/account")
            assert (await c.get(ENDPOINT)).status == 403
    run(test, tmp_path)


def test_automatic_permissions_cancel_and_account_isolation(tmp_path, monkeypatch):
    monkeypatch.setenv("SIMBICI_HOME", str(tmp_path / "home"))

    async def test(e):
        settings, acc, session = await setup(e)
        queue = ride_uploads.RideUploads(settings)
        queue.bind(session)
        queue.finished(session)
        assert not queue.status()["jobs"]
        queue.preferences(True, True)
        queue.finished(session)
        aid = session.activity_id
        assert queue.status()["jobs"][aid] == "queued"
        queue.preferences(False, False)
        assert not queue.status()["jobs"]
        queue.preferences(True, True)
        queue.finished(session)
        await queue.process(aid, queue.state["jobs"][aid])
        assert queue.status()["jobs"][aid] == "uploaded"
        assert "lat" in json.loads(e.acc.store.db.execute("SELECT detail FROM activities").fetchone()[0])["samples"][0]
        account.save({**acc, "id": "acct-99"})
        assert not queue.status()["jobs"] and not queue.status()["auto"]
    run(test, tmp_path)


def test_auto_upload_only_after_ride_ends(tmp_path, monkeypatch):
    from test_core import GPX, build_route
    monkeypatch.setenv("SIMBICI_HOME", str(tmp_path / "home"))

    async def test(e):
        await setup(e)
        async with TestClient(TestServer(server.make_app(sim=True))) as c:
            core = c.server.app[server.CORE]
            prefs = {"action": "settings", "auto": True, "gps": False}
            assert (await c.post(ENDPOINT, json=prefs)).status == 200
            monkeypatch.setattr(core.routes, "get", lambda rid: build_route(GPX))
            await core.command({"cmd": "start_route", "route_id": "test"})
            session = core.session
            session.state = "riding"
            session.started_at = time.time() - 62
            for _ in range(4 * 62):
                core.devices.metrics.set("trainer_power", 250)
                session.tick(.25)
            await session._checkpoint_written()     # the minute checkpoint is written in a thread
            assert session.activity_id
            assert not core.ride_uploads.status()["jobs"]
            await core.command({"cmd": "end"})
            await wait_status(c, session.activity_id, "uploaded")
            assert e.count("activities") == 1
    run(test, tmp_path)


def test_retry_and_reconcile_deleted_copy(tmp_path, monkeypatch):
    monkeypatch.setenv("SIMBICI_HOME", str(tmp_path / "home"))

    async def test(e):
        _, _, session = await setup(e)
        aid = session.activity_id
        upload = {"action": "upload", "id": aid}

        async def offline(*args):
            raise ConnectionRefusedError

        async with TestClient(TestServer(server.make_app(sim=True))) as c:
            with monkeypatch.context() as m:
                m.setattr(ride_uploads, "send", offline)
                await c.post(ENDPOINT, json=upload)
                await wait_status(c, aid, "retry")
                assert (await (await c.get(ENDPOINT)).json())["retry_at"][aid] > time.time()
            await c.post(ENDPOINT, json={"action": "retry", "id": aid})
            await wait_status(c, aid, "uploaded")
            checked = await (await c.post(ENDPOINT, json={"action": "check"})).json()
            assert checked["checked"] and checked["jobs"][aid] == "uploaded"
            remote = e.acc.store.db.execute("SELECT id FROM activities").fetchone()[0]
            assert (await e.post(f"/account/activities/{remote}/delete", form_at="/account")).status == 204
            with monkeypatch.context() as m:
                m.setattr(ride_uploads, "inventory", offline)
                assert (await c.post(ENDPOINT, json={"action": "check"})).status == 502
                await wait_status(c, aid, "uploaded")
            await c.post(ENDPOINT, json={"action": "check"})
            await wait_status(c, aid, "missing")
            assert (await c.post(ENDPOINT, json={"action": "retry", "id": aid})).status == 400
            assert e.count("activities") == 0
            await c.post(ENDPOINT, json=upload)
            await wait_status(c, aid, "uploaded")
            assert e.count("activities") == 1
    run(test, tmp_path)


def test_check_does_not_follow_account_switch(tmp_path, monkeypatch):
    monkeypatch.setenv("SIMBICI_HOME", str(tmp_path / "home"))

    async def test(e):
        _, acc, _ = await setup(e)

        async def switch(_):
            account.save(dict(acc, id="acct-99"))
            return {}

        monkeypatch.setattr(ride_uploads, "inventory", switch)
        async with TestClient(TestServer(server.make_app(sim=True))) as c:
            assert (await c.post(ENDPOINT, json={"action": "check"})).status == 409
            assert not (await (await c.get(ENDPOINT)).json())["checked"]
    run(test, tmp_path)
