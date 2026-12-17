"""Test rides (never saved) and discarding a ride at the end (its checkpoints deleted)."""
import asyncio

from simbici.ble.devices import DeviceManager
from simbici.config import Settings
from simbici.route import Route, build_route
from simbici.session import RideSession
from test_core import GPX


def riding(tmp_path, seconds):
    devices = DeviceManager()
    for key, value in (("trainer_power", 200), ("trainer_cadence", 90)):
        devices.metrics.set(key, value)
    s = RideSession(Route(build_route(GPX)), Settings(), devices, tmp_path)
    queued = []
    s.on_finish = lambda sess: queued.append(sess.activity_id)
    s.state = "riding"
    for _ in range(seconds * 4):
        s.tick(0.25)
    return s, queued


def test_a_test_ride_writes_nothing(tmp_path):
    s, queued = riding(tmp_path, 0)
    s.record = False
    for _ in range(70 * 4):           # past the one-minute checkpoint
        s.tick(0.25)
    assert s.snapshot()["recording"] is False
    assert asyncio.run(s.stop()) is None
    assert list(tmp_path.iterdir()) == []
    assert queued == [None]           # finished, with nothing for the uploads to send


def test_discard_deletes_the_checkpoints(tmp_path):
    s, queued = riding(tmp_path, 65)
    assert s.activity_id and sorted(p.suffix for p in tmp_path.iterdir()) == [".json", ".tcx"]
    assert s.snapshot()["recording"] is True
    assert asyncio.run(s.stop(discard=True)) is None
    assert list(tmp_path.iterdir()) == [] and s.activity_id is None
    assert queued == [None]


def test_an_ordinary_ride_is_still_saved(tmp_path):
    s, queued = riding(tmp_path, 5)
    aid = asyncio.run(s.stop())
    assert aid and (tmp_path / f"{aid}.json").exists() and queued == [aid]


def test_test_ride_and_discard_through_the_app(tmp_path, monkeypatch):
    import json

    import aiohttp
    from aiohttp.test_utils import TestClient, TestServer

    import simbici.server as server
    monkeypatch.setenv("SIMBICI_HOME", str(tmp_path))
    monkeypatch.setattr(server, "DemSampler", lambda *_a, **_k: (lambda lats, lons: [100.0] * len(lats)))
    monkeypatch.setattr("simbici.session.TICK_S", 0.02)

    async def ride(ws, start: dict, end: dict) -> dict:
        await ws.send_json({"cmd": "start_route", **start})
        await ws.send_json({"cmd": "resume"})
        while True:
            msg = json.loads((await ws.receive(timeout=5)).data)
            if msg["type"] == "state" and msg["state"] == "riding" and msg["elapsed"] > 1.5:
                break
        rec = msg["recording"]
        await ws.send_json({"cmd": "end", **end})
        while True:
            msg = json.loads((await ws.receive(timeout=5)).data)
            if msg["type"] == "finished":
                return {**msg, "recording": rec}

    async def go():
        c = TestClient(TestServer(server.make_app(sim=True)))
        await c.start_server()
        try:
            form = aiohttp.FormData()
            form.add_field("file", GPX, filename="r.gpx", content_type="application/gpx+xml")
            rid = (await (await c.post("/api/routes", data=form)).json())["id"]
            ws = await c.ws_connect("/ws")
            test = await ride(ws, {"route_id": rid, "record": False}, {})
            assert test["recording"] is False and test["activity_id"] is None and test["not_saved"] is True
            gone = await ride(ws, {"route_id": rid}, {"discard": True})
            assert gone["recording"] is True and gone["activity_id"] is None and gone["not_saved"] is True
            assert await (await c.get("/api/activities")).json() == []
            kept = await ride(ws, {"route_id": rid}, {})
            assert kept["activity_id"] and kept["not_saved"] is False
            assert [a["id"] for a in await (await c.get("/api/activities")).json()] == [kept["activity_id"]]
            await ws.close()
        finally:
            await c.close()
    asyncio.run(go())
