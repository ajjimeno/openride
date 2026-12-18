"""Phone companion (simbici/companion.py): pairing, who may reach what from the local
network, rate limits, and phone commands driving the ride like the desktop does."""
import asyncio
import json
import socket
from pathlib import Path

import aiohttp
import pytest
from aiohttp.test_utils import TestClient, TestServer

import simbici.companion as companion
import simbici.server as server

ROOT = Path(__file__).parent.parent
ROUTE = ROOT / "simbici" / "samples" / "mt-buffalo.gpx"


class FakeDem:
    def __init__(self, *_a, **_k):
        pass

    def __call__(self, lats, lons):
        return [1000.0 + i * 0.5 for i in range(len(lats))]


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("SIMBICI_HOME", str(tmp_path))
    monkeypatch.setenv("SIMBICI_COMPANION_BIND", "127.0.0.1")
    monkeypatch.setattr(server, "DemSampler", FakeDem)
    monkeypatch.setattr(server, "_failed", {})
    monkeypatch.setattr(companion, "PAIR_FAIL_DELAY_S", 0)
    clock = Clock()
    monkeypatch.setattr(companion, "now", clock)
    return clock


def run(coro):
    return asyncio.run(coro)


async def desktop():
    """simbici's own server (the computer) and its companion."""
    c = TestClient(TestServer(server.make_app(sim=True)))
    await c.start_server()
    return c, c.server.app[server.CORE].companion


async def lan(comp):
    """What a phone on the Wi-Fi reaches: the companion's LAN app."""
    c = TestClient(TestServer(comp.lan_app()))
    await c.start_server()
    return c


def paired(comp, name="Test phone"):
    code = comp.new_code()["code"]
    dev, token, err = comp.pair(code, name, "192.168.1.50")
    assert dev and token and not err
    return dev, token


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


# ----------------------------------------------------------------- pairing --

def test_pairing_code_is_one_time_and_expires(env):
    async def go():
        d, comp = await desktop()
        p = await lan(comp)
        try:
            # no code yet
            r = await p.post("/companion/api/pair", json={"code": "123456"})
            body = await r.json()
            assert r.status == 401 and "No pairing code" in body["error"] and body["code"] == "companion_no_code"
            code = comp.new_code()["code"]
            assert len(code) == 6 and code.isdigit()
            r = await p.post("/companion/api/pair", json={"code": code, "name": "Pixel <script>"})
            assert r.status == 200
            body = await r.json()
            assert body["device"]["name"] == "Pixel script"          # cleaned up
            cookie = r.cookies[companion.COOKIE]
            assert cookie["httponly"] and cookie["path"] == "/companion" and cookie["samesite"] == "Strict"
            assert (await p.get("/companion/api/me")).status == 200      # the cookie jar sends it from now on
            # the same code again: spent
            r = await p.post("/companion/api/pair", json={"code": code})
            assert r.status == 401
            # the token is stored only as a hash
            saved = json.loads((Path(comp.path)).read_text(encoding="utf-8"))
            assert len(saved["devices"]) == 1 and cookie.value not in json.dumps(saved)
            assert saved["devices"][0]["hash"] == companion._hash(cookie.value)
            # a code expires after two minutes
            code = comp.new_code()["code"]
            env.t += companion.CODE_TTL_S + 1
            assert comp.pairing_info() is None
            r = await p.post("/companion/api/pair", json={"code": code})
            assert r.status == 401
            # a new code replaces the old one
            old = comp.new_code()["code"]
            new = comp.new_code()["code"]
            if old != new:
                assert (await p.post("/companion/api/pair", json={"code": old})).status == 401
            assert (await p.post("/companion/api/pair", json={"code": new})).status == 200
        finally:
            await p.close()
            await d.close()
    run(go())


