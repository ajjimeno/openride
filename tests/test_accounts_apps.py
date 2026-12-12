"""Apps acting for a rider: openride on their computer connects through /connect/openride,
trades a one-time code for an app token, and race servers check that token through
/api/introspect. Same harness as test_accounts.py (in-memory mail, a fake clock)."""
import re
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest

from openride.accounts import db
from openride.accounts.app import INTROSPECT_HEADER, app_redirect
from test_accounts import GOOD, Env, run   # noqa: F401  (Env is used through run)

CB = "http://127.0.0.1:8765/api/account/callback"
STATE = "state-abc_123"
KEY = "race-servers-share-this-key-0123456789"


def connect_url(redirect=CB, state=STATE):
    return "/connect/openride?" + urlencode({"redirect_uri": redirect, "state": state})


async def approve(e, c=None, decision="allow", redirect=CB, state=STATE):
    """Open the approval page and press a button. Returns the redirect's query."""
    c = c or e.c
    page = await c.get(connect_url(redirect, state))
    assert page.status == 200
    csrf = re.search(r'name="csrf" value="([^"]+)"', await page.text()).group(1)
    r = await c.post("/connect/openride", data={"csrf": csrf, "redirect_uri": redirect, "state": state,
                                                "decision": decision}, allow_redirects=False)
    assert r.status == 303, await r.text()
    loc = r.headers["Location"]
    assert loc.startswith(redirect + "?")
    return {k: v[0] for k, v in parse_qs(urlsplit(loc).query).items()}


async def connected(e, c=None):
    """A logged-in rider who connected openride: (token, exchange answer)."""
    q = await approve(e, c)
    r = await e.c.post("/api/connect/token", json={"code": q["code"], "redirect_uri": CB})
    assert r.status == 200
    d = await r.json()
    return d["token"], d


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


# ------------------------------------------------------------- redirect_uri --
@pytest.mark.parametrize("uri", [
    "http://127.0.0.1:8765/api/account/callback", "http://localhost:1/api/account/callback",
    "http://[::1]:65535/api/account/callback", "http://127.0.0.1:51234/api/account/callback"])
def test_loopback_callbacks_on_any_port_are_accepted(uri):
    assert app_redirect(uri) == uri


@pytest.mark.parametrize("uri", [
    "https://127.0.0.1:8765/api/account/callback", "http://evil.example:8765/api/account/callback",
    "http://127.0.0.1:8765/api/other", "http://127.0.0.1:8765/api/account/callback?x=1",
    "http://127.0.0.1:8765/api/account/callback#f", "http://user@127.0.0.1:8765/api/account/callback",
    "http://127.0.0.1@evil.example:80/api/account/callback", "http://127.0.0.1/api/account/callback",
    "http://127.0.0.1:0/api/account/callback", "http://127.0.0.1:99999/api/account/callback",
    "http://127.0.0.2:8765/api/account/callback", "http://127.0.0.1.evil.example:8765/api/account/callback",
    "javascript:alert(1)", "", "http://localhost:8765/api/account/callback/", 42])
def test_other_callbacks_are_refused(uri):
    assert app_redirect(uri) is None


def test_bad_links_get_a_400_page(tmp_path):
    async def test(e):
        await e.register()
        await e.login()
        for url in (connect_url("https://127.0.0.1:8765/api/account/callback"), connect_url(state="short"),
                    connect_url(state="has spaces in it"), "/connect/openride"):
            assert (await e.c.get(url)).status == 400, url
    run(test, tmp_path)


