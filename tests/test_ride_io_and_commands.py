"""Checkpoints written in a thread (never holding up the ride) and websocket commands
checked before anything is done with them."""
import asyncio
import json
import threading

import pytest

from simbici import commands
from test_test_rides import riding


# -------------------------------------------------------------------- checkpoints --
def test_the_minute_checkpoint_is_written_off_the_event_loop(tmp_path):
    async def go():
        s, _ = riding(tmp_path, 0)
        main = threading.get_ident()
        seen = []
        real = s._write_files

        def write(aid, doc):
            seen.append(threading.get_ident())
            real(aid, doc)
        s._write_files = write
        for _ in range(60 * 4):
            s.tick(0.25)
        assert s._checkpointing is not None          # on its way, the ride not held up
        n = len(s.samples)
        for _ in range(8):                           # the ride goes on meanwhile
            s.tick(0.25)
        await s._checkpoint_written()
        assert seen and seen[0] != main and s.activity_id
        doc = json.loads((tmp_path / f"{s.activity_id}.json").read_text(encoding="utf-8"))
        assert len(doc["samples"]) == n == 60        # what there was then, not what came after
        assert (tmp_path / f"{s.activity_id}.tcx").exists()
        aid = await s.stop()
        doc = json.loads((tmp_path / f"{aid}.json").read_text(encoding="utf-8"))
        assert aid == s.activity_id and len(doc["samples"]) == len(s.samples) > 60
    asyncio.run(go())


def test_one_checkpoint_at_a_time(tmp_path):
    async def go():
        s, _ = riding(tmp_path, 0)
        gate = threading.Event()
        calls = []

        def slow(aid, doc):
            calls.append(len(doc["samples"]))
            gate.wait(5)
        s._write_files = slow
        for _ in range(125 * 4):                    # two checkpoints due while the first is stuck
            s.tick(0.25)
        assert calls == [60] or calls == []
        gate.set()
        await s._checkpoint_written()
        assert calls == [60]
    asyncio.run(go())


def test_a_ride_discarded_while_its_checkpoint_is_written_leaves_nothing(tmp_path):
    async def go():
        s, _ = riding(tmp_path, 0)
        for _ in range(60 * 4):
            s.tick(0.25)
        assert s._checkpointing is not None
        assert await s.stop(discard=True) is None
        assert list(tmp_path.iterdir()) == []
    asyncio.run(go())


# ----------------------------------------------------------------------- commands --
@pytest.mark.parametrize("raw", [
    [], "end", {"cmd": 3}, {"cmd": "format_disk"},
    {"cmd": "start_route"},                                         # no route
    {"cmd": "start_route", "route_id": "../../etc"},
    {"cmd": "start_route", "route_id": "abc123", "repeat": "lots"},
    {"cmd": "start_route", "route_id": "abc123", "record": "false"},   # not a boolean
    {"cmd": "start_route", "route_id": "abc123", "pacers": {"a": 1}},
    {"cmd": "mode", "watts": float("nan")}, {"cmd": "mode", "mode": "turbo"},
    {"cmd": "shift", "delta": True}, {"cmd": "intensity", "delta": 10 ** 400},
    {"cmd": "connect", "role": "toaster", "address": "x"}, {"cmd": "forget", "role": []},
    {"cmd": "track", "op": "lane", "lane": float("inf")}, {"cmd": "pacer", "op": "add", "spec": [1]},
    {"cmd": "start_track", "gear": float("nan")},
])
def test_bad_commands_are_refused(raw):
    with pytest.raises(commands.CommandError):
        commands.clean(raw)


def test_good_commands_keep_their_meaning():
    assert commands.clean({"cmd": "mode", "watts": -10})["watts"] == 0          # clamped as before
    assert commands.clean({"cmd": "shift", "delta": 1}) == {"cmd": "shift", "delta": 1}
    r = commands.clean({"cmd": "start_route", "route_id": "abc123", "workout_id": None, "out_and_back": False,
                        "repeat": 3, "end_at_top": True, "ghost_id": None, "ghost_pace": 100, "pacers": [],
                        "record": False})
    assert r["repeat"] == 3 and r["record"] is False and r["mode"] == "sim" and r["route_id"] == "abc123"
    assert commands.clean({"cmd": "end"}) == {"cmd": "end", "discard": False}
    assert commands.clean({"cmd": "track", "op": "lane", "delta": -0.5})["delta"] == -0.5


def test_a_bad_command_changes_nothing_in_the_app(tmp_path, monkeypatch):
    import simbici.server as server
    monkeypatch.setenv("SIMBICI_HOME", str(tmp_path))

    async def go():
        core = server.App(sim=True)
        (tmp_path / "acts").mkdir()
        s, _ = riding(tmp_path / "acts", 0)
        core.session = s
        mode = s.mode
        out = await core.command({"cmd": "mode", "mode": "erg", "watts": "lots"})
        assert out["type"] == "error" and "watts" in out["message"] and s.mode == mode
        out = await core.command({"cmd": "start_route", "route_id": 5})
        assert out["type"] == "error" and core.session is s
    asyncio.run(go())


def test_ending_lets_the_trainer_go_before_waiting_for_a_slow_checkpoint(tmp_path):
    async def go():
        s, _ = riding(tmp_path, 0)
        gate = threading.Event()
        real = s._write_files
        order = []

        def stuck(aid, doc):
            gate.wait(5)
            order.append("checkpoint written")
            real(aid, doc)
        s._write_files = stuck

        async def release():
            order.append("trainer released")
            gate.set()                      # the disk comes back only after
        s.release_trainer = release
        for _ in range(60 * 4):
            s.tick(0.25)
        aid = await s.stop()
        assert order[:2] == ["trainer released", "checkpoint written"]    # (then the final save)
        assert aid and [p.name for p in sorted(tmp_path.iterdir())] == [f"{aid}.json", f"{aid}.tcx"]
    asyncio.run(go())


def test_a_checkpoint_counts_as_done_only_with_its_id_taken(tmp_path):
    async def go():
        s, _ = riding(tmp_path, 0)
        for _ in range(60 * 4):
            s.tick(0.25)
        task = s._checkpointing
        while not task.done():
            await asyncio.sleep(0)
        assert s.activity_id                # no moment where a new id would be picked
        aid = s.activity_id
        assert await s.stop() == aid and len(list(tmp_path.glob("*.json"))) == 1
    asyncio.run(go())


def test_a_checkpoint_is_not_changed_by_the_ride_going_on(tmp_path):
    s, _ = riding(tmp_path, 5)
    s.state = "riding"
    s.mark()
    doc = s._document()
    s.mark()
    assert len(doc["summary"]["markers"]) == 1
