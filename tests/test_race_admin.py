"""The race server's admin pages (simbici/race/admin.py, docs/racing.md "Admin pages"):
signing in (admin key; simbici accounts through the connect flow), every action and its
moderation log line, authorisation (no session, no CSRF token), the session's expiry, and
that no secret shows on an admin page."""
import asyncio
import json
import re
import sys
from urllib.parse import parse_qs, urlsplit

import pytest
from aiohttp.test_utils import TestClient, TestServer, unused_port

from simbici import names
from simbici.accounts import mail, passwords
from simbici.accounts.app import Accounts, Config
from simbici.accounts.db import Store
from simbici.race import admin as adminmod
from simbici.race.admin import RaceAdmin
from simbici.race.auth import AccountsAuth
from simbici.race.hub import RaceError, RaceHub
from simbici.race.policy import Policy
from simbici.race.profiles import JsonProfileStore

from test_accounts import FAST, GOOD, Clock as AccClock, turn_on_two_step
from test_race_access import ANN, BOB, ORG, prof
from test_race_hub import NOW, Clock, FakeEngine, body, fake_field, flat_route

KEY = "admin-key-0123456789-abcdefghijk"


@pytest.fixture
def hub(tmp_path, monkeypatch):
    monkeypatch.setattr(RaceHub, "engine_factory", staticmethod(FakeEngine))
    monkeypatch.setattr(RaceHub, "field_factory", staticmethod(fake_field))
    FakeEngine.made = []
    h = RaceHub(tmp_path / "race", JsonProfileStore(tmp_path / "profiles.json"), clock=Clock(),
                create_key="ck-secret-key", policy=Policy(organisers=["acct-9"]))
    h.routes.save(flat_route())
    RaceAdmin(h, key=KEY, clock=h.clock)
    return h


class Admin:
    """A browser on the race server's admin pages."""

    def __init__(self, hub):
        self.hub = hub
        self.c = None

    async def __aenter__(self):
        self.c = TestClient(TestServer(self.hub.app()))
        await self.c.start_server()
        return self

    async def __aexit__(self, *exc):
        await self.c.close()

    async def sign_in(self, key=KEY):
        page = await self.c.get("/admin/login")
        csrf = re.search(r'name="csrf" value="([^"]+)"', await page.text()).group(1)
        return await self.c.post("/admin/login", data={"csrf": csrf, "key": key}, allow_redirects=False)

    async def csrf(self, url="/admin"):
        r = await self.c.get(url)
        assert r.status == 200, url
        return re.search(r'name="csrf" value="([^"]+)"', await r.text()).group(1)

    async def post(self, url, form_at="/admin", **data):
        return await self.c.post(url, data={"csrf": await self.csrf(form_at), **data}, allow_redirects=False)

    async def text(self, url):
        r = await self.c.get(url)
        assert r.status == 200, (url, r.status)
        return await r.text()


def run(hub, test):
    async def go():
        async with Admin(hub) as a:
            await test(a)
    asyncio.run(go())


def mod_log(hub):
    return [json.loads(x) for x in (hub.dir / "moderation.log.jsonl").read_text(encoding="utf-8").splitlines()]


# --------------------------------------------------------------------- signing in --
def test_sign_in_with_the_admin_key(hub):
    async def test(a):
        r = await a.c.get("/admin", allow_redirects=False)
        assert r.status == 303 and r.headers["Location"] == "/admin/login"
        for url in ("/admin/events", "/admin/bans", "/admin/log", "/admin/limits", "/admin/reviews"):
            assert (await a.c.get(url, allow_redirects=False)).status == 303
        r = await a.sign_in("not-the-key")
        assert r.status == 403 and "not the admin key" in await r.text()
        r = await a.c.post("/admin/login", data={"key": KEY}, allow_redirects=False)        # no form token
        assert r.status == 403
        r = await a.sign_in()
        assert r.status == 303 and r.headers["Location"] == "/admin"
        cookie = r.headers["Set-Cookie"]
        assert "simbici_race_admin=" in cookie and "HttpOnly" in cookie and "SameSite=Strict" in cookie
        assert "Max-Age=1800" in cookie
        r = await a.c.get("/admin")
        html = await r.text()
        assert r.status == 200 and "live races" in html and "upcoming events" in html
        csp = r.headers["Content-Security-Policy"]
        assert "default-src 'none'" in csp and "script-src" not in csp and "frame-ancestors 'none'" in csp
        assert r.headers["X-Frame-Options"] == "DENY" and r.headers["Cache-Control"] == "no-store"
        assert "<script" not in html
        log = mod_log(hub)
        assert [x["action"] for x in log] == ["admin_login_failed", "admin_login"]
        assert log[1]["by"] == "admin admin-key" and KEY not in json.dumps(log)
        # signing out ends the session here, not just the cookie
        token = a.c.session.cookie_jar.filter_cookies(a.c.make_url("/admin"))["simbici_race_admin"].value
        r = await a.post("/admin/logout")
        assert r.status == 303 and (await a.c.get("/admin", allow_redirects=False)).status == 303
        a.c.session.cookie_jar.update_cookies({"simbici_race_admin": token})
        assert (await a.c.get("/admin", allow_redirects=False)).status == 303
    run(hub, test)


