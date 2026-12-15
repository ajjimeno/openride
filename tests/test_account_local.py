"""This simbici signed in to a simbici accounts service (account.py, the /api/account
routes of server.py) and the token going only to race servers that use that service
(race/client.py)."""
import asyncio
import json
import stat
import sys
from urllib.parse import parse_qs, urlsplit

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from simbici import names
import simbici.server as server
from simbici import account as accounts
from simbici.race.auth import Identity, bearer
from simbici.race.client import RaceController, RemoteRaceClient
from simbici.race.hub import RaceError, RaceHub
from simbici.race.profiles import JsonProfileStore, RiderProfile

from test_race_hub import flat_route

TOKEN = "app-token-" + "a" * 30
ME = RiderProfile(id="local-1", name="Ann", weight_kg=70, ftp_w=245)


def fake_accounts(seen):
    """The accounts service's side of the flow: a code for a token, and revoking it."""
    async def token(request):
        d = await request.json()
        seen.append(("token", d))
        if d.get("code") != "the-code-123" or not d.get("redirect_uri", "").endswith("/api/account/callback"):
            return web.json_response({"error": "that code is not valid"}, status=400)
        return web.json_response({"token": TOKEN, "id": "acct-7", "name": "Ann Account", "expires_at": 4e9})

    async def revoke(request):
        seen.append(("revoke", request.headers.get("Authorization")))
        return web.Response(status=204)
    app = web.Application()
    app.router.add_post("/api/connect/token", token)
    app.router.add_post("/api/token/revoke", revoke)
    return app


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("SIMBICI_HOME", str(tmp_path))
    return tmp_path


def test_authorize_url_needs_an_address_and_this_computer(home):
    with pytest.raises(accounts.AccountError):
        accounts.authorize_url("", "127.0.0.1:8765")
    with pytest.raises(accounts.AccountError):
        accounts.authorize_url("https://acc.example", "192.168.1.5:8765")       # a tablet: no
    url = accounts.authorize_url("https://acc.example/", "localhost:8765")
    p = urlsplit(url)
    q = parse_qs(p.query)
    assert url.startswith("https://acc.example" + names.wire("/connect/simbici") + "?")
    assert q["redirect_uri"] == ["http://localhost:8765/api/account/callback"]
    assert accounts.take_state(q["state"][0]) == ("http://localhost:8765/api/account/callback", "https://acc.example")
    assert accounts.take_state(q["state"][0]) is None                           # once
    assert accounts.clean_url("ftp://x") == "" and accounts.clean_url("https://a.b/path") == ""


def test_sign_in_and_out_through_the_local_server(home):
    async def go():
        seen = []
        acc_srv = TestServer(fake_accounts(seen))
        await acc_srv.start_server()
        acc_url = str(acc_srv.make_url("")).rstrip("/")
        c = TestClient(TestServer(server.make_app(sim=True)))
        await c.start_server()
        try:
            await c.put("/api/settings", json={"accounts_url": acc_url})
            assert (await (await c.get("/api/account")).json()) == {
                "configured": True, "url": acc_url, "signed_in": False, "name": "", "id": ""}
            r = await c.get("/api/account/connect", allow_redirects=False)
            assert r.status == 302
            loc = urlsplit(r.headers["Location"])
            q = parse_qs(loc.query)
            assert f"{loc.scheme}://{loc.netloc}" == acc_url and loc.path == names.wire("/connect/simbici")
            redirect, state = q["redirect_uri"][0], q["state"][0]
            assert urlsplit(redirect).path == "/api/account/callback"
            # the accounts service sends the browser back with a one-time code
            r = await c.get(f"/api/account/callback?code=the-code-123&state={state}", allow_redirects=False)
            assert r.status == 302 and r.headers["Location"] == "/?account=connected"
            assert seen[0] == ("token", {"code": "the-code-123", "redirect_uri": redirect})
            st = await (await c.get("/api/account")).json()
            assert st["signed_in"] and st["name"] == "Ann Account" and st["id"] == "acct-7"
            for url in ("/api/account", "/api/settings", "/api/race"):
                assert TOKEN not in await (await c.get(url)).text(), url
            f = home / "account.json"
            assert json.loads(f.read_text(encoding="utf-8"))["token"] == TOKEN
            if sys.platform != "win32":  # POSIX file modes: Windows has none
                assert stat.S_IMODE(f.stat().st_mode) == 0o600
            # a replayed or forged callback
            r = await c.get(f"/api/account/callback?code=the-code-123&state={state}", allow_redirects=False)
            assert r.status == 400
            # declined at the service
            r = await c.get("/api/account/connect", allow_redirects=False)
            st2 = parse_qs(urlsplit(r.headers["Location"]).query)["state"][0]
            r = await c.get(f"/api/account/callback?error=access_denied&state={st2}", allow_redirects=False)
            assert r.headers["Location"] == "/?account=denied"
            # another accounts address in settings: not signed in there
            await c.put("/api/settings", json={"accounts_url": "https://other.example"})
            assert not (await (await c.get("/api/account")).json())["signed_in"]
            await c.put("/api/settings", json={"accounts_url": acc_url})
            out = await (await c.delete("/api/account")).json()
            assert not out["signed_in"] and not f.exists()
            assert ("revoke", f"Bearer {TOKEN}") in seen
        finally:
            await c.close()
            await acc_srv.close()
    asyncio.run(go())


