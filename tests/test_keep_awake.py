"""Keep awake while riding: the OS layer (keep_awake.py, with fake subprocess / ctypes: nothing
real is ever started), its hooks in the server's ride lifecycle, the setting, and the
browser's Screen Wake Lock (simbici/web/wake-lock.js) under node."""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
from types import SimpleNamespace

import pytest

import simbici.server as server
from simbici import keep_awake
from simbici.config import Settings
from simbici.keep_awake import ES_CONTINUOUS, ES_DISPLAY_REQUIRED, ES_SYSTEM_REQUIRED, KeepAwake

from test_server import ROOT, client, env, upload  # noqa: F401  (pytest fixture)


class FakeProc:
    def __init__(self, cmd, **kw):
        self.cmd, self.kw = cmd, kw
        self.returncode = None
        self.terminated = 0

    def poll(self):
        return self.returncode

    def terminate(self):
        self.terminated += 1
        self.returncode = -15

    def wait(self, timeout=None):
        return self.returncode

    def kill(self):
        self.returncode = -9


class Spawner:
    def __init__(self):
        self.procs: list[FakeProc] = []

    def __call__(self, cmd, **kw):
        p = FakeProc(cmd, **kw)
        self.procs.append(p)
        return p


def tools(*names):
    return lambda n: f"/usr/bin/{n}" if n in names else None


class FakeKernel32:
    def __init__(self, ok=1):
        self.calls, self.ok = [], ok

    def SetThreadExecutionState(self, flags):
        self.calls.append(flags)
        return self.ok


def mac(**kw):
    sp = Spawner()
    return KeepAwake(platform="darwin", enabled=True, spawn=sp, which=tools("caffeinate"), pid=4242, **kw), sp


# ------------------------------------------------------------ the OS layer --

def test_macos_command_waits_on_our_pid():
    assert keep_awake.command("darwin", 4242, tools("caffeinate")) == ["/usr/bin/caffeinate", "-d", "-i", "-w", "4242"]
    cmd = keep_awake.command("darwin", None, tools("caffeinate"))
    assert cmd[-2:] == ["-w", str(os.getpid())]


def test_linux_command_inhibits_until_we_exit():
    cmd = keep_awake.command("linux", 77, tools("systemd-inhibit", "tail"))
    assert cmd[0] == "/usr/bin/systemd-inhibit" and "--what=idle:sleep" in cmd
    assert cmd[-4:] == ["/usr/bin/tail", "--pid=77", "-f", "/dev/null"]


def test_start_and_stop_are_idempotent():
    k, sp = mac()
    assert not k.active
    k.stop()                                     # nothing to stop: fine
    assert k.start() and k.start() and k.active
    k.set(True)
    assert len(sp.procs) == 1                    # one caffeinate, however often asked
    assert sp.procs[0].cmd == ["/usr/bin/caffeinate", "-d", "-i", "-w", "4242"]
    assert sp.procs[0].kw["stdout"] == subprocess.DEVNULL
    k.stop(); k.stop(); k.set(False)
    assert not k.active and sp.procs[0].terminated == 1
    k.start()                                    # a new ride: a new one
    assert len(sp.procs) == 2 and k.active
    k.stop()
    assert all(p.poll() is not None for p in sp.procs)


def test_windows_sets_and_clears_the_execution_state():
    kern = FakeKernel32()
    k = KeepAwake(platform="win32", enabled=True, kernel32=lambda: kern)
    k.start(); k.start()
    assert k.active and kern.calls == [ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED]
    k.stop(); k.stop()
    assert not k.active and kern.calls[1:] == [ES_CONTINUOUS]


def test_windows_failure_is_quiet():
    def broken():
        raise AttributeError("no windll")
    k = KeepAwake(platform="win32", enabled=True, kernel32=broken)
    assert k.start() is False and not k.active
    k.stop()
    kern = FakeKernel32(ok=0)
    k = KeepAwake(platform="win32", enabled=True, kernel32=lambda: kern)
    assert k.start() is False and not k.active


@pytest.mark.parametrize("platform,have", [("darwin", ()), ("linux", ()), ("linux", ("tail",)), ("freebsd13", ("caffeinate",))])
def test_a_missing_tool_is_fine(platform, have):
    sp = Spawner()
    k = KeepAwake(platform=platform, enabled=True, spawn=sp, which=tools(*have))
    assert k.start() is False and k.start() is False and not k.active
    k.stop()
    assert sp.procs == []


def test_a_tool_that_does_not_start_is_fine():
    def spawn(cmd, **kw):
        raise FileNotFoundError(cmd[0])
    k = KeepAwake(platform="darwin", enabled=True, spawn=spawn, which=tools("caffeinate"))
    assert k.start() is False and not k.active
    k.stop()


def test_disabled_by_the_environment(monkeypatch):
    monkeypatch.setenv("SIMBICI_KEEP_AWAKE", "off")
    sp = Spawner()
    k = KeepAwake(platform="darwin", spawn=sp, which=tools("caffeinate"))
    assert k.start() is False and sp.procs == []
    monkeypatch.setenv("SIMBICI_KEEP_AWAKE", "")
    assert KeepAwake(platform="darwin").enabled


def test_the_tests_never_keep_this_computer_awake():
    assert os.environ.get("SIMBICI_KEEP_AWAKE") == "off"      # set in conftest.py
    assert KeepAwake().start() is False