def test_admin_logins_are_rate_limited(hub):
    async def test(a):
        for _ in range(adminmod.LOGIN_FAILS_PER_IP[0]):
            assert (await a.sign_in("wrong-wrong-wrong")).status == 403
        r = await a.sign_in()                                    # even the right key, for a while
        assert r.status == 429 and "Too many" in await r.text()
    run(hub, test)


def test_sessions_expire(hub):
    async def test(a):
        await a.sign_in()
        assert (await a.c.get("/admin")).status == 200
        hub.clock.t += adminmod.SESSION_TTL_S + 1
        r = await a.c.get("/admin", allow_redirects=False)
        assert r.status == 303 and r.headers["Location"] == "/admin/login"
    run(hub, test)


def test_admin_pages_are_off_without_a_key(tmp_path):
    h = RaceHub(tmp_path / "race", JsonProfileStore(tmp_path / "p.json"), clock=Clock())
    RaceAdmin(h)

    async def test(a):
        for url in ("/admin", "/admin/login"):
            r = await a.c.get(url, allow_redirects=False)
            assert r.status == 404 and "--admin-key" in await r.text()
    run(h, test)
    with pytest.raises(ValueError):
        RaceAdmin(h, key="short")


def test_changes_need_the_session_and_its_form_token(hub):
    eid = hub.create_event(body(), identity=ORG)["event"]["id"]

    async def test(a):
        r = await a.c.post(f"/admin/events/{eid}/hide", data={"hidden": "1"}, allow_redirects=False)
        assert r.status == 403 and not hub.moderation.hidden(eid)              # no session
        await a.sign_in()
        r = await a.c.post(f"/admin/events/{eid}/hide", data={"hidden": "1"}, allow_redirects=False)
        assert r.status == 403 and not hub.moderation.hidden(eid)              # no form token
        r = await a.c.post(f"/admin/events/{eid}/hide", data={"hidden": "1", "csrf": "x" * 32}, allow_redirects=False)
        assert r.status == 403 and not hub.moderation.hidden(eid)
        r = await a.c.post("/admin/bans", data={"target": BOB.id, "action": "add"}, allow_redirects=False)
        assert r.status == 403 and not hub.moderation.rider_banned(BOB.id)
        # another admin's form token is no good either
        async with Admin(hub) as other:
            await other.sign_in()
            their = await other.csrf()
        r = await a.c.post(f"/admin/events/{eid}/hide", data={"hidden": "1", "csrf": their}, allow_redirects=False)
        assert r.status == 403 and not hub.moderation.hidden(eid)
    run(hub, test)


