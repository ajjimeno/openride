"""The accounts service's admin pages (/admin): who is an administrator
(OPENRIDE_ACCOUNTS_ADMINS, two-step login, a login fresher than 15 minutes for changes),
finding accounts, every action and the log lines it leaves for the rider and the admin, and
that no secret shows. Same harness as test_accounts.py."""
import re
from urllib.parse import unquote

import pytest

from openride.accounts.app import ADMIN_FRESH_S, INTROSPECT_HEADER, Config, ConfigError
from test_accounts import GOOD, app_code, run, turn_on_two_step
from test_accounts_apps import bearer, connected

BOSS = "boss@example.com"
KEY = "race-servers-share-this-key-0123456789"


async def setup(e):
    """An administrator (logged in, two-step on, in e.c) and a rider (in their own browser,
    with openride connected). Returns (rider browser, rider id, rider app token)."""
    await e.register(BOSS, GOOD, "Boss")
    await e.register("rider@example.com", GOOD, "Ada Rider")
    rider = await e.browser()
    await e.login("rider@example.com", c=rider)
    token, _ = await connected(e, rider)
    await e.login(BOSS)
    await turn_on_two_step(e)
    return rider, e.user()["id"], token


def admin_run(test, tmp_path, **cfg):
    run(test, tmp_path, admins=[BOSS], introspect_key=KEY, **cfg)


async def admin_post(e, uid, action, c=None, **data):
    return await e.post(f"/admin/accounts/{uid}/{action}", c=c, form_at=f"/admin/accounts/{uid}", **data)


def kinds(e, uid):
    return [(x["kind"], x["actor"]) for x in e.acc.store.events(uid, 100)]


# ------------------------------------------------------------------- who --
def test_settings_name_admins_by_id_or_email():
    c = Config(admins=["acct-3", " Boss@Example.com "], server_callbacks=["https://race.example.org/admin/callback"])
    c.check()
    assert c.admins == ["acct-3", "boss@example.com"]
    for bad in (["root"], ["acct-x"]):
        with pytest.raises(ConfigError):
            Config(admins=bad).check()
    for bad in ("http://race.example.org/admin/callback", "https://race.example.org/cb?x=1", "race.example.org",
                "https://user@race.example.org/cb"):
        with pytest.raises(ConfigError):
            Config(server_callbacks=[bad]).check()
    Config(server_callbacks=["http://127.0.0.1:8768/admin/callback"]).check()      # a test on one computer
    env = Config.from_env({"OPENRIDE_ACCOUNTS_ADMINS": "acct-1, boss@example.com",
                           "OPENRIDE_ACCOUNTS_SERVER_CALLBACKS": "https://a.example/admin/callback https://b.example/cb"})
    assert env.admins == ["acct-1", "boss@example.com"] and len(env.server_callbacks) == 2


def test_only_admins_with_two_step_get_in(tmp_path):
    async def test(e):
        r = await e.c.get("/admin", allow_redirects=False)                      # not logged in
        assert r.status == 303 and r.headers["Location"] == "/login"
        await e.register(BOSS, GOOD, "Boss")
        await e.register("rider@example.com", GOOD, "Ada Rider")
        r = await e.login(BOSS)                                                 # back to where it was going
        assert r.headers["Location"] == "/admin"
        r = await e.c.get("/admin")
        assert r.status == 403 and "Two-step login needed" in await r.text()   # listed, but no second step
        rider = await e.browser()
        await e.login("rider@example.com", c=rider)
        for url in ("/admin", "/admin?q=boss", f"/admin/accounts/{e.user(BOSS)['id']}"):
            r = await rider.get(url)
            assert r.status == 403 and "Not an administrator" in await r.text()
        uid = e.user()["id"]
        r = await rider.post(f"/admin/accounts/{uid}/disable", data={"csrf": await e.csrf("/account", rider)},
                             allow_redirects=False)
        assert r.status == 403 and e.user()["disabled_at"] is None
        await turn_on_two_step(e)
        assert (await e.c.get("/admin")).status == 200
    admin_run(test, tmp_path)