# ------------------------------------------------------------------- flow --
def test_connect_log_in_first_then_come_back(tmp_path):
    async def test(e):
        await e.register()
        r = await e.c.get(connect_url(), allow_redirects=False)
        assert r.status == 303 and r.headers["Location"] == "/login"
        r = await e.login()
        back = urlsplit(r.headers["Location"])                     # back to the approval after logging in
        assert back.path == "/connect/openride" and parse_qs(back.query) == {"redirect_uri": [CB], "state": [STATE]}
        page = await e.c.get(connect_url())
        text = await page.text()
        assert "Allow openride on this computer" in text and "not your email" in text and "port 8765" in text
        assert "rider@example.com" not in text
        csp = page.headers["Content-Security-Policy"]
        assert "form-action 'self' http://127.0.0.1:* http://localhost:* http://[::1]:*" in csp
        assert "form-action 'self';" in (await e.c.get("/account")).headers["Content-Security-Policy"]   # only there
        q = await approve(e)
        assert q["state"] == STATE and len(q["code"]) >= 40
        r = await e.c.post("/api/connect/token", json={"code": q["code"], "redirect_uri": CB})
        d = await r.json()
        assert r.status == 200 and set(d) == {"token", "id", "name", "expires_at"}
        assert d["id"] == f"acct-{e.user()['id']}" and d["name"] == "Ada Rider"
        assert d["expires_at"] == int(e.clock.t) + 180 * 86400
        stored = e.acc.store.db.execute("SELECT token_hash FROM app_tokens").fetchone()[0]
        assert d["token"] not in stored                            # kept hashed
        assert "App connected" in await (await e.c.get("/account/security")).text()
        assert (await e.login()).headers["Location"] == "/account"     # the way back is used once
    run(test, tmp_path)


def test_a_forged_next_is_ignored(tmp_path):
    async def test(e):
        await e.register()
        for bad in ("https://evil.example/", "//evil.example/connect/openride", "/account/security",
                    "/connect/openride?" + urlencode({"redirect_uri": "http://evil.example:80/api/account/callback",
                                                      "state": STATE})):
            e.c.session.cookie_jar.update_cookies({"openride_next": bad})
            assert (await e.login()).headers["Location"] == "/account", bad
            await e.post("/logout", form_at="/account")
    run(test, tmp_path)


def test_approving_needs_the_form_token_and_cancel_says_no(tmp_path):
    async def test(e):
        await e.register()
        await e.login()
        r = await e.c.post("/connect/openride", data={"csrf": "x" * 30, "redirect_uri": CB, "state": STATE,
                                                      "decision": "allow"}, allow_redirects=False)
        assert r.status == 403 and e.count("app_codes") == 0
        other = await e.browser()                                  # not logged in: to the login page
        r = await other.post("/connect/openride", data={"redirect_uri": CB, "state": STATE, "decision": "allow"},
                             allow_redirects=False)
        assert r.status == 303 and r.headers["Location"] == "/login"
        q = await approve(e, decision="deny")
        assert q == {"error": "access_denied", "state": STATE} and e.count("app_codes") == 0
    run(test, tmp_path)


def test_codes_work_once_for_their_own_callback_and_expire(tmp_path):
    async def test(e):
        await e.register()
        await e.login()
        q = await approve(e)
        other_port = "http://127.0.0.1:9999/api/account/callback"
        r = await e.c.post("/api/connect/token", json={"code": q["code"], "redirect_uri": other_port})
        assert r.status == 400 and "error" in await r.json()
        r = await e.c.post("/api/connect/token", json={"code": q["code"], "redirect_uri": CB})
        assert r.status == 400                                     # a mismatch used it up
        q = await approve(e)
        assert (await e.c.post("/api/connect/token", json={"code": q["code"], "redirect_uri": CB})).status == 200
        assert (await e.c.post("/api/connect/token", json={"code": q["code"], "redirect_uri": CB})).status == 400
        q = await approve(e)
        e.clock.t += db.APP_CODE_TTL_S + 1
        assert (await e.c.post("/api/connect/token", json={"code": q["code"], "redirect_uri": CB})).status == 400
        for body in ({}, {"code": 5}, "nope", {"code": "x" * 500, "redirect_uri": CB}):
            assert (await e.c.post("/api/connect/token", json=body)).status == 400
    run(test, tmp_path)