# ------------------------------------------------------------------------ actions --
def test_events_hide_cancel_remove_and_ban(hub):
    pub = hub.create_event(body(name="Tuesday crit"), identity=ORG)
    priv = hub.create_event(body(name="Ann's secret ride"), identity=ANN)
    eid, pid = pub["event"]["id"], priv["event"]["id"]
    hub.signup(eid, prof("x", name="Bob Rider"), identity=BOB)
    hub.signup(eid, prof("y"), identity=ANN)

    async def test(a):
        await a.sign_in()
        html = await a.text("/admin/events")
        assert "Tuesday crit" in html and "Ann&#x27;s secret ride" in html and "private" in html     # private ones too
        html = await a.text("/admin/events?q=secret")
        assert "Ann&#x27;s secret ride" in html and "Tuesday crit" not in html
        assert "Tuesday crit" in await a.text(f"/admin/events?q={eid[:6]}")
        assert "Ann&#x27;s" in await a.text(f"/admin/events?q={ANN.id}")                           # by owner
        page = await a.text(f"/admin/events/{eid}")
        assert "Bob Rider" in page and BOB.id in page
        # hide, then show again
        r = await a.post(f"/admin/events/{eid}/hide", f"/admin/events/{eid}", hidden="1", reason="spam")
        assert r.status == 303 and hub.moderation.hidden(eid)
        assert eid not in [e["id"] for e in hub.list_events()["events"]]
        assert "hidden" in await a.text(f"/admin/events/{eid}")                                     # admins still see it
        await a.post(f"/admin/events/{eid}/hide", f"/admin/events/{eid}", hidden="0")
        assert not hub.moderation.hidden(eid)
        # remove one rider (they may come back), ban the other
        r = await a.post(f"/admin/events/{eid}/entrants", f"/admin/events/{eid}", rider_id=BOB.id, action="remove")
        assert r.status == 303 and hub.get_event(eid)["event"]["entrant_count"] == 1
        assert hub.signup(eid, prof("x"), identity=BOB)
        await a.post(f"/admin/events/{eid}/entrants", f"/admin/events/{eid}", rider_id=ANN.id, action="ban", reason="rude")
        with pytest.raises(RaceError) as e:
            hub.signup(eid, prof("y"), identity=ANN)
        assert e.value.status == 403
        await a.post(f"/admin/events/{eid}/entrants", f"/admin/events/{eid}", rider_id=ANN.id, action="unban")
        assert hub.signup(eid, prof("y"), identity=ANN)
        # cancelling needs the box ticked
        r = await a.post(f"/admin/events/{pid}/cancel", f"/admin/events/{pid}", reason="no")
        assert r.status == 400 and not hub.admin_event(pid).cancelled
        r = await a.post(f"/admin/events/{pid}/cancel", f"/admin/events/{pid}", reason="abuse", confirm="yes")
        assert r.status == 303 and hub.admin_event(pid).cancelled
        assert hub.admin_event(pid).cancel_reason == "cancelled by the race server"
        r = await a.post(f"/admin/events/{pid}/cancel", f"/admin/events/{pid}", confirm="yes")
        assert r.status == 409
        assert (await a.c.get("/admin/events/0123456789ab")).status == 404
        log = mod_log(hub)
        acts = [(x["action"], x.get("rider_id") or x.get("event_id")) for x in log if x["action"] != "admin_login"]
        assert acts == [("hide", eid), ("unhide", eid), ("event_remove", BOB.id), ("event_ban", ANN.id),
                        ("event_unban", ANN.id), ("event_cancel", pid)]
        assert all(x["by"] == "admin admin-key" for x in log)
        assert next(x for x in log if x["action"] == "event_ban")["reason"] == "rude"
    run(hub, test)


def flagged_race(hub):
    """A finished race where ANN's numbers were implausible (power) and BOB's fine."""
    async def go():
        eid = hub.create_event(body(start_at=NOW + 5, bots_per_category=0), identity=ORG)["event"]["id"]
        hub.signup(eid, prof("x", weight=60, name="Ann Cheat"), identity=ANN)
        hub.signup(eid, prof("y", weight=70), identity=BOB)
        hub.clock.t = NOW + 6
        await hub.run_once()
        for i in range(14):
            hub.clock.t += 0.5
            hub.rider_state(eid, ANN.id, {"state": "riding", "distance": 1900 + i * 5, "power": 2500, "speed_kmh": 40})
            hub.rider_state(eid, BOB.id, {"state": "riding", "distance": 1900 + i * 5, "power": 300})
        hub.clock.t += 0.5
        hub.rider_state(eid, ANN.id, {"state": "riding", "distance": 2000})
        hub.rider_state(eid, BOB.id, {"state": "riding", "distance": 2000})
        hub.clock.t += 1
        await hub.run_once()
        return eid
    return asyncio.run(go())