def test_an_admin_by_account_id(tmp_path):
    async def test(e):
        await e.register(BOSS, GOOD, "Boss")
        await e.login(BOSS)
        await turn_on_two_step(e)
        assert (await e.c.get("/admin")).status == 200
    run(test, tmp_path, admins=["acct-1"])


def test_find_accounts(tmp_path):
    async def test(e):
        rider, uid, _ = await setup(e)
        html = await (await e.c.get("/admin?q=rider@exa")).text()
        assert "Ada Rider" in html and f"acct-{uid}" in html and "Boss</td>" not in html
        assert "Ada Rider" in await (await e.c.get("/admin?q=ada")).text()               # by name, any case
        r = await e.c.get(f"/admin?q=acct-{uid}", allow_redirects=False)                # by id: straight there
        assert r.status == 303 and r.headers["Location"] == f"/admin/accounts/{uid}"
        assert "No account matches" in await (await e.c.get("/admin?q=%25")).text()    # wildcards are text
        assert "No account matches" in await (await e.c.get("/admin?q=nobody")).text()
        html = await (await e.c.get(f"/admin/accounts/{uid}")).text()
        assert "rider@example.com" in html and "openride (" in html and "Devices (1)" in html and "Apps (1)" in html
        assert (await e.c.get("/admin/accounts/999")).status == 404
    admin_run(test, tmp_path)


# --------------------------------------------------------------- actions --
def test_disable_and_enable_an_account(tmp_path):
    async def test(e):
        rider, uid, token = await setup(e)
        boss = e.user(BOSS)["id"]
        r = await admin_post(e, uid, "disable", reason="spam account")
        assert r.status == 303 and r.headers["Location"] == f"/admin/accounts/{uid}?ok=disabled"
        assert "disabled" in (await (await e.c.get(r.headers["Location"])).text())
        assert not await e.logged_in(rider)                                     # its logins ended
        r = await e.c.post("/api/introspect", json={"token": token}, headers={INTROSPECT_HEADER: KEY})
        assert (await r.json()) == {"active": False}                            # its apps stopped working
        assert (await e.c.get("/api/me", headers=bearer(token))).status == 401
        b = await e.browser()
        r = await e.login("rider@example.com", c=b)                             # and it can't log in
        assert r.status == 403 and "disabled" in await r.text() and not await e.logged_in(b)
        r = await e.login("rider@example.com", "wrong-password-123456", c=b)
        assert "disabled" not in await r.text()                                 # only the right password learns it
        assert ("admin_disabled", f"acct-{boss}") in kinds(e, uid)
        assert any(k == "admin_action" for k, _ in kinds(e, boss))
        assert e.outbox.sent[-1]["to"] == "rider@example.com" and "disabled" in e.outbox.sent[-1]["subject"]
        r = await admin_post(e, uid, "enable")
        assert r.headers["Location"].endswith("?ok=enabled")
        assert (await e.login("rider@example.com", c=b)).status == 303 and await e.logged_in(b)
        assert (await e.c.get("/api/me", headers=bearer(token))).status == 401  # apps stay disconnected
        html = await (await b.get("/account/security")).text()
        assert "An administrator disabled the account" in html and "An administrator enabled the account again" in html
        assert "by an administrator" in html and f"acct-{boss}" not in html     # not who, nor from where
        # not on your own account
        r = await admin_post(e, boss, "disable")
        assert r.status == 400 and e.user(BOSS)["disabled_at"] is None
    admin_run(test, tmp_path)