def test_api_me_and_revoking_from_the_app(tmp_path):
    async def test(e):
        await e.register()
        await e.login()
        token, _ = await connected(e)
        anon = await e.browser()                                   # no cookies: only the token counts
        r = await anon.get("/api/me", headers=bearer(token))
        d = await r.json()
        assert r.status == 200 and d == {"id": f"acct-{e.user()['id']}", "name": "Ada Rider",
                                         "email_verified": True, "created": e.user()["created_at"]}
        assert "rider@example.com" not in await r.text()
        for h in ({}, {"Authorization": "Bearer nope"}, bearer("x" * 43), {"Authorization": token}):
            r = await anon.get("/api/me", headers=h)
            assert r.status == 401 and "error" in await r.json()
        assert (await anon.post("/api/token/revoke", headers=bearer(token))).status == 204
        assert (await anon.get("/api/me", headers=bearer(token))).status == 401
        assert (await anon.post("/api/token/revoke", headers=bearer(token))).status == 204    # again: the same
        assert "App disconnected" in await (await e.c.get("/account/security")).text()
    run(test, tmp_path)


def test_app_tokens_expire_and_last_use_is_recorded(tmp_path):
    async def test(e):
        await e.register()
        await e.login()
        token, _ = await connected(e)
        used = lambda: e.acc.store.db.execute("SELECT last_used_at FROM app_tokens").fetchone()[0]   # noqa: E731
        assert used() is None
        await e.c.get("/api/me", headers=bearer(token))
        assert used() == int(e.clock.t)
        e.clock.t += 60
        await e.c.get("/api/me", headers=bearer(token))
        assert used() == int(e.clock.t) - 60                       # written down every few minutes, not every call
        e.clock.t += 180 * 86400
        assert (await e.c.get("/api/me", headers=bearer(token))).status == 401
        assert not e.acc.store.app_tokens(e.user()["id"])
        e.clock.t += 31 * 86400
        e.acc.store.purge()
        assert e.count("app_tokens") == 0
    run(test, tmp_path)


def test_introspection_needs_the_key_and_is_not_a_use(tmp_path):
    async def test(e):
        await e.register()
        await e.login()
        token, _ = await connected(e)
        r = await e.c.post("/api/introspect", json={"token": token}, headers={INTROSPECT_HEADER: KEY})
        assert r.status == 404                                     # no key set: switched off
        e.acc.cfg.introspect_key = KEY
        for h in ({}, {INTROSPECT_HEADER: "wrong"}, {INTROSPECT_HEADER: KEY + "x"}):
            assert (await e.c.post("/api/introspect", json={"token": token}, headers=h)).status == 403
        r = await e.c.post("/api/introspect", json={"token": token}, headers={INTROSPECT_HEADER: KEY})
        assert await r.json() == {"active": True, "id": f"acct-{e.user()['id']}", "name": "Ada Rider", "verified": True}
        assert "rider@example.com" not in await r.text()
        assert e.acc.store.db.execute("SELECT last_used_at FROM app_tokens").fetchone()[0] is None
        for bad in ("nope", "x" * 43, None, 7):
            r = await e.c.post("/api/introspect", json={"token": bad}, headers={INTROSPECT_HEADER: KEY})
            assert await r.json() == {"active": False}
        e.acc.store.revoke_app_token(token)
        r = await e.c.post("/api/introspect", json={"token": token}, headers={INTROSPECT_HEADER: KEY})
        assert await r.json() == {"active": False}
    run(test, tmp_path)


def test_introspection_key_comes_from_the_environment():
    from openride.accounts.app import Config
    assert Config.from_env({"OPENRIDE_ACCOUNTS_INTROSPECT_KEY": " k1 "}).introspect_key == "k1"
    assert KEY not in repr(Config(introspect_key=KEY))


def test_wrong_introspection_keys_are_slowed_down(tmp_path):
    async def test(e):
        e.acc.cfg.introspect_key = KEY
        for _ in range(10):
            await e.c.post("/api/introspect", json={"token": "t"}, headers={INTROSPECT_HEADER: "wrong"})
        r = await e.c.post("/api/introspect", json={"token": "t"}, headers={INTROSPECT_HEADER: KEY})
        assert r.status == 429                                     # even the right key, for a while
        e.clock.t += 901
        assert (await e.c.post("/api/introspect", json={"token": "t"}, headers={INTROSPECT_HEADER: KEY})).status == 200
    run(test, tmp_path)