def test_results_under_review_clear_and_disqualify(hub):
    eid = flagged_race(hub)
    eid2 = flagged_race(hub)
    rec = hub.reviews.get(eid, ANN.id)
    assert rec["status"] == "pending" and rec["reasons"] == ["power_5s"]
    ev = rec["evidence"]
    assert ev["peak_power_w"] == 2500 and ev["peak_wkg"] == 41.7 and ev["weight_kg"] == 60 and ev["reports"] == 15
    assert ev["peak_5s_wkg"] > 25

    async def test(a):
        await a.sign_in()
        html = await a.text("/admin/reviews")
        assert "Results under review (2)" in html and "power over 5 s" in html and "peak 2500 W (41.7 W/kg)" in html
        assert "2" in await a.text("/admin")
        r = await a.post("/admin/reviews/decide", "/admin/reviews", event_id=eid, rider_id=ANN.id, decision="clear",
                         note="power meter spike, checked the file")
        assert r.status == 303
        res = hub.results(eid)
        assert res["review"] == {} and not next(x for x in res["overall"] if x["id"] == ANN.id)["under_review"]
        r = await a.post("/admin/reviews/decide", "/admin/reviews", event_id=eid, rider_id=ANN.id, decision="clear")
        assert r.status == 409                                               # decided already
        r = await a.post("/admin/reviews/decide", "/admin/reviews", event_id=eid2, rider_id=ANN.id, decision="disqualify")
        assert r.status == 303
        res = hub.results(eid2)
        rows = res["overall"]
        assert rows[-1]["id"] == ANN.id and rows[-1]["disqualified"] and rows[-1]["state"] == "dnf"
        assert [x["pos"] for x in rows] == list(range(1, len(rows) + 1)) and rows[0]["id"] == BOB.id
        assert res["review"] == {}
        assert "Nothing to review" in await a.text("/admin/reviews")
        assert "disqualified" in await a.text("/admin/reviews")
        acts = [(x["action"], x.get("event_id")) for x in mod_log(hub) if x["action"].startswith("review_")]
        assert acts == [("review_clear", eid), ("review_disqualify", eid2)]
        assert (await a.post("/admin/reviews/decide", "/admin/reviews", event_id=eid, rider_id=BOB.id,
                             decision="clear")).status == 404
    run(hub, test)
    assert hub.reviews.get(eid2, ANN.id)["status"] == "disqualified" and hub.reviews.get(eid2, ANN.id)["by"] == "admin admin-key"


def test_server_bans_with_expiry_and_addresses(hub):
    eid = hub.create_event(body(), identity=ORG)["event"]["id"]
    got = []
    hub.signup(eid, prof("x"), identity=BOB)
    tok = hub.signup(eid, prof("y"), identity=ANN)["entry_token"]
    hub.subscribe(eid, got.append, ANN.id, tok)

    async def test(a):
        await a.sign_in()
        r = await a.post("/admin/bans", "/admin/bans", target=ANN.id, action="add", reason="abuse", days="2")
        assert r.status == 303 and hub.moderation.rider_banned(ANN.id)
        assert got[-1] == {"type": "error", "message": "you are banned from this race server"}      # kicked at once
        with pytest.raises(RaceError):
            hub.signup(eid, prof("y"), identity=ANN)
        html = await a.text("/admin/bans")
        assert ANN.id in html and "abuse" in html and "expired" not in html
        hub.clock.t += 2 * 86400 + 1                                         # the ban runs out
        await a.sign_in()                                                    # (and the admin session long ago)
        assert not hub.moderation.rider_banned(ANN.id) and "expired" in await a.text("/admin/bans")
        await a.post("/admin/bans", "/admin/bans", target="203.0.113.0/24", action="add", reason="flood")
        assert hub.moderation.address_banned("203.0.113.9")
        r = await a.post("/admin/bans", "/admin/bans", target="not an id!", action="add")
        assert r.status == 400
        r = await a.post("/admin/bans", "/admin/bans", target=BOB.id, action="add", days="-1")
        assert r.status == 400 and not hub.moderation.rider_banned(BOB.id)
        await a.post("/admin/bans", "/admin/bans", target="203.0.113.0/24", action="remove")
        assert not hub.moderation.address_banned("203.0.113.9")
        acts = [(x["action"], x.get("rider_id") or x.get("address")) for x in mod_log(hub) if x["action"] != "admin_login"]
        assert acts == [("ban", ANN.id), ("ban", "203.0.113.0/24"), ("unban", "203.0.113.0/24")]
        assert mod_log(hub)[1]["until"] == pytest.approx(NOW + 2 * 86400, abs=2)
    run(hub, test)


