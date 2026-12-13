"""Uploads to Strava and intervals.icu, against a local fake of both services."""
import asyncio
import base64
import json
import time
from urllib.parse import parse_qs, urlparse

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

import openride.server as server
from openride import upload as up
from openride.config import Settings

AID = "20261201-080000"


class FakeServices:
    """Just enough of Strava's OAuth + uploads API and intervals.icu's upload endpoint."""

    def __init__(self):
        self.calls = []
        self.duplicate = False
        self.polls = 0
        app = web.Application()
        app.router.add_post("/oauth/token", self.token)
        app.router.add_post("/api/v3/uploads", self.strava_upload)
        app.router.add_get("/api/v3/uploads/{id}", self.strava_poll)
        app.router.add_post("/api/v1/athlete/{id}/activities", self.intervals)
        self.app = app

    async def token(self, request):
        f = await request.post()
        self.calls.append(("token", dict(f)))
        if f["client_secret"] != "sec":
            return web.json_response({"message": "Bad Request"}, status=400)
        n = len([c for c in self.calls if c[0] == "token"])
        return web.json_response({"access_token": f"acc{n}", "refresh_token": f"ref{n}", "expires_at": int(time.time()) + 21600,
                                  "scope": "read,activity:write", "athlete": {"firstname": "Ada", "lastname": "L"}})

    async def strava_upload(self, request):
        assert request.headers["Authorization"].startswith("Bearer acc")
        f = await request.post()
        self.calls.append(("upload", {k: (v if isinstance(v, str) else v.file.read().decode()) for k, v in f.items()}))
        if self.duplicate:
            return web.json_response({"id": 7, "status": "There was an error processing your activity.",
                                      "error": f"{AID}.tcx duplicate of activity 123456789", "activity_id": None}, status=201)
        return web.json_response({"id": 7, "status": "Your activity is still being processed.", "error": None, "activity_id": None}, status=201)

    async def strava_poll(self, request):
        self.polls += 1
        done = self.polls >= 2
        return web.json_response({"id": 7, "error": None, "activity_id": 987654321 if done else None,
                                  "status": "Your activity is ready." if done else "processing"})

    async def intervals(self, request):
        auth = base64.b64decode(request.headers["Authorization"].split()[1]).decode()
        if auth != "API_KEY:icu-key":
            return web.json_response({"status": 401}, status=401)
        f = await request.post()
        self.calls.append(("intervals", {"athlete": request.match_info["id"], **dict(request.query),
                                         "file": f["file"].file.read().decode()}))
        return web.json_response({"icu_athlete_id": "i42", "id": "i777", "activities": [{"id": "i777"}]})


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENRIDE_HOME", str(tmp_path))
    acts = tmp_path / "activities"
    acts.mkdir()
    (acts / f"{AID}.json").write_text(json.dumps({"summary": {
        "id": AID, "route_id": "r", "route_name": "Mt Hotham", "workout": "Zone 2 – 2 Hours",
        "segments": [{"name": "The climb", "category": "HC", "length_m": 29300, "avg_grade": 4.5,
                      "time_s": 5410, "avg_power": 210, "pr": True, "pb_s": 5500}]}, "samples": []}))
    (acts / f"{AID}.tcx").write_text("<TrainingCenterDatabase/>")
    return tmp_path


async def fake(monkeypatch):
    svc = FakeServices()
    c = TestClient(TestServer(svc.app))
    await c.start_server()
    base = str(c.make_url("")).rstrip("/")
    monkeypatch.setattr(up, "STRAVA_API", base)
    monkeypatch.setattr(up, "INTERVALS_API", base)
    return svc, c


def settings():
    s = Settings()
    s.strava_client_id, s.strava_client_secret, s.intervals_api_key = "123", "sec", "icu-key"
    return s


def test_describe_lists_climbs_and_prs():
    name, desc = up.describe({"route_name": "Mt Hotham", "workout": "Z2", "segments": [
        {"name": "The climb", "category": "HC", "length_m": 29300, "avg_grade": 4.5, "time_s": 5410, "avg_power": 210,
         "pr": True, "pb_s": 5500}]})
    assert name == "Z2 on Mt Hotham"
    assert "The climb (HC, 29.3 km @ 4.5%): 1:30:10, 210 W 🏆 PR" in desc and "openride" in desc