class StubAccountsAuth:
    """A race server's AccountsAuth without the network: knows one token."""
    kind = "accounts"

    def __init__(self):
        self.seen = []

    async def authenticate(self, request_or_hello, fresh=False):
        tok = bearer(request_or_hello)
        self.seen.append(tok)
        return Identity("acct-7", "Ann Account", True) if tok == TOKEN else None


def test_race_server_with_accounts_gets_the_token_only_if_it_is_its_service(tmp_path):
    async def go():
        auth = StubAccountsAuth()
        hub = RaceHub(tmp_path / "srv", JsonProfileStore(tmp_path / "p.json"), create_key="k", auth=auth,
                      accounts_url="https://acc.example")
        hub.routes.save(flat_route())
        srv = TestClient(TestServer(hub.app()))
        await srv.start_server()
        signed_in = {"url": "https://acc.example", "token": TOKEN, "id": "acct-7", "name": "Ann Account"}
        who = [None]

        def ctl_for(name):
            (tmp_path / name).mkdir()
            return RaceController(RemoteRaceClient(str(srv.make_url("")).rstrip("/"), "k"),
                                  tmp_path / name / "race_tokens.json", lambda: ME, account=lambda: who[0])
        try:
            ctl = ctl_for("a")
            eid = (await ctl.create_event({"name": "Club race", "route_id": "abcdef12", "start_in_s": 3600}))["event"]["id"]
            with pytest.raises(RaceError) as e:                           # not signed in
                await ctl.signup(eid)
            assert e.value.status == 401 and "sign in" in e.value.message
            who[0] = {**signed_in, "url": "https://evil.example"}            # signed in elsewhere
            with pytest.raises(RaceError) as e:
                await ctl.signup(eid)
            assert e.value.status == 401 and "https://acc.example" in e.value.message
            assert TOKEN not in auth.seen                                  # never sent to the wrong service
            who[0] = signed_in
            entry = await ctl.signup(eid)
            assert entry["entry"]["id"] == "acct-7" and entry["entry"]["name"] == "Ann Account"
            assert ctl.rider_id() == "acct-7" and TOKEN in auth.seen
            assert (await ctl.get_event(eid))["me"]["signed_up"]
            assert (await ctl.whoami())["id"] == "acct-7"
            assert (await ctl.server())["auth"] == "accounts"
            # a private ride needs the sign-in too
            ctl2 = ctl_for("b")
            who[0] = None
            with pytest.raises(RaceError) as e:
                await ctl2.create_event({"name": "Friends", "route_id": "abcdef12", "start_in_s": 3600,
                                         "visibility": "private"})
            assert e.value.status == 401
            await ctl.close()
            await ctl2.close()
        finally:
            await srv.close()
    asyncio.run(go())