def test_organisers_and_limits(hub):
    async def test(a):
        await a.sign_in()
        html = await a.text("/admin/organisers")
        assert "acct-9" in html and "policy.json" in html
        assert not hub.me(BOB)["organiser"]
        await a.post("/admin/organisers", "/admin/organisers", rider_id=BOB.id, action="add")
        assert hub.me(BOB)["organiser"]
        assert hub.create_event(body(), identity=BOB)["event"]["visibility"] == "public"
        r = await a.post("/admin/organisers", "/admin/organisers", rider_id="acct-9", action="remove")
        assert r.status == 409                                                # from the settings: read-only here
        await a.post("/admin/organisers", "/admin/organisers", rider_id=BOB.id, action="remove")
        assert not hub.me(BOB)["organiser"]
        assert (await a.post("/admin/organisers", "/admin/organisers", rider_id="bot-x", action="add")).status == 400
        html = await a.text("/admin/limits")
        assert "max_bots_per_event" in html and "max_total_bots" in html and "2000" in html and "policy.json" in html
        assert "<form" not in html.split("</nav>", 1)[1]                      # nothing to change there
        acts = [x["action"] for x in mod_log(hub) if x["action"].startswith("organiser")]
        assert acts == ["organiser_add", "organiser_remove"]
    run(hub, test)


def test_dashboard_counts_and_the_log_viewer(hub):
    async def go():
        eid = hub.create_event(body(start_at=NOW + 5, bots_per_category=3), identity=ORG)["event"]["id"]
        hub.create_event(body(name="Later"), identity=ANN)
        tok = hub.signup(eid, prof("x"), identity=BOB)["entry_token"]
        hub.clock.t = NOW + 6
        await hub.run_once()
        hub.subscribe(eid, lambda m: None, BOB.id, tok)
        hub.subscribe(eid, lambda m: None)
        st = hub.admin_stats()
        bots = len(hub._live[eid].bots)
        assert st["live_races"] == 1 and st["bots"] == bots > 0 and st["riders_connected"] == 1 and st["spectators"] == 1
        assert st["upcoming"] == 1 and st["upcoming_private"] == 1
        hub.moderation.change("riders", ANN.id, True, "command line", "test")
        hub.moderation.change("hidden_events", eid, True, "command line")
        async with Admin(hub) as a:
            await a.sign_in()
            html = await a.text("/admin")
            assert re.search(r"<b>1 <small>of 50</small></b><span>live races", html)
            assert re.search(rf"<b>{bots} <small>of 2000</small></b><span>bots racing", html)
            html = await a.text("/admin/log")
            assert html.index("<td>hide</td>") < html.index(ANN.id)                     # newest first
            html = await a.text(f"/admin/log?kind=ban&rider={ANN.id}")
            assert ANN.id in html and "<td>hide</td>" not in html
            html = await a.text(f"/admin/log?event={eid}")
            assert "<td>hide</td>" in html and "<td>ban</td>" not in html
            assert "<td>admin_login</td>" in await a.text("/admin/log?kind=admin_login")
            assert "everything" in await a.text("/admin/log?kind=<script>")    # unknown kinds: ignored
    asyncio.run(go())