def test_code_is_burnt_after_wrong_guesses(env):
    async def go():
        d, comp = await desktop()
        p = await lan(comp)
        try:
            code = comp.new_code()["code"]
            wrong = "000000" if code != "000000" else "111111"
            for _ in range(companion.CODE_MAX_FAILS):
                assert (await p.post("/companion/api/pair", json={"code": wrong})).status == 401
                comp.limit.fails.clear()     # (the address lockout is another test)
            assert comp.pairing is None
            assert (await p.post("/companion/api/pair", json={"code": code})).status == 401
        finally:
            await p.close()
            await d.close()
    run(go())


def test_pairing_is_rate_limited(env):
    async def go():
        d, comp = await desktop()
        p = await lan(comp)
        try:
            code = comp.new_code()["code"]
            comp.pairing["fails"] = -100           # look only at the address lockout here
            wrong = "000000" if code != "000000" else "111111"
            for _ in range(companion.PAIR_IP_FAILS):
                assert (await p.post("/companion/api/pair", json={"code": wrong})).status == 401
            r = await p.post("/companion/api/pair", json={"code": code})
            assert r.status == 429                  # locked out, even with the right code
            env.t += companion.PAIR_IP_WINDOW_S + 1
            r = await p.post("/companion/api/pair", json={"code": comp.new_code()["code"]})
            assert r.status == 200                  # the lockout ends
            # everyone together: at most PAIR_GLOBAL_MAX attempts a minute
            comp.limit = companion.RateLimit()
            for i in range(companion.PAIR_GLOBAL_MAX):
                comp.limit.attempt(f"10.0.0.{i}")
            r = await p.post("/companion/api/pair", json={"code": comp.new_code()["code"]})
            assert r.status == 429
            env.t += companion.PAIR_GLOBAL_WINDOW_S + 1
            r = await p.post("/companion/api/pair", json={"code": comp.new_code()["code"]})
            assert r.status == 200
        finally:
            await p.close()
            await d.close()
    run(go())


def test_revoke_signs_the_phone_out(env):
    async def go():
        d, comp = await desktop()
        p = await lan(comp)
        try:
            dev, token = paired(comp)
            other, token2 = paired(comp, "Tablet")
            assert (await p.get("/companion/api/me", headers=bearer(token))).status == 200
            ws = await p.ws_connect("/companion/ws", headers=bearer(token))
            assert (await ws.receive_json(timeout=5))["type"] == "idle"
            st = await (await d.get("/api/companion")).json()
            assert [x["name"] for x in st["devices"]] == ["Test phone", "Tablet"]
            assert next(x for x in st["devices"] if x["id"] == dev["id"])["connected"] is True
            assert "hash" not in json.dumps(st)
            r = await d.delete(f"/api/companion/devices/{dev['id']}")
            assert r.status == 200 and [x["id"] for x in (await r.json())["devices"]] == [other["id"]]
            msg = await ws.receive(timeout=5)
            assert msg.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED) and ws.close_code == 4401
            assert (await p.get("/companion/api/me", headers=bearer(token))).status == 401
            assert (await p.get("/companion/api/me", headers=bearer(token2))).status == 200
            assert (await d.delete(f"/api/companion/devices/{dev['id']}")).status == 404
            # a phone can also unpair itself
            assert (await p.post("/companion/api/forget", headers=bearer(token2))).status == 200
            assert (await p.get("/companion/api/me", headers=bearer(token2))).status == 401
        finally:
            await p.close()
            await d.close()
    run(go())


# ------------------------------------------------------ who reaches what --

DESKTOP_PATHS = ["/api/settings", "/api/routes", "/api/activities", "/ws", "/static/app.js", "/api/companion",
                 "/api/group", "/api/race"]