def test_released_at_exit(monkeypatch):
    registered = []
    monkeypatch.setattr(keep_awake.atexit, "register", registered.append)
    k, sp = mac()
    k.start()
    assert registered == [k.stop]
    registered[0]()
    assert not k.active and sp.procs[0].terminated == 1


# --------------------------------------------------------- the settings --

def test_setting_on_by_default_and_saved(tmp_path, monkeypatch):
    monkeypatch.setenv("SIMBICI_HOME", str(tmp_path))
    s = Settings()
    assert s.keep_awake is True
    s.update({"keep_awake": False}, strict=True)
    s.save()
    assert Settings.load().keep_awake is False


# ---------------------------------------------------------- the server --

def faked(c):
    core = c.server.app[server.CORE]
    core.awake, sp = mac()
    return core, sp


async def recv_until(ws, pred, timeout=10):
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        msg = json.loads((await ws.receive(timeout=5)).data)
        if pred(msg):
            return msg
    raise AssertionError("no such message")


def test_held_during_a_ride_and_released_at_its_end(env):  # noqa: F811
    async def go():
        c = await client(sim=True)
        try:
            core, sp = faked(c)
            body = await (await upload(c, "/api/routes", ROOT / "simbici" / "samples" / "mt-buffalo.gpx")).json()
            await asyncio.sleep(0.4)
            assert sp.procs == []                               # in the menu: nothing
            ws = await c.ws_connect("/ws")
            await ws.send_json({"cmd": "start_route", "route_id": body["id"]})
            await recv_until(ws, lambda m: m["type"] == "session")
            assert core.awake.active and len(sp.procs) == 1    # ready to start counts
            await ws.send_json({"cmd": "resume"})
            await ws.send_json({"cmd": "pause"})
            await recv_until(ws, lambda m: m["type"] == "state" and m["state"] == "paused")
            assert core.awake.active and len(sp.procs) == 1    # paused mid-ride: still held, same one
            await ws.send_json({"cmd": "end"})
            await recv_until(ws, lambda m: m["type"] == "finished")
            assert not core.awake.active and sp.procs[0].terminated == 1
            await asyncio.sleep(0.4)                           # the ticker doesn't take it again
            assert len(sp.procs) == 1
            await ws.close()
        finally:
            await c.close()
    asyncio.run(go())


def test_released_when_the_app_shuts_down_mid_ride(env):  # noqa: F811
    async def go():
        c = await client(sim=True)
        core, sp = faked(c)
        try:
            body = await (await upload(c, "/api/routes", ROOT / "simbici" / "samples" / "mt-buffalo.gpx")).json()
            ws = await c.ws_connect("/ws")
            await ws.send_json({"cmd": "start_route", "route_id": body["id"]})
            await recv_until(ws, lambda m: m["type"] == "session")
            assert core.awake.active
            await ws.close()
        finally:
            await c.close()
        assert not core.awake.active and sp.procs[0].terminated == 1
    asyncio.run(go())


def test_setting_off_asks_nothing(env):  # noqa: F811
    async def go():
        c = await client(sim=True)
        try:
            core, sp = faked(c)
            r = await c.put("/api/settings", json={"keep_awake": False})
            assert r.status == 200 and (await r.json())["keep_awake"] is False
            body = await (await upload(c, "/api/routes", ROOT / "simbici" / "samples" / "mt-buffalo.gpx")).json()
            ws = await c.ws_connect("/ws")
            await ws.send_json({"cmd": "start_route", "route_id": body["id"]})
            await recv_until(ws, lambda m: m["type"] == "session")
            await asyncio.sleep(0.4)
            assert sp.procs == [] and not core.awake.active
            # turned on mid-ride: taken on the next tick; off again: let go
            assert (await c.put("/api/settings", json={"keep_awake": True})).status == 200
            await asyncio.sleep(0.4)
            assert core.awake.active
            assert (await c.put("/api/settings", json={"keep_awake": False})).status == 200
            await asyncio.sleep(0.4)
            assert not core.awake.active
            await ws.send_json({"cmd": "end"})
            await ws.close()
        finally:
            await c.close()
    asyncio.run(go())


def test_race_waiting_room_and_spectating_count(env):  # noqa: F811
    async def go():
        c = await client(sim=True)
        try:
            core, sp = faked(c)
            core.race_ctl = SimpleNamespace(joined={"role": "spectator", "event_id": "e1"}, close=lambda: asyncio.sleep(0))
            core.update_keep_awake()
            assert core.awake.active
            core.race_ctl.joined = None                 # left the race
            core.update_keep_awake()
            assert not core.awake.active
            core.race_ctl = None
        finally:
            await c.close()
    asyncio.run(go())


# --------------------------------------------------------- the browser --

@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_wake_lock_js_under_node():
    r = subprocess.run(["node", str(ROOT / "tests/js/wake-lock.test.mjs")], capture_output=True, text=True, timeout=60, encoding="utf-8")
    assert r.returncode == 0, r.stdout + r.stderr


def test_settings_form_has_the_checkbox():
    js = (ROOT / "simbici/web/app.js").read_text(encoding="utf-8")
    assert 'name="keep_awake"' in js and "data.keep_awake = e.target.elements.keep_awake.checked" in js
    for lang in ("en", "es"):
        loc = json.loads((ROOT / f"simbici/web/locales/{lang}.json").read_text(encoding="utf-8"))
        assert loc["settings"]["keep_awake"]["label"]