def test_hostile_text_is_escaped_and_no_secret_is_shown(hub):
    out = hub.create_event(body(name="Ride", description="desc"), identity=ORG)
    eid, admin_token = out["event"]["id"], out["admin_token"]
    priv = hub.create_event(body(name="Ride two"), identity=ANN)
    made = hub.signup(eid, prof("new"), None)                    # a new rider-key rider
    entry = hub.signup(eid, prof("x"), identity=BOB)["entry_token"]
    evil = '<img src=x onerror=alert(1)>"\'&'
    hub.moderation.change("riders", "rk-0123456789ab", True, evil, evil)
    hub.moderation.log("event_ban", by=evil, event_id=eid, rider_id=BOB.id, reason=evil)

    async def test(a):
        await a.sign_in()
        pages = ""
        for url in ("/admin", "/admin/events", f"/admin/events/{eid}", f"/admin/events/{priv['event']['id']}",
                    "/admin/reviews", "/admin/bans", "/admin/organisers", "/admin/limits", "/admin/log",
                    f"/admin/events?q={evil}", f"/admin/log?rider={evil}"):
            pages += await a.text(url)
        assert "<img src=x" not in pages and "&lt;img src=x onerror=alert(1)&gt;&quot;&#x27;&amp;" in pages
        keys = json.loads((hub.dir / "rider_keys.json").read_text(encoding="utf-8"))
        for secret in [KEY, "ck-secret-key", admin_token, entry, made["rider_key"], made["entry_token"],
                       priv["invite_code"], *keys, *(e.token_hash for e in hub.admin_event(eid).entrants),
                       hub.admin_event(eid).admin_token_hash]:
            assert secret not in pages, secret
    run(hub, test)


# ------------------------------------------------------------- simbici accounts --
def test_admins_sign_in_with_simbici_accounts(tmp_path, monkeypatch):
    """The whole round trip: race server -> accounts approval -> code -> race server session.
    Only listed accounts with two-step login get in; no app token is made."""
    monkeypatch.setattr(RaceHub, "engine_factory", staticmethod(FakeEngine))
    monkeypatch.setattr(RaceHub, "field_factory", staticmethod(fake_field))

    async def go():
        clock = AccClock()
        cfg = Config(db_path=str(tmp_path / "accounts.db"), introspect_key="ik-secret-0123456789")
        acc = Accounts(cfg, store=Store(cfg.db_path, now=clock), mailer=mail.Outbox(),
                       hasher=passwords.Hasher(**FAST), breached=lambda p: False)
        accounts = TestClient(TestServer(acc.app()))
        await accounts.start_server()
        acc_url = str(accounts.make_url("")).rstrip("/")
        port = unused_port()
        race_url = f"http://127.0.0.1:{port}"
        cfg.server_callbacks = [race_url + "/admin/callback"]
        hub = RaceHub(tmp_path / "race", JsonProfileStore(tmp_path / "p.json"), clock=Clock(),
                      auth=AccountsAuth(acc_url, cfg.introspect_key), accounts_url=acc_url)
        RaceAdmin(hub, admins=["acct-1"], public_url=race_url, clock=hub.clock)
        race = TestClient(TestServer(hub.app(), port=port))
        await race.start_server()
        try:
            from test_accounts import Env
            e = Env.__new__(Env)                          # the helpers of test_accounts, on this service
            e.clock, e.outbox, e.acc, e.c = clock, acc.mailer, acc, accounts
            for email, name in (("boss@example.com", "Boss"), ("rider@example.com", "Rider")):
                await e.register(email, GOOD, name)
            assert acc.store.user_by_email("boss@example.com")["id"] == 1

            async def trip(browser):
                """Press Sign in on the race server; returns the accounts page's response."""
                page = await race.get("/admin/login")
                assert "Sign in with simbici accounts" in await page.text()
                csrf = re.search(r'name="csrf" value="([^"]+)"', await page.text()).group(1)
                r = await race.post("/admin/login/start", data={"csrf": csrf}, allow_redirects=False)
                assert r.status == 303 and acc_url in r.headers["Content-Security-Policy"]
                loc = r.headers["Location"]
                assert loc.startswith(acc_url + names.wire("/connect/simbici") + "?")
                return await browser.get(loc[len(acc_url):], allow_redirects=False), loc

            async def approve(browser, loc):
                q = parse_qs(urlsplit(loc).query)
                page = await browser.get(loc[len(acc_url):])
                csrf = re.search(r'name="csrf" value="([^"]+)"', await page.text()).group(1)
                r = await browser.post("/connect/simbici", data={"csrf": csrf, "redirect_uri": q["redirect_uri"][0],
                                                                  "state": q["state"][0], "decision": "allow"},
                                       allow_redirects=False)
                assert r.status == 303 and r.headers["Location"].startswith(race_url + "/admin/callback?")
                return r.headers["Location"][len(race_url):]

            # the admin, without two-step login: the accounts service says no
            await e.login("boss@example.com")
            r, loc = await trip(accounts)
            assert r.status == 403 and "Two-step login needed" in await r.text()
            await turn_on_two_step(e, accounts)
            r, loc = await trip(accounts)
            html = await r.text()
            assert r.status == 200 and "Sign in to 127.0.0.1" in html and "No app is connected" in html
            assert f"form-action 'self' http://127.0.0.1:{port}" in r.headers["Content-Security-Policy"]
            back = await approve(accounts, loc)
            r = await race.get(back, allow_redirects=False)
            assert r.status == 200 and r.headers["Refresh"] == "0; url=/admin"
            assert "SameSite=Strict" in r.headers.getall("Set-Cookie")[0]
            r = await race.get("/admin")
            assert r.status == 200 and "Boss (acct-1)" in await r.text()
            assert (await race.get(back, allow_redirects=False)).status == 403            # a code works once
            assert acc.store.app_tokens(1) == [] and acc.store.db.execute("SELECT COUNT(*) FROM app_tokens").fetchone()[0] == 0
            assert any(ev["kind"] == "server_signin" for ev in acc.store.events(1))
            log = mod_log(hub)
            assert log[-1]["action"] == "admin_login" and log[-1]["by"] == "admin acct-1"
            # an action is logged with the account id
            csrf = re.search(r'name="csrf" value="([^"]+)"', await (await race.get("/admin/bans")).text()).group(1)
            await race.post("/admin/bans", data={"csrf": csrf, "target": "acct-2", "action": "add"})
            assert mod_log(hub)[-1]["by"] == "admin acct-1" and hub.moderation.rider_banned("acct-2")
            # a stale login on the accounts side: log in again first
            race.session.cookie_jar.clear()
            clock.t += 16 * 60
            r, loc = await trip(accounts)
            assert r.status == 403 and "Log in again" in await r.text()
            # someone who is not listed, with two-step login and a fresh login: refused here
            race.session.cookie_jar.clear()
            b = TestClient(accounts.server)
            await b.start_server()
            try:
                await e.login("rider@example.com", c=b)
                await turn_on_two_step(e, b)
                r, loc = await trip(b)
                back = await approve(b, loc)
                r = await race.get(back, allow_redirects=False)
                assert r.status == 403 and "not an admin" in await r.text()
                assert (await race.get("/admin", allow_redirects=False)).status == 303
                assert mod_log(hub)[-1]["action"] == "admin_login_failed" and mod_log(hub)[-1]["rider_id"] == "acct-2"
            finally:
                await b.close()
            # a callback with the wrong state, or an error from the accounts service
            r = await race.get("/admin/callback?code=" + "c" * 30 + "&state=nope", allow_redirects=False)
            assert r.status == 403
            # the admin key is not a way in on an accounts server
            assert (await race.post("/admin/login", data={"key": "x"})).status == 404
        finally:
            await race.close()
            await accounts.close()
    asyncio.run(go())