def test_intervals_upload(env, monkeypatch):
    async def go():
        svc, c = await fake(monkeypatch)
        try:
            res = await up.upload_activity(settings(), AID, "intervals")
            assert res["url"] == "https://intervals.icu/activities/i777"
            call = svc.calls[-1][1]
            assert call["athlete"] == "0" and call["external_id"] == f"openride-{AID}"
            assert call["name"] == "Zone 2 – 2 Hours on Mt Hotham" and call["file"] == "<TrainingCenterDatabase/>"
            saved = json.loads((env / "activities" / f"{AID}.json").read_text())["summary"]["uploads"]["intervals"]
            assert saved["id"] == "i777"
            bad = settings(); bad.intervals_api_key = "nope"
            with pytest.raises(up.UploadError, match="API key"):
                await up.upload_activity(bad, AID, "intervals")
        finally:
            await c.close()
    asyncio.run(go())


def test_strava_oauth_refresh_upload_and_duplicate(env, monkeypatch):
    async def go():
        svc, c = await fake(monkeypatch)
        try:
            s = settings()
            with pytest.raises(up.UploadError, match="isn't connected"):
                await up.upload_activity(s, AID, "strava")
            url = up.strava_authorize_url("123", "http://127.0.0.1:8765/api/strava/callback")
            q = parse_qs(urlparse(url).query)
            assert q["scope"] == ["activity:write,read,read_all,activity:read_all"] and q["client_id"] == ["123"]
            assert up.check_state(q["state"][0]) and not up.check_state(q["state"][0])   # single use
            tok = await up.strava_exchange(s, "the-code")
            assert tok["athlete"] == "Ada L" and up.strava_token()["refresh_token"] == "ref1"
            # an expired token is refreshed first, and the rotated refresh token kept
            t = up.strava_token(); t["expires_at"] = int(time.time()) - 10; up._save_token(t)
            res = await up.upload_strava(s, b"<x/>", "n", "d", f"openride-{AID}", poll_s=0.01)
            assert res == {"id": "987654321", "url": "https://www.strava.com/activities/987654321", "duplicate": False}
            assert [c[1]["grant_type"] for c in svc.calls if c[0] == "token"] == ["authorization_code", "refresh_token"]
            assert up.strava_token()["refresh_token"] == "ref2"
            sent = [c[1] for c in svc.calls if c[0] == "upload"][-1]
            assert sent["sport_type"] == "VirtualRide" and sent["trainer"] == "1" and sent["data_type"] == "tcx"
            svc.duplicate = True
            res = await up.upload_activity(s, AID, "strava")
            assert res["duplicate"] and res["id"] == "123456789"
            bad = settings(); bad.strava_client_secret = "wrong"
            with pytest.raises(up.UploadError):
                await up.strava_exchange(bad, "x")
        finally:
            await c.close()
    asyncio.run(go())


def test_upload_endpoints(env, monkeypatch):
    async def go():
        svc, fc = await fake(monkeypatch)
        c = TestClient(TestServer(server.make_app(sim=True)))
        await c.start_server()
        try:
            assert (await (await c.get("/api/strava")).json()) == {"configured": False, "connected": False, "athlete": ""}
            assert (await c.get("/api/strava/connect", allow_redirects=False)).status == 400
            await c.put("/api/settings", json={"strava_client_id": "123", "strava_client_secret": "sec",
                                               "intervals_api_key": "icu-key", "auto_upload_strava": True})
            r = await c.get("/api/strava/connect", allow_redirects=False)
            assert r.status == 302
            loc = urlparse(r.headers["Location"])
            q = parse_qs(loc.query)
            assert q["redirect_uri"][0].endswith("/api/strava/callback")
            # Strava sends the rider back with a code
            r = await c.get(f"/api/strava/callback?code=abc&scope=read,activity:write&state={q['state'][0]}", allow_redirects=False)
            assert r.status == 302 and r.headers["Location"] == "/?strava=connected"
            assert (await (await c.get("/api/strava")).json())["athlete"] == "Ada L"
            assert (await c.get("/api/strava/callback?code=abc&state=forged", allow_redirects=False)).status == 400
            assert (await c.get("/api/strava/callback?error=access_denied", allow_redirects=False)).headers["Location"] == "/?strava=denied"
            r = await c.post(f"/api/activities/{AID}/upload", json={"service": "intervals"})
            assert r.status == 200 and (await r.json())["id"] == "i777"
            r = await c.post("/api/activities/../../x/upload", json={"service": "intervals"})
            assert r.status in (400, 404)
            r = await c.post(f"/api/activities/{AID}/upload", json={"service": "myspace"})
            assert r.status == 400 and "unknown service" in (await r.json())["error"]
            summary = (await (await c.get("/api/activities")).json())[0]
            assert summary["uploads"]["intervals"]["url"].endswith("i777")
            await c.delete("/api/strava")
            assert not (await (await c.get("/api/strava")).json())["connected"]
        finally:
            await c.close()
            await fc.close()
    asyncio.run(go())