def test_end_sessions_revoke_apps_reset_two_step(tmp_path):
    async def test(e):
        rider, uid, token = await setup(e)
        # sessions
        r = await admin_post(e, uid, "logout")
        assert r.headers["Location"].endswith("?ok=logged_out") and not await e.logged_in(rider)
        assert (await e.c.get("/api/me", headers=bearer(token))).status == 200    # apps are separate
        # one app, then all of them
        await e.login("rider@example.com", c=rider)
        token2, _ = await connected(e, rider)
        app_id = e.acc.store.app_tokens(uid)[0]["id"]
        await admin_post(e, uid, "apps", id=str(app_id))
        assert len(e.acc.store.app_tokens(uid)) == 1
        r = await admin_post(e, uid, "apps", id="all")
        assert r.headers["Location"].endswith("?ok=apps") and e.acc.store.app_tokens(uid) == []
        for t in (token, token2):
            assert (await e.c.post("/api/introspect", json={"token": t}, headers={INTROSPECT_HEADER: KEY})).status == 200
            assert (await (await e.c.post("/api/introspect", json={"token": t},
                                          headers={INTROSPECT_HEADER: KEY})).json())["active"] is False
        # two-step login: only with the account's email typed in
        await turn_on_two_step(e, rider)
        assert e.user()["totp_enabled_at"]
        r = await admin_post(e, uid, "two-step", confirm_email="someone@example.com")
        assert r.status == 400 and "Type the account" in await r.text() and e.user()["totp_enabled_at"]
        r = await admin_post(e, uid, "two-step", confirm_email=" Rider@Example.com ")
        assert r.headers["Location"].endswith("?ok=two_step") and not e.user()["totp_enabled_at"]
        assert e.acc.store.recovery_codes_left(uid) == 0
        got = [k for k, a in kinds(e, uid) if a]
        assert got == ["admin_2fa_reset", "admin_app_revoked", "admin_app_revoked", "admin_logout_all"]
        boss_log = [x["detail"] for x in e.acc.store.events(e.user(BOSS)["id"], 100) if x["kind"] == "admin_action"]
        assert boss_log[0] == f"2fa_reset acct-{uid}" and len(boss_log) == 4
        assert "two-step" in e.outbox.sent[-1]["subject"].lower() or "Two-step" in e.outbox.sent[-1]["text"]
    admin_run(test, tmp_path)