def test_accounts_admins_need_a_public_url(tmp_path):
    h = RaceHub(tmp_path / "race", JsonProfileStore(tmp_path / "p.json"), clock=Clock(),
                auth=AccountsAuth("https://acc.example", "ik"), accounts_url="https://acc.example")
    with pytest.raises(ValueError, match="public-url"):
        RaceAdmin(h, admins=["acct-1"])
    with pytest.raises(ValueError, match="acct-12"):
        RaceAdmin(h, admins=["boss@example.com"], public_url="https://race.example")
    assert RaceAdmin(h, admins=["acct-1"], public_url="https://race.example").mode == "accounts"


# ------------------------------------------------------- the organiser, in simbici --
def test_organiser_removes_or_bans_from_the_events_tab(tmp_path, monkeypatch):
    """The Events tab's Riders list calls POST /api/race/events/{id}/ban with ban true/false;
    over HTTP the same goes to the race server's bans endpoint."""
    import simbici.server as server
    from simbici import config
    from simbici.race.client import RaceController, RemoteRaceClient
    from simbici.route import RouteStore
    from test_race_client import ME, make_route
    monkeypatch.setenv("SIMBICI_HOME", str(tmp_path))

    async def go():
        route = make_route()
        RouteStore(config.routes_dir()).save(route)
        c = TestClient(TestServer(server.make_app(sim=True)))
        await c.start_server()
        try:
            r = await c.post("/api/race/events", json={"name": "Club race", "route_id": route["id"], "start_in_s": 600})
            eid = (await r.json())["event"]["id"]
            hub = c.server.app[server.CORE].race_hub
            for pid in ("local-rider000001", "local-rider000002"):
                hub.signup(eid, prof(pid), trusted=True)
            r = await c.post(f"/api/race/events/{eid}/ban", json={"rider_id": "local-rider000001", "ban": False})
            assert r.status == 200 and (await r.json())["banned"] == []
            assert [e["id"] for e in hub.get_event(eid)["event"]["entrants"]] == ["local-rider000002"]
            assert hub.signup(eid, prof("local-rider000001"), trusted=True)          # removed, not banned
            r = await c.post(f"/api/race/events/{eid}/ban", json={"rider_id": "local-rider000002", "reason": "rude"})
            assert r.status == 200 and (await r.json())["banned"] == ["local-rider000002"]
            acts = [x["action"] for x in mod_log(hub)]
            assert acts == ["event_remove", "event_ban"]
        finally:
            await c.close()

        # a central race server, through the remote client
        hub = RaceHub(tmp_path / "srv", JsonProfileStore(tmp_path / "p.json"), clock=Clock(), create_key="ck")
        srv = TestServer(hub.app())
        await srv.start_server()
        cl = RemoteRaceClient(str(srv.make_url("")).rstrip("/"), create_key="ck")
        ctl = RaceController(cl, tmp_path / "race_tokens.json", lambda: ME, routes=None)
        try:
            eid = (await ctl.create_event({"name": "Remote race", "route_id": route["id"], "start_in_s": 600},
                                          route))["event"]["id"]
            hub.signup(eid, prof("x"), identity=BOB)
            assert (await ctl.ban(eid, BOB.id, "late", ban=False))["banned"] == []
            assert hub.get_event(eid)["event"]["entrant_count"] == 0
            hub.signup(eid, prof("x"), identity=BOB)
            assert (await ctl.ban(eid, BOB.id, "rude"))["banned"] == [BOB.id]
        finally:
            await ctl.close()
            await srv.close()
    asyncio.run(go())


