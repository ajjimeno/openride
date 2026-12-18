"""A recorded ride is never lost to another ride, a failed save or a race between the
automatic and the manual end; network input of the wrong shape is refused, not a crash."""
import asyncio
import json
import pathlib

import pytest

from simbici import group
from simbici.race import protocol
from test_test_rides import riding


# ------------------------------------------------------------------ network input --
def test_rider_state_of_the_wrong_shape_is_cleaned_not_a_crash():
    r = group.clean({"id": "abc", "state": [1], "power": 10 ** 400, "distance": {"x": 1}})
    assert r["state"] == "menu" and r["power"] == 0 and r["distance"] == 0
    assert group.clean_route({"id": "abcdef", "points": [[10 ** 400, 0, 0, 0], [0, 0, 0, 1]]}) is None
    assert protocol._num({"v": 10 ** 400}, "v", 0, 10) == 0.0
    assert protocol._opt_num({"v": 10 ** 400}, "v", 0, 10) is None


# ------------------------------------------------------------------------ session --
def test_a_ride_resumed_after_its_loop_ended_ticks_again(tmp_path):
    async def go():
        s, _ = riding(tmp_path, 0)
        s.state = "paused"
        s._task = asyncio.create_task(asyncio.sleep(0))     # a loop that has returned
        await s._task
        await s.start()
        assert s.state == "riding" and not s._task.done()
        await s.stop()
    asyncio.run(go())


def test_ending_while_the_ride_saves_itself_waits_for_that_save(tmp_path):
    async def go():
        s, queued = riding(tmp_path, 5)
        s.state = "finished"                 # it reached the finish: the loop is saving it

        async def finishing():
            await asyncio.sleep(0.05)
            if s._final_save("paused"):
                s.on_finish(s)
        s._task = asyncio.create_task(finishing())
        aid = await s.stop()                 # the rider pressed End meanwhile
        assert aid and (tmp_path / f"{aid}.json").exists() and queued == [aid]
    asyncio.run(go())


def test_a_failed_export_never_replaces_a_good_one(tmp_path, monkeypatch):
    s, _ = riding(tmp_path, 65)              # a checkpoint wrote both files
    tcx = tmp_path / f"{s.activity_id}.tcx"
    good = tcx.read_text(encoding="utf-8")

    real = pathlib.Path.write_text

    def half_written(self, text, *a, **k):      # the disk fills up halfway through the export
        if ".tcx" in self.name:
            real(self, text[: len(text) // 2], *a, **k)
            raise OSError("disk full")
        return real(self, text, *a, **k)
    monkeypatch.setattr(pathlib.Path, "write_text", half_written)
    with pytest.raises(OSError):
        s.save()
    assert tcx.read_text(encoding="utf-8") == good


# ------------------------------------------------------------------ through the app --
def test_a_new_ride_never_replaces_one_that_is_not_saved(tmp_path, monkeypatch):
    from aiohttp import FormData
    from aiohttp.test_utils import TestClient, TestServer

    import simbici.server as server
    from test_core import GPX
    monkeypatch.setenv("SIMBICI_HOME", str(tmp_path))
    monkeypatch.setattr(server, "DemSampler", lambda *_a, **_k: (lambda lats, lons: [100.0] * len(lats)))
    monkeypatch.setattr("simbici.session.TICK_S", 0.02)

    async def answer(ws, cmd: dict) -> dict:
        await ws.send_json(cmd)
        while True:
            msg = json.loads((await ws.receive(timeout=5)).data)
            if msg["type"] in ("session", "error", "finished"):
                return msg

    async def go():
        app = server.make_app(sim=True)
        c = TestClient(TestServer(app))
        await c.start_server()
        core = app[server.CORE]
        try:
            form = FormData()
            form.add_field("file", GPX, filename="r.gpx", content_type="application/gpx+xml")
            rid = (await (await c.post("/api/routes", data=form)).json())["id"]
            ws = await c.ws_connect("/ws")
            assert (await answer(ws, {"cmd": "start_route", "route_id": rid}))["type"] == "session"
            await ws.send_json({"cmd": "resume"})
            first = core.session
            while first.elapsed < 1:
                await asyncio.sleep(0.02)
            # a bad choice for the next ride: an error, and the ride on goes on
            bad = await answer(ws, {"cmd": "start_route", "route_id": "nope"})
            assert bad["type"] == "error" and core.session is first and first.state == "riding"
            # the disk is full: the next ride is refused and this one is kept, paused
            real_save = first.save

            def full():
                raise OSError("disk full")
            first.save = full
            refused = await answer(ws, {"cmd": "start_route", "route_id": rid})
            assert refused["type"] == "error" and "disk full" in refused["message"]
            assert core.session is first and first.state == "paused" and first.save_error
            # room again: ending it saves it
            first.save = real_save
            done = await answer(ws, {"cmd": "end"})
            assert done["type"] == "finished" and done["activity_id"] and core.session is None
            await ws.close()
        finally:
            await c.close()
    asyncio.run(go())


def test_a_page_that_stops_reading_does_not_hold_up_the_others(monkeypatch):
    import simbici.server as server
    monkeypatch.setattr(server, "SEND_TIMEOUT_S", 0.05)

    class Page:
        def __init__(self, stalled):
            self.stalled, self.got, self.closed = stalled, [], False

        async def send_str(self, data):
            if self.stalled:
                await asyncio.sleep(3600)
            self.got.append(data)

        async def close(self):
            self.closed = True

    async def go():
        core = server.App.__new__(server.App)       # only what broadcast needs
        asleep, awake = Page(True), Page(False)
        core.sockets = {asleep, awake}
        for i in range(3):
            await core.broadcast({"n": i})
        await asyncio.sleep(0.01)
        assert len(awake.got) == 3 and core.sockets == {awake} and asleep.closed
    asyncio.run(go())