def test_changes_need_the_form_token_and_a_fresh_login(tmp_path):
    async def test(e):
        rider, uid, _ = await setup(e)
        r = await e.c.post(f"/admin/accounts/{uid}/disable", data={"reason": "x"}, allow_redirects=False)
        assert r.status == 403 and e.user()["disabled_at"] is None               # no form token
        r = await e.c.post(f"/admin/accounts/{uid}/disable", data={"csrf": "x" * 40}, allow_redirects=False)
        assert r.status == 403 and e.user()["disabled_at"] is None
        # a login older than 15 minutes may look, but not change anything
        e.clock.t += ADMIN_FRESH_S + 1
        assert (await e.c.get(f"/admin/accounts/{uid}")).status == 200
        r = await admin_post(e, uid, "disable")
        assert r.status == 303 and unquote(r.headers["Location"]) == f"/admin/again?next=/admin/accounts/{uid}"
        assert e.user()["disabled_at"] is None
        page = await e.c.get(r.headers["Location"])
        assert "Log in again" in await page.text()
        r = await e.post("/login/again", form_at=r.headers["Location"], next=f"/admin/accounts/{uid}")
        assert r.status == 303 and r.headers["Location"] == "/login" and not await e.logged_in()
        r = await e.login(BOSS)
        assert r.headers["Location"] == "/login/code"
        # the code step, then back to the account's admin page
        from openride.accounts import totp
        boss = e.user(BOSS)
        secret = e.acc.vault.open(boss["id"], boss["totp_secret"])
        e.clock.t += 30
        r = await e.post("/login/code", code=totp.code_at(secret, int(e.clock.t // 30)))
        assert r.status == 303 and r.headers["Location"] == f"/admin/accounts/{uid}"
        r = await admin_post(e, uid, "disable")
        assert r.headers["Location"].endswith("?ok=disabled")
        # next= only ever goes to an admin page or a connect page
        for bad in ("https://evil.example/admin", "//evil.example/admin", "/admin/../account/delete", "/admin?x=1"):
            assert e.acc._clean_next(bad) is None, bad
    admin_run(test, tmp_path)


def test_no_secret_on_admin_pages(tmp_path):
    async def test(e):
        rider, uid, token = await setup(e)
        _, codes = await turn_on_two_step(e, rider)
        user = e.user()
        html = await (await e.c.get(f"/admin/accounts/{uid}")).text()
        html += await (await e.c.get("/admin?q=rider")).text()
        session = e.cookie(rider)
        rows = e.acc.store.db.execute("SELECT token_hash FROM sessions UNION ALL SELECT token_hash FROM app_tokens "
                                      "UNION ALL SELECT code_hash FROM recovery_codes").fetchall()
        secret = e.acc.vault.open(uid, user["totp_secret"])
        for s in [user["password_hash"], user["totp_secret"], secret, token, session, *codes, *(r[0] for r in rows)]:
            assert s and s not in html, s
        assert "$argon2" not in html
        assert "Recovery codes left: 10" in html and "set" in html
    admin_run(test, tmp_path)


def test_hostile_names_are_escaped_on_admin_pages(tmp_path):
    async def test(e):
        await e.register(BOSS, GOOD, "Boss")
        await e.register("evil@example.com", GOOD, "<script>alert(1)</script>")
        await e.login(BOSS)
        await turn_on_two_step(e)
        uid = e.user("evil@example.com")["id"]
        await admin_post(e, uid, "disable", reason='"><img src=x onerror=alert(2)>')
        html = await (await e.c.get("/admin?q=script")).text() + await (await e.c.get(f"/admin/accounts/{uid}")).text()
        assert "<script>alert" not in html and "&lt;script&gt;alert(1)&lt;/script&gt;" in html
        assert "<img src=x" not in html and "&lt;img src=x" in html
        assert "default-src 'none'" in (await e.c.get("/admin")).headers["Content-Security-Policy"]
    admin_run(test, tmp_path)


# ------------------------------------------------- race server admin sign-in --
CB = "https://race.example.org/admin/callback"


def test_race_server_sign_in_makes_no_app_token(tmp_path):
    async def test(e):
        from test_accounts_apps import connect_url
        await e.register(BOSS, GOOD, "Boss")
        await e.login(BOSS)
        r = await e.c.get(connect_url(CB))
        assert r.status == 403 and "Two-step login needed" in await r.text()
        await turn_on_two_step(e)
        r = await e.c.get(connect_url(CB))
        html = await r.text()
        assert r.status == 200 and "Sign in to race.example.org" in html
        assert "form-action 'self' https://race.example.org;" in r.headers["Content-Security-Policy"]
        csrf = re.search(r'name="csrf" value="([^"]+)"', html).group(1)
        r = await e.c.post("/connect/openride", data={"csrf": csrf, "redirect_uri": CB, "state": "state-abc_123",
                                                      "decision": "allow"}, allow_redirects=False)
        code = re.search(r"code=([^&]+)", r.headers["Location"]).group(1)
        assert r.headers["Location"].startswith(CB + "?")
        r = await e.c.post("/api/connect/token", json={"code": code, "redirect_uri": CB})
        d = await r.json()
        assert d == {"id": "acct-1", "name": "Boss", "server": True, "two_step": True}
        assert e.count("app_tokens") == 0
        r = await e.c.post("/api/connect/token", json={"code": code, "redirect_uri": CB})
        assert r.status == 400                                                   # once
        assert ("server_signin", "") in kinds(e, 1)
        # a callback that is not in the settings is refused, as before
        assert (await e.c.get(connect_url("https://evil.example/admin/callback"))).status == 400
        # stale login: log in again first
        e.clock.t += ADMIN_FRESH_S + 1
        r = await e.c.get(connect_url(CB))
        assert r.status == 403 and "Log in again" in await r.text()
        assert 'name="next" value="/connect/openride?redirect_uri=https%3A%2F%2Frace.example.org' in await r.text()
    run(test, tmp_path, server_callbacks=[CB])