def test_sessions_survive_a_restart(hub, tmp_path):
    """Sessions are kept hashed in <data>/admin_sessions.json: a restart keeps admins signed
    in, a new admin key or an expired session does not."""
    import os
    import stat

    def restart(key=KEY):
        h = RaceHub(hub.dir, JsonProfileStore(tmp_path / "profiles.json"), clock=hub.clock,
                    create_key="ck-secret-key", policy=Policy(organisers=["acct-9"]))
        RaceAdmin(h, key=key, clock=h.clock)
        return h

    async def go():
        async with Admin(hub) as a:
            await a.sign_in()
            assert (await a.c.get("/admin")).status == 200
            cookies = {k: v.value for k, v in a.c.session.cookie_jar.filter_cookies(a.c.make_url("/admin")).items()}
            csrf = await a.csrf()
        path = hub.dir / adminmod.SESSIONS_FILE
        if sys.platform != "win32":  # POSIX file modes: Windows has none
            assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
        raw = path.read_text(encoding="utf-8")
        assert cookies["simbici_race_admin"] not in raw and KEY not in raw
        assert adminmod._sha(cookies["simbici_race_admin"]) in raw

        async def page(h):
            async with Admin(h) as b:
                b.c.session.cookie_jar.update_cookies(cookies)
                r = await b.c.get("/admin", allow_redirects=False)
                return r.status, (await b.csrf() if r.status == 200 else None)
        status, csrf2 = await page(restart())
        assert status == 200 and csrf2 == csrf                 # same session, same form token
        assert (await page(restart(key=KEY + "-new")))[0] == 303   # a new key signs everyone out ...
        assert (await page(restart()))[0] == 303                 # ... for good
        # an expired session is not loaded
        async with Admin(hub) as a:
            await a.sign_in()
            cookies = {k: v.value for k, v in a.c.session.cookie_jar.filter_cookies(a.c.make_url("/admin")).items()}
        hub.clock.t += adminmod.SESSION_TTL_S + 1
        h = restart()
        assert h.admin._sessions == {}
        # a damaged file: nobody is signed in, nothing breaks
        path.write_text("{not json", encoding="utf-8")
        assert restart().admin._sessions == {}
    asyncio.run(go())