def test_lan_listener_serves_only_the_companion(env):
    """From the local network: the phone page and pairing are open, everything else needs a
    device token, and the desktop UI and APIs are not there at all, token or not."""
    async def go():
        d, comp = await desktop()
        p = await lan(comp)
        try:
            for url in ["/companion/", "/companion/static/companion.js", "/companion/static/companion.css",
                        "/companion/i18n.js", "/companion/climb-milestones.js",
                        "/companion/locales/en.json", "/companion/locales/es.json"]:   # + translations, shared modules
                r = await p.get(url)
                assert r.status == 200, url
                assert r.headers["X-Frame-Options"] == "DENY"
            assert (await p.get("/companion/locales/../companion.py")).status in (401, 403, 404)
            assert "Content-Security-Policy" in (await p.get("/companion/")).headers
            r = await p.get("/", allow_redirects=False)
            assert r.status == 302 and r.headers["Location"] == "/companion/"    # never the desktop page
            for url in DESKTOP_PATHS + ["/companion/ws", "/companion/api/route", "/companion/api/me", "/companion/api/nope"]:
                assert (await p.get(url)).status == 401, url
            assert (await p.put("/api/settings", json={"ftp_w": 1})).status == 401
            assert (await p.get("/api/settings", headers=bearer("not-a-token"))).status == 401
            _, token = paired(comp)
            for url in DESKTOP_PATHS:
                assert (await p.get(url, headers=bearer(token))).status == 404, url
            assert (await p.put("/api/companion", json={"enabled": False}, headers=bearer(token))).status in (404, 405)
            # cross-site requests (another page open on the phone) are refused
            r = await p.post("/companion/api/pair", json={"code": "123456"}, headers={"Origin": "http://evil.example"})
            assert r.status == 403
        finally:
            await p.close()
            await d.close()
    run(go())


def test_desktop_server_refuses_other_devices_even_with_a_phone_token(env, monkeypatch):
    """simbici's own server: this computer only (loopback), companion on or off; a phone's
    token opens nothing there."""
    async def go():
        d, comp = await desktop()
        try:
            await comp.set_enabled(True)
            _, token = paired(comp)
            for url in DESKTOP_PATHS:
                assert (await d.get(url)).status == 200 or url == "/ws", url    # loopback: trusted
            monkeypatch.setattr(server, "_is_local", lambda r: False)        # now a device on the network
            for url in DESKTOP_PATHS:
                assert (await d.get(url)).status == 403, url
                assert (await d.get(url, headers=bearer(token), cookies={companion.COOKIE: token})).status == 403, url
            assert (await d.put("/api/companion", json={"enabled": False})).status == 403
            assert (await d.post("/api/companion/pairing")).status == 403
        finally:
            await comp.set_enabled(False)
            await d.close()
    run(go())


def test_listener_starts_and_stops_with_the_setting(env):
    async def go():
        d, comp = await desktop()
        try:
            comp.data["port"] = 0          # any free port
            st = await (await d.get("/api/companion")).json()
            assert st["enabled"] is False and st["listening"] is False and st["urls"] == []
            assert (await d.post("/api/companion/pairing")).status == 409      # off: no codes
            st = await (await d.put("/api/companion", json={"enabled": True})).json()
            assert st["enabled"] and st["listening"]
            port = st["port"]
            assert st["urls"] == [f"http://127.0.0.1:{port}/companion/"]
            st = await (await d.post("/api/companion/pairing")).json()
            assert st["pairing"]["urls"][0].endswith(f"#pair={st['pairing']['code']}")
            async with aiohttp.ClientSession() as s:
                async with s.get(f"http://127.0.0.1:{port}/companion/") as r:
                    assert r.status == 200
                async with s.get(f"http://127.0.0.1:{port}/api/settings") as r:
                    assert r.status == 401
                st = await (await d.put("/api/companion", json={"enabled": False})).json()
                assert not st["listening"] and st["pairing"] is None
                with pytest.raises(aiohttp.ClientConnectionError):
                    async with s.get(f"http://127.0.0.1:{port}/companion/") as r:
                        pass
            assert json.loads(comp.path.read_text(encoding="utf-8"))["enabled"] is False
            # a port in use: an error to show, not a crash
            with socket.socket() as busy:
                busy.bind(("127.0.0.1", 0))
                busy.listen()
                comp.data["port"] = busy.getsockname()[1]
                st = await (await d.put("/api/companion", json={"enabled": True})).json()
                assert st["enabled"] and not st["listening"] and "could not listen" in st["error"]
            await comp.set_enabled(False)
        finally:
            await d.close()
    run(go())