def test_api_limits(tmp_path):
    async def test(e):
        for _ in range(20):
            await e.c.get("/api/me", headers=bearer("y" * 43))
        assert (await e.c.get("/api/me", headers=bearer("y" * 43))).status == 429     # guessing tokens stops
        for _ in range(20):
            await e.c.post("/api/connect/token", json={"code": "z" * 43, "redirect_uri": CB})
        assert (await e.c.post("/api/connect/token", json={"code": "z" * 43, "redirect_uri": CB})).status == 429
    run(test, tmp_path)


def test_api_calls_per_minute_are_limited(tmp_path):
    async def test(e):
        await e.register()
        await e.login()
        token, _ = await connected(e)
        codes = [(await e.c.get("/api/me", headers=bearer(token))).status for _ in range(121)]
        assert codes[:120] == [200] * 120 and codes[120] == 429
    run(test, tmp_path)


# ------------------------------------------------------- what ends an app --
def test_logging_out_everywhere_keeps_apps_but_a_new_password_ends_them(tmp_path):
    async def test(e):
        await e.register()
        await e.login()
        token, _ = await connected(e)
        await e.post("/logout/everywhere", form_at="/account")
        assert (await e.c.get("/api/me", headers=bearer(token))).status == 200
        await e.login()
        r = await e.post("/account/password", current=GOOD, password="brand-new-mango-hiking", password2="brand-new-mango-hiking")
        assert r.status == 303
        assert (await e.c.get("/api/me", headers=bearer(token))).status == 401
        assert not e.acc.store.app_tokens(e.user()["id"])
    run(test, tmp_path)


def test_a_password_reset_ends_apps_and_pending_codes(tmp_path):
    async def test(e):
        await e.register()
        await e.login()
        token, _ = await connected(e)
        pending = await approve(e)
        await e.post("/forgot", email="rider@example.com")
        link = e.reset_link()
        page = await (await e.c.get(link)).text()
        fields = dict(re.findall(r'name="(csrf|token)" value="([^"]+)"', page))
        r = await e.c.post("/reset", data={**fields, "password": "brand-new-mango-hiking", "password2": "brand-new-mango-hiking"})
        assert r.status == 200
        assert (await e.c.get("/api/me", headers=bearer(token))).status == 401
        r = await e.c.post("/api/connect/token", json={"code": pending["code"], "redirect_uri": CB})
        assert r.status == 400
    run(test, tmp_path)


def test_the_security_page_lists_apps_and_revokes_only_your_own(tmp_path):
    async def test(e):
        await e.register()
        await e.register("other@example.com", name="Bo Other")
        await e.login()
        e.c.session.headers["User-Agent"] = "Mozilla/5.0 (Macintosh; Mac OS X 14_0) Chrome/130.0"
        token, _ = await connected(e)
        page = await (await e.c.get("/account/security")).text()
        assert "<h2>Apps</h2>" in page and "openride (Chrome on macOS)" in page and "not used yet" in page
        assert "does not\ndisconnect apps" in page and "Changing or resetting your password does" in page
        app = re.search(r'action="/account/apps/revoke".*?name="id" value="(\d+)"', page, re.S).group(1)
        b = await e.browser()
        await e.login("other@example.com", c=b)
        for bad in (app, "0", "-1", "abc", "", "9" * 30):
            r = await e.post("/account/apps/revoke", c=b, form_at="/account/security", id=bad)
            assert r.headers["Location"] == "/account/security"
        assert (await e.c.get("/api/me", headers=bearer(token))).status == 200
        assert "openride (" not in await (await b.get("/account/security")).text()
        r = await e.post("/account/apps/revoke", form_at="/account/security", id=app)
        assert r.headers["Location"] == "/account/security?app_off"
        assert (await e.c.get("/api/me", headers=bearer(token))).status == 401
        page = await (await e.c.get("/account/security?app_off")).text()
        assert "That app has been disconnected" in page and "None connected" in page
        r = await e.c.post("/account/apps/revoke", data={"csrf": "x" * 30, "id": app}, allow_redirects=False)
        assert r.status == 403
    run(test, tmp_path)


def test_deleting_an_account_takes_its_apps(tmp_path):
    async def test(e):
        await e.register()
        await e.login()
        await connected(e)
        await approve(e)
        e.acc.store.db.execute("DELETE FROM users")
        assert e.count("app_tokens") == 0 and e.count("app_codes") == 0
    run(test, tmp_path)