def test_enabled_companion_starts_with_simbici(env, tmp_path):
    (tmp_path / "companion.json").write_text(json.dumps({"enabled": True, "port": 0, "devices": []}), encoding="utf-8")

    async def go():
        d, comp = await desktop()
        try:
            assert comp.bound is not None and comp.bound[0] == "127.0.0.1"
        finally:
            await d.close()
        assert comp.bound is None            # stopped with the app
    run(go())


# --------------------------------------------------------- ride control --

async def start_ride(d, comp, workout=None, mode="sim"):
    core = d.server.app[server.CORE]
    form = aiohttp.FormData()
    form.add_field("file", ROUTE.read_bytes(), filename=ROUTE.name, content_type="application/octet-stream")
    route = await (await d.post("/api/routes", data=form)).json()
    await core.command({"cmd": "start_route", "route_id": route["id"], "workout_id": workout, "mode": mode})
    await core.command({"cmd": "resume"})
    return core, core.session


async def ack(ws, cmd):
    while True:
        m = await ws.receive_json(timeout=5)
        if m["type"] == "ack" and m["cmd"] == cmd:
            return m


def test_phone_commands_drive_the_ride(env):
    async def go():
        d, comp = await desktop()
        p = await lan(comp)
        try:
            core, s = await start_ride(d, comp, mode="erg")
            desk = await d.ws_connect("/ws")             # the computer's page sees what the phone did
            _, token = paired(comp)
            ws = await p.ws_connect("/companion/ws", headers=bearer(token))
            first = await ws.receive_json(timeout=5)
            assert first["type"] == "state" and first["state"] == "riding" and first["gear"] == s.gear
            assert {"power", "hr", "cadence", "speed_kmh", "grade", "elapsed", "distance", "route_length"} <= set(first)

            g = s.gear
            await ws.send_json({"cmd": "shift", "delta": 1})
            assert (await ack(ws, "shift"))["ok"] and s.gear == g + 1
            await ws.send_json({"cmd": "shift", "delta": -5})       # one gear per tap, whatever is sent
            await ack(ws, "shift")
            assert s.gear == g

            w = s.erg_watts
            await ws.send_json({"cmd": "adjust", "delta": 1})
            assert (await ack(ws, "adjust"))["message"] == f"ERG {round(w + 10)} W" and s.erg_watts == w + 10
            await ws.send_json({"cmd": "erg"})
            await ack(ws, "erg")
            assert s.mode == "sim"
            await ws.send_json({"cmd": "adjust", "delta": 1})
            assert (await ack(ws, "adjust"))["ok"] is False          # nothing to adjust without ERG

            await ws.send_json({"cmd": "pause"})
            await ack(ws, "pause")
            assert s.state == "paused"
            await ws.send_json({"cmd": "lap"})
            await ack(ws, "lap")
            await ws.send_json({"cmd": "resume"})
            await ack(ws, "resume")
            assert s.state == "riding" and len(s.markers) == 1

            await ws.send_json({"cmd": "skip"})
            assert (await ack(ws, "skip"))["ok"] is False             # not a workout
            await ws.send_json({"cmd": "format_disk"})
            assert (await ack(ws, "format_disk"))["ok"] is False

            await ws.send_json({"cmd": "end"})
            assert (await ack(ws, "end"))["ok"] is False and core.session is s      # needs the confirm
            await ws.send_json({"cmd": "end", "confirm": True})
            assert (await ack(ws, "end"))["ok"] and core.session is None
            seen = set()
            while "finished" not in seen:
                m = await desk.receive_json(timeout=5)
                seen.add(m["type"])
                if m["type"] == "control":
                    assert m["button"] == "phone"
                if m["type"] == "finished":
                    assert m["summary"]["markers"][0]["distance_m"] >= 0
            assert "control" in seen
            m = await ws.receive_json(timeout=5)
            while m["type"] != "idle":
                m = await ws.receive_json(timeout=5)
            await ws.send_json({"cmd": "shift", "delta": 1})
            assert (await ack(ws, "shift"))["ok"] is False             # no ride
            await ws.close()
            await desk.close()
        finally:
            await p.close()
            await d.close()
    run(go())


def test_phone_workout_controls(env):
    async def go():
        d, comp = await desktop()
        p = await lan(comp)
        try:
            core, s = await start_ride(d, comp, workout="builtin-vo2max-5x3")
            _, token = paired(comp)
            ws = await p.ws_connect("/companion/ws", headers=bearer(token))
            st = await ws.receive_json(timeout=5)
            assert st["workout"]["index"] == 0 and st["workout"]["target_w"] and st["workout"]["remaining"] > 0
            await ws.send_json({"cmd": "adjust", "delta": 1})
            assert (await ack(ws, "adjust"))["message"] == "Intensity 105%" and s.workout_scale == 1.05
            await ws.send_json({"cmd": "adjust", "delta": -1})
            await ack(ws, "adjust")
            assert s.workout_scale == 1.0
            i0 = s.workout.at(s.workout_t)[0]
            await ws.send_json({"cmd": "skip"})
            assert (await ack(ws, "skip"))["ok"]
            assert s.workout.at(s.workout_t)[0] == i0 + 1
            await ws.send_json({"cmd": "erg"})
            await ack(ws, "erg")
            assert s.workout_erg is False
            await ws.close()
        finally:
            await p.close()
            await d.close()
    run(go())


def test_phone_commands_are_rate_limited(env, monkeypatch):
    async def go():
        d, comp = await desktop()
        p = await lan(comp)
        try:
            core, s = await start_ride(d, comp)
            _, token = paired(comp)
            ws = await p.ws_connect("/companion/ws", headers=bearer(token))
            await ws.receive_json(timeout=5)
            for _ in range(companion.CMD_PER_S * 2):
                await ws.send_json({"cmd": "lap"})
            await ws.send_json({"cmd": "pause"})
            for _ in range(companion.CMD_PER_S):
                await ack(ws, "lap")
            await asyncio.sleep(0.3)                  # the rest of that second's burst is dropped
            assert len(s.markers) == companion.CMD_PER_S and s.state == "riding"
            env.t += 1.1       # the next second: commands go through again
            await ws.send_json({"cmd": "pause"})
            await ack(ws, "pause")
            assert s.state == "paused"
            await ws.close()
        finally:
            await p.close()
            await d.close()
    run(go())


def test_phone_route_and_standings(env, monkeypatch):
    async def go():
        d, comp = await desktop()
        p = await lan(comp)
        try:
            core, s = await start_ride(d, comp)
            _, token = paired(comp)
            r = await p.get("/companion/api/route", headers=bearer(token))
            route = await r.json()
            assert route["id"] == s.route.id and 2 <= len(route["points"]) <= 502
            assert route["points"][-1][3] == pytest.approx(s.route.length, abs=0.1)
            # a group ride: the riders on our road come with the state
            monkeypatch.setattr(core, "riding_with", lambda snap: [{"name": "Ann", "gap_m": 12.0, "wkg": 3.1, "distance": 40.0}])
            st = comp.state()
            assert st["group"] == [{"name": "Ann", "gap_m": 12.0, "wkg": 3.1, "d": 40}]
            assert len(json.dumps(st)) < 2000           # small: about once a second over Wi-Fi
            # the climb and the climb milestones setting, for the phone's milestone toasts
            assert "climb" in st and st["climb_milestones"] == "visual" and st["climb_milestones_every"] == 10
            core.settings.update({"climb_milestones": "off"})
            assert comp.state()["climb_milestones"] == "off"
        finally:
            await p.close()
            await d.close()
    run(go())
