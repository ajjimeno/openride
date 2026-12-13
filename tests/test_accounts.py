"""The online accounts service: database, password rules, and sign-up with email
confirmation through the real HTTP API. Mail goes to an in-memory outbox, the clock is
a variable, and nothing touches the network."""
import asyncio
import base64
import hashlib
import json
import re
import sqlite3
import sys
from urllib.parse import parse_qs, urlsplit

import pytest
from aiohttp.test_utils import TestClient, TestServer

from openride import cli
from openride.accounts import db, mail, passwords, providers, totp
from openride.accounts.app import Accounts, Config, ConfigError, RateLimiter, clean_email, clean_name
from openride.accounts.db import Store

GOOD = "plum-tractor-ninety-kite"
FAST = dict(time_cost=1, memory_cost=8, parallelism=1)       # Argon2 kept cheap so the suite stays quick


class Clock:
    def __init__(self):
        self.t = 1_800_000_000.0

    def __call__(self):
        return self.t


class Env:
    """One accounts service under test, with its browser."""

    def __init__(self, tmp_path, **cfg):
        self.clock, self.outbox, self.tmp = Clock(), mail.Outbox(), tmp_path
        self.cfg = Config(db_path=str(tmp_path / "accounts.db"), **cfg)
        self.breached = False
        self.acc = self.c = None
        self.browsers = []

    async def __aenter__(self):
        self.acc = Accounts(self.cfg, store=Store(self.cfg.db_path, now=self.clock), mailer=self.outbox,
                            hasher=passwords.Hasher(**FAST), breached=lambda p: self.breached)
        self.c = TestClient(TestServer(self.acc.app()))
        await self.c.start_server()
        return self

    async def __aexit__(self, *exc):
        for b in self.browsers:
            await b.session.close()
        await self.c.close()

    async def browser(self):
        """Another browser (its own cookies) on the same service."""
        b = TestClient(self.c.server)
        await b.start_server()
        self.browsers.append(b)
        return b

    async def csrf(self, url="/signup", c=None):
        r = await (c or self.c).get(url)
        return re.search(r'name="csrf" value="([^"]+)"', await r.text()).group(1)

    async def register(self, email="rider@example.com", password=GOOD, name="Ada Rider"):
        """An account with a confirmed address."""
        await self.sign_up(email, password, name)
        assert (await self.confirm(self.link())).status == 200
        self.outbox.sent.clear()

    async def login(self, email="rider@example.com", password=GOOD, c=None):
        c = c or self.c
        r = await c.post("/login", data={"csrf": await self.csrf("/login", c), "email": email, "password": password},
                         allow_redirects=False)
        await self.acc.idle()
        return r

    async def post(self, url, c=None, form_at=None, **data):
        """Post a form the way its page does: with the token that page carries."""
        c = c or self.c
        r = await c.post(url, data={"csrf": await self.csrf(form_at or url, c), **data}, allow_redirects=False)
        await self.acc.idle()
        return r

    async def logged_in(self, c=None):
        return (await (c or self.c).get("/account", allow_redirects=False)).status == 200

    @staticmethod
    def cookie(c, name="openride_session"):
        return {k.key: k.value for k in c.session.cookie_jar}.get(name)

    def reset_link(self, n=-1):
        return re.search(r"http://127\.0\.0\.1:8767(/reset\?token=\S+)", self.outbox.sent[n]["text"]).group(1)

    def sessions(self):
        return self.acc.store.db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]

    async def sign_up(self, email="rider@example.com", password=GOOD, name="Ada Rider", **over):
        form = {"csrf": await self.csrf(), "name": name, "email": email, "password": password,
                "password2": password, "terms": "yes", **over}
        r = await self.c.post("/signup", data={k: v for k, v in form.items() if v is not None}, allow_redirects=False)
        await self.acc.idle()
        return r

    def link(self, n=-1):
        """The path of the confirmation link in the nth email."""
        return re.search(r"http://127\.0\.0\.1:8767(/verify\?token=\S+)", self.outbox.sent[n]["text"]).group(1)

    async def confirm(self, path):
        r = await self.c.get(path)
        if r.status != 200:
            return r
        text = await r.text()
        fields = dict(re.findall(r'name="(csrf|token)" value="([^"]+)"', text))
        return await self.c.post("/verify", data=fields)

    def user(self, email="rider@example.com"):
        return self.acc.store.user_by_email(email)

    def count(self, table="users"):
        return self.acc.store.db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def run(test, tmp_path, **cfg):
    async def go():
        async with Env(tmp_path, **cfg) as e:
            await test(e)
    asyncio.run(go())


# ---------------------------------------------------------------- database --
def test_schema_is_created_once_and_private(tmp_path):
    path = tmp_path / "a" / "accounts.db"
    s = Store(path)
    assert s.version() == len(db.MIGRATIONS) and s.migrate() == 0
    if sys.platform != "win32":
        assert path.stat().st_mode & 0o077 == 0            # no one else on the server can read it
    s.close()
    again = Store(path)                                    # reopening keeps the data and runs nothing
    assert again.version() == len(db.MIGRATIONS)


def test_a_newer_database_is_refused(tmp_path):
    s = Store(tmp_path / "x.db")
    s.db.execute("PRAGMA user_version = 99")
    s.close()
    with pytest.raises(db.SchemaError, match="update openride"):
        Store(tmp_path / "x.db")


def test_a_failed_migration_changes_nothing(tmp_path, monkeypatch):
    Store(tmp_path / "x.db").close()
    monkeypatch.setattr(db, "MIGRATIONS", db.MIGRATIONS + ["CREATE TABLE half (id INTEGER); CREATE TABLE users (id INTEGER);"])
    with pytest.raises(sqlite3.Error):
        Store(tmp_path / "x.db")
    raw = sqlite3.connect(tmp_path / "x.db")
    assert raw.execute("PRAGMA user_version").fetchone()[0] == len(db.MIGRATIONS) - 1
    assert raw.execute("SELECT COUNT(*) FROM sqlite_master WHERE name = 'half'").fetchone()[0] == 0


def test_older_databases_are_brought_up_to_date(tmp_path):
    """Every earlier schema version migrates to the current one."""
    for start in range(len(db.MIGRATIONS)):
        path = tmp_path / f"v{start}.db"
        raw = sqlite3.connect(path)
        for n in range(start):
            raw.executescript(db.MIGRATIONS[n])
        raw.execute(f"PRAGMA user_version = {start}")
        raw.commit()
        raw.close()
        s = Store(path)
        assert s.version() == len(db.MIGRATIONS)
        assert s.sign_up("a@example.com", "A", "hash", "t")[0] == "new"


def test_one_account_per_address_and_tokens_are_stored_hashed(tmp_path):
    s = Store(tmp_path / "x.db")
    outcome, token = s.sign_up("a@example.com", "A", "hash", "t")
    assert outcome == "new"
    with pytest.raises(sqlite3.IntegrityError):
        s.db.execute("INSERT INTO users (email, display_name, password_hash, created_at, terms_version, terms_accepted_at) "
                     "VALUES ('a@example.com', 'B', 'h', 0, 't', 0)")
    stored = s.db.execute("SELECT token_hash FROM email_tokens").fetchone()[0]
    assert stored == hashlib.sha256(token.encode()).hexdigest() and token not in stored
    s.db.execute("DELETE FROM users")                      # deleting an account takes its links with it
    assert s.db.execute("SELECT COUNT(*) FROM email_tokens").fetchone()[0] == 0


# --------------------------------------------------------------- passwords --
@pytest.mark.parametrize("password", [
    "plum-tractor-ninety-kite", "correct horse battery staple", "alllowercaseandverylong", "fifteen-chars-ok",
    "ünïcödé pässwörd ok", "Tr0ub4dor&3xyzzy", "x" * 20 + "abcdefgh" * 13 + "1234",
    "rider-rides-uphill-slowly", "日本語のパスワードは長くてもいいです"])
def test_good_passwords_need_no_special_characters(password):
    assert passwords.problem(password, "rider@example.com", "Ada Rider") is None


@pytest.mark.parametrize("password,why", [
    ("short", "at least 15"), ("fourteen-chars", "at least 15"), ("x" * 129, "at most 128"),
    ("aaaaaaaaaaaaaaaa", "same few"), ("abababababababab", "same few"),
    ("passwordpassword", "first anyone"), ("PasswordPassword", "first anyone"), ("1234567890123456", "first anyone"),
    ("qwertyuiopasdfgh", "first anyone"), ("abcdefghijklmnop", "first anyone"), ("welcometoopenride", "first anyone"),
    ("xk7!qzxk7!qzxk7!qz", "pattern repeated"),
    ("rider@example.com", "email"), ("rider.long.name1", "email"), ("Ada Rider 2026!!", "name")])
def test_guessable_passwords_are_refused(password, why):
    email = "rider.long.name@example.com" if "long" in password else "rider@example.com"
    assert why in (passwords.problem(password, email, "Ada Rider") or "")


def test_breach_check_sends_only_a_hash_prefix(monkeypatch):
    digest = hashlib.sha1(GOOD.encode()).hexdigest().upper()
    asked = []

    def service(found):
        def answer(prefix):
            asked.append(prefix)
            return f"0000000000000000000000000000000000A:5\r\n{digest[5:]}:{found}\r\nFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF:0\r\n"
        return answer
    monkeypatch.setattr(passwords, "_pwned_range", service(42))
    assert passwords.breached(GOOD) is True
    assert asked == [digest[:5]] and len(asked[0]) == 5
    monkeypatch.setattr(passwords, "_pwned_range", service(0))       # a padding row is not a breach
    assert passwords.breached(GOOD) is False
    monkeypatch.setattr(passwords, "_pwned_range", lambda p: "nothing useful")
    assert passwords.breached(GOOD) is False


def test_breach_check_being_down_does_not_block_sign_up():
    assert passwords.breached(GOOD) is False               # conftest makes the service unreachable


def test_hashes_are_argon2id_and_use_the_whole_password():
    h = passwords.Hasher()                                 # the real, slow settings, once
    stored = h.hash(GOOD)
    assert stored.startswith("$argon2id$") and GOOD not in stored
    assert h.verify(stored, GOOD) and not h.verify(stored, GOOD + "x") and not h.verify("not a hash", GOOD)
    assert h.hash(GOOD) != stored                          # salted: the same password never hashes the same
    assert not h.needs_rehash(stored)
    assert passwords.Hasher(**FAST).needs_rehash(stored) is True     # other settings: upgrade at next login
    fast = passwords.Hasher(**FAST)
    long_a, long_b = "k" * 127 + "a", "k" * 127 + "b"      # nothing is cut off before hashing
    assert not fast.verify(fast.hash(long_a), long_b)


# -------------------------------------------------------------- mail, config --
def test_mail_never_crosses_the_network_unencrypted():
    assert mail.SmtpMailer("127.0.0.1", 1025).tls == "none"
    assert mail.SmtpMailer("smtp.example.org", 587).tls == "starttls"
    assert mail.SmtpMailer("smtp.example.org", 465).tls == "ssl"
    with pytest.raises(mail.MailError, match="without encryption"):
        mail.SmtpMailer("smtp.example.org", 25, tls="none")
    with pytest.raises(mail.MailError, match="unknown"):
        mail.SmtpMailer("127.0.0.1", 1025, tls="maybe")


def test_mail_failures_are_reported(unused_tcp_port_factory=None):
    import socket
    with socket.socket() as s:                             # a port nothing listens on
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    with pytest.raises(mail.MailError, match="could not send"):
        mail.SmtpMailer("127.0.0.1", port).send("rider@example.com", "Hi", "text")


def test_settings_that_would_weaken_sign_up_are_refused():
    Config().check()                                        # one computer, local inbox: fine
    Config(base_url="https://accounts.example.org/").check(public=True)
    for bad in (Config(behind_proxy=True), Config(base_url="http://accounts.example.org", behind_proxy=True)):
        with pytest.raises(ConfigError, match="https"):
            bad.check()
    with pytest.raises(ConfigError, match="https"):
        Config().check(public=True)
    for url in ("accounts.example.org", "ftp://x.example.org", "https://x.example.org/path", ""):
        with pytest.raises(ConfigError):
            Config(base_url=url).check()
    cfg = Config.from_env({"OPENRIDE_SMTP_PASSWORD": "hunter2-secret", "OPENRIDE_SMTP_PORT": "2525",
                           "OPENRIDE_ACCOUNTS_BREACH_CHECK": "0"})
    assert cfg.smtp_port == 2525 and cfg.breach_check is False and "hunter2" not in repr(cfg)
    with pytest.raises(ConfigError):
        Config.from_env({"OPENRIDE_SMTP_PORT": "smtp"})


def test_cli_refuses_to_go_public_without_an_https_address(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENRIDE_HOME", str(tmp_path))
    monkeypatch.delenv("OPENRIDE_ACCOUNTS_URL", raising=False)
    for argv in (["accounts", "--behind-proxy"], ["accounts", "--host", "0.0.0.0"]):
        with pytest.raises(SystemExit) as e:
            cli.main(argv)
        assert "https" in str(e.value)
    assert not (tmp_path / "accounts").exists()            # refused before anything was created


def test_addresses_and_names_are_normalised():
    assert clean_email("  Rider@Example.COM ") == "rider@example.com"
    assert clean_email("ｒｉｄｅｒ@example.com") == "rider@example.com"        # full-width look-alikes
    for bad in ("", "rider", "rider@", "@example.com", "rider@example", "a b@example.com", "rider@exa mple.com",
                "rider@example.com\nBcc: x@example.com", "<rider@example.com>", "a@b.com,c@d.com", "x" * 250 + "@example.com"):
        assert clean_email(bad) is None, bad
    assert clean_name("  Ada \t  Rider\x00\x1b[31m ") == "Ada Rider[31m"


def test_rate_limiter_counts_per_key_within_a_window():
    clock = Clock()
    rl = RateLimiter(now=clock)
    assert [rl.allow("a", 2, 60) for _ in range(3)] == [True, True, False]
    assert rl.allow("b", 2, 60)
    clock.t += 61
    assert rl.allow("a", 2, 60)


# ----------------------------------------------------------------- sign-up --
def test_sign_up_then_confirm_by_email(tmp_path):
    async def test(e):
        page = await e.c.get("/signup")
        html = await page.text()
        for attr in ('autocomplete="email"', 'autocomplete="new-password"', 'autocomplete="nickname"', 'minlength="15"',
                     'maxlength="128"', 'type="password"'):
            assert attr in html                            # what password managers need
        # pasting is never blocked, and the only script is our own file (it adds "Show password")
        assert "onpaste" not in html and re.findall(r"<script[^>]*>", html) == ['<script src="/static/accounts.js" defer>']
        cookie = page.headers["Set-Cookie"]
        assert "HttpOnly" in cookie and "SameSite=Strict" in cookie and "Secure" not in cookie

        r = await e.sign_up(email="  Rider@Example.COM ")
        assert r.status == 303 and r.headers["Location"] == "/signup/sent"
        u = e.user()
        assert u["display_name"] == "Ada Rider" and u["email_verified_at"] is None
        assert u["password_hash"].startswith("$argon2id$") and GOOD not in u["password_hash"]
        assert u["terms_version"] and u["terms_accepted_at"] == int(e.clock.t)
        m, = e.outbox.sent
        assert m["to"] == "rider@example.com" and "Confirm" in m["subject"] and GOOD not in m["text"]

        path = e.link()
        assert (await e.c.get(path)).status == 200         # looking at the link (a mail scanner) uses nothing up
        assert (await e.c.get(path)).status == 200 and e.user()["email_verified_at"] is None
        r = await e.confirm(path)
        assert r.status == 200 and "Welcome, Ada Rider" in await r.text()
        assert e.user()["email_verified_at"] == int(e.clock.t)
        assert (await e.c.get(path)).status == 400         # once only
        assert (await e.confirm(path)).status == 400
        assert (await e.c.post("/verify", data={"csrf": await e.csrf(), "token": path.split("=")[1]})).status == 400
    run(test, tmp_path)


def test_an_existing_account_is_not_revealed_or_changed(tmp_path):
    async def test(e):
        fresh = await e.sign_up()
        await e.confirm(e.link())
        before = dict(e.user())
        again = await e.sign_up(name="Mallory", password="another-good-password-here")
        other = await e.sign_up(email="new@example.com")
        # the same answer whether the address had an account or not
        assert (fresh.status, fresh.headers["Location"]) == (again.status, again.headers["Location"]) \
            == (other.status, other.headers["Location"])
        assert dict(e.user()) == before and e.count() == 2
        note = e.outbox.sent[1]
        assert note["to"] == "rider@example.com" and "already" in note["subject"] and "token=" not in note["text"]
    run(test, tmp_path)


def test_the_newest_unconfirmed_sign_up_wins(tmp_path):
    """Someone who signs up with another person's address gains nothing from it."""
    async def test(e):
        await e.sign_up(name="Mallory", password="mallorys-own-password")
        first = e.link()
        await e.sign_up(email="RIDER@example.com", name="Ada Rider")
        assert e.count() == 1 and len(e.outbox.sent) == 2
        assert (await e.c.get(first)).status == 400        # the earlier link is dead
        assert (await e.confirm(e.link())).status == 200
        u = e.user()
        assert u["display_name"] == "Ada Rider"
        assert e.acc.hasher.verify(u["password_hash"], GOOD) and not e.acc.hasher.verify(u["password_hash"], "mallorys-own-password")
    run(test, tmp_path)


def test_links_expire_and_abandoned_sign_ups_are_forgotten(tmp_path):
    async def test(e):
        await e.sign_up()
        await e.sign_up(email="kept@example.com")
        await e.confirm(e.link())
        e.clock.t += db.VERIFY_TTL_S - 1
        assert (await e.c.get(e.link(0))).status == 200
        e.clock.t += 2
        assert (await e.c.get(e.link(0))).status == 400
        assert (await e.confirm(e.link(0))).status == 400 and e.user()["email_verified_at"] is None
        assert e.acc.store.purge() == 0                    # not a day old yet
        e.clock.t += db.UNVERIFIED_TTL_S
        assert e.acc.store.purge() == 1
        assert e.user() is None and e.user("kept@example.com") is not None and e.count("email_tokens") == 0
    run(test, tmp_path)


@pytest.mark.parametrize("over,field,says", [
    ({"password": "short", "password2": "short"}, "password", "at least 15"),
    ({"password": "passwordpassword", "password2": "passwordpassword"}, "password", "first anyone"),
    ({"password2": "plum-tractor-ninety-kitf"}, "password2", "not the same"),
    ({"email": "not-an-email"}, "email", "valid email"),
    ({"email": "rider@example.com\r\nBcc: evil@example.com"}, "email", "valid email"),
    ({"name": "A"}, "name", "2 to 40"),
    ({"name": "x" * 41}, "name", "2 to 40"),
    ({"terms": None}, None, "agree to the terms"),
    ({"name": None, "email": None, "password": None, "password2": None, "terms": None}, "email", "valid email"),
])
def test_bad_forms_are_explained_and_create_nothing(tmp_path, over, field, says):
    async def test(e):
        r = await e.sign_up(**over)
        html = await r.text()
        assert r.status == 400 and says in html
        if field:
            assert f'id="{field}-error"' in html
        assert GOOD not in html and "passwordpassword" not in html      # a password is never sent back
        assert e.count() == 0 and not e.outbox.sent
    run(test, tmp_path)


def test_a_breached_password_is_refused(tmp_path):
    async def test(e):
        e.breached = True
        r = await e.sign_up()
        assert r.status == 400 and "data breach" in await r.text() and e.count() == 0
        e.breached = False
        assert (await e.sign_up()).status == 303
    run(test, tmp_path)


def test_hostile_text_is_stored_and_shown_inertly(tmp_path):
    async def test(e):
        name = "<script>alert(1)</script>"
        r = await e.sign_up(name=name, password="short")
        html = await r.text()
        assert "<script>" not in html and "&lt;script&gt;alert(1)&lt;/script&gt;" in html
        r = await e.sign_up(email='"><img src=x>@example.com', password="short")
        assert "<img" not in await r.text()

        await e.sign_up(name="Robert'); DROP TABLE users;--", email="bobby@example.com")
        assert e.user("bobby@example.com")["display_name"] == "Robert'); DROP TABLE users;--" and e.count() == 1
        await e.sign_up(name=name, email="x@example.com")
        r = await e.confirm(e.link())
        assert "<script>" not in await r.text() and e.user("x@example.com")["email_verified_at"]
        assert (await e.sign_up(email="' OR '1'='1")).status == 400
        assert (await e.c.get("/verify", params={"token": "' OR '1'='1"})).status == 400
        assert (await e.c.get("/verify", params={"token": "x" * 5000})).status == 400
    run(test, tmp_path)


def test_forms_from_other_sites_are_refused(tmp_path):
    async def test(e):
        form = {"name": "Ada Rider", "email": "rider@example.com", "password": GOOD, "password2": GOOD, "terms": "yes"}
        token = await e.csrf()
        e.c.session.cookie_jar.clear()                     # another site can't send our cookie
        assert (await e.c.post("/signup", data={**form, "csrf": token})).status == 403
        await e.csrf()                                     # a cookie, but a token the page never issued
        for forged in ("", "x" * 32, None):
            data = {**form, **({"csrf": forged} if forged is not None else {})}
            assert (await e.c.post("/signup", data=data)).status == 403
        assert (await e.c.post("/verify", data={"token": "anything"})).status == 403
        assert e.count() == 0 and not e.outbox.sent
    run(test, tmp_path)


def test_bots_and_floods_get_nowhere(tmp_path):
    async def test(e):
        r = await e.sign_up(website="http://spam.example")          # the hidden field only a bot fills in
        assert r.status == 303 and e.count() == 0 and not e.outbox.sent

        for _ in range(5):                                 # one inbox can't be flooded through us
            assert (await e.sign_up()).status == 303
        assert len(e.outbox.sent) == 3
        e.clock.t += 3601
        await e.sign_up()
        assert len(e.outbox.sent) == 4

        for i in range(20):
            last = await e.sign_up(email=f"r{i}@example.com")
        assert last.status == 429 and e.count() < 12       # 10 an hour from one network address
    run(test, tmp_path)


def test_the_proxy_header_counts_only_behind_a_proxy(tmp_path):
    async def attempts(e):
        form = {"csrf": await e.csrf(), "name": "Ada", "email": "x", "password": "p", "password2": "p"}
        # the cookie by hand: behind the proxy it is Secure, and this test client speaks plain http
        headers = {"Cookie": f"__Host-openride_csrf={form['csrf']}"}
        return [(await e.c.post("/signup", data=form, headers={**headers, "X-Forwarded-For": f"203.0.113.{i}"})).status
                for i in range(12)]

    async def direct(e):
        assert (await attempts(e))[-1] == 429              # a made-up header doesn't dodge the limit

    async def proxied(e):
        assert set(await attempts(e)) == {400}             # behind the proxy each rider is counted apart
    run(direct, tmp_path / "a")
    run(proxied, tmp_path / "b", behind_proxy=True, base_url="https://accounts.example.org")


def test_sign_up_survives_the_mail_server_being_down(tmp_path):
    async def test(e):
        def down(to, subject, text):
            raise mail.MailError("connection refused")
        e.acc.mailer.send = down
        r = await e.sign_up()
        assert r.status == 303 and e.count() == 1          # signing up again later sends a new link
    run(test, tmp_path)


def test_every_page_carries_the_security_headers(tmp_path):
    async def test(e):
        for url, status in (("/signup", 200), ("/signup/sent", 200), ("/terms", 200), ("/privacy", 200),
                            ("/verify?token=nope", 400), ("/nothing-here", 404), ("/healthz", 200),
                            ("/login", 200), ("/forgot", 200), ("/forgot/sent", 200), ("/reset?token=nope", 400)):
            r = await e.c.get(url)
            assert r.status == status, url
            h = r.headers
            assert "default-src 'none'" in h["Content-Security-Policy"] and "frame-ancestors 'none'" in h["Content-Security-Policy"]
            assert h["X-Content-Type-Options"] == "nosniff" and h["Referrer-Policy"] == "no-referrer"
            assert h["Cache-Control"] == "no-store" and "Strict-Transport-Security" not in h
        r = await e.c.get("/", allow_redirects=False)
        assert r.status == 303 and r.headers["Location"] == "/login" and "Content-Security-Policy" in r.headers
        css = await e.c.get("/static/accounts.css")
        assert css.status == 200 and css.content_type == "text/css" and "Cache-Control" not in css.headers
        js = await e.c.get("/static/accounts.js")
        assert js.status == 200 and "javascript" in js.content_type and "Show password" in await js.text()
        policy = js.headers["Content-Security-Policy"]     # our own script file, and nothing written into a page
        assert "script-src 'self'" in policy and "unsafe-inline" not in policy and "unsafe-eval" not in policy
        assert (await e.c.get("/healthz")).status == 200 and (await (await e.c.get("/healthz")).json())["ok"] is True
        big = await e.c.post("/signup", data={"name": "x" * 200_000})
        assert big.status == 413
    run(test, tmp_path)


def test_https_turns_on_secure_cookies_and_hsts(tmp_path):
    async def test(e):
        r = await e.c.get("/signup")
        assert "Secure" in r.headers["Set-Cookie"] and "max-age=31536000" in r.headers["Strict-Transport-Security"]
        e.acc.store.sign_up("rider@example.com", "Ada", "hash", "t")
    run(test, tmp_path, base_url="https://accounts.example.org", behind_proxy=True)


def test_rate_limiter_can_count_failures_only():
    clock = Clock()
    rl = RateLimiter(now=clock)
    assert not rl.blocked("a", 2, 60)
    rl.hit("a"), rl.hit("a")
    assert rl.blocked("a", 2, 60) and not rl.blocked("b", 2, 60)
    rl.clear("a")
    assert not rl.blocked("a", 2, 60)
    rl.hit("a"), rl.hit("a")
    clock.t += 61
    assert not rl.blocked("a", 2, 60) and "a" not in rl.hits       # quiet keys are forgotten


def test_accounts_survive_the_move_to_sessions(tmp_path):
    """A database from before logging in existed keeps its riders."""
    path = tmp_path / "v1.db"
    raw = sqlite3.connect(path)
    raw.executescript(db.MIGRATIONS[0])
    raw.execute("INSERT INTO users (email, display_name, password_hash, created_at, email_verified_at, terms_version, "
                "terms_accepted_at) VALUES ('rider@example.com', 'Ada', 'hash', 5, 6, 't', 5)")
    raw.execute("PRAGMA user_version = 1")
    raw.commit()
    raw.close()
    s = Store(path)
    u = s.user_by_email("rider@example.com")
    assert s.version() == len(db.MIGRATIONS) and u["display_name"] == "Ada" and u["password_changed_at"] is None
    assert s.session_user(s.create_session(u["id"]))["email"] == "rider@example.com"


# ------------------------------------------------------ logging in and out --
def test_log_in_and_out(tmp_path):
    async def test(e):
        await e.register()
        html = await (await e.c.get("/login")).text()
        assert 'autocomplete="username"' in html and 'autocomplete="current-password"' in html
        for url in ("/account", "/account/password"):
            r = await e.c.get(url, allow_redirects=False)
            assert r.status == 303 and r.headers["Location"] == "/login"

        r = await e.login(password="not-the-right-password")
        assert r.status == 401 and "Wrong email or password." in await r.text() and e.sessions() == 0
        r = await e.login(email="  RIDER@example.com ")
        assert r.status == 303 and r.headers["Location"] == "/account"
        cookie = next(v for v in r.headers.getall("Set-Cookie") if v.startswith("openride_session="))
        assert "HttpOnly" in cookie and "SameSite=Lax" in cookie and "Max-Age=2592000" in cookie and "Secure" not in cookie
        token = e.cookie(e.c)
        stored, = [row[0] for row in e.acc.store.db.execute("SELECT token_hash FROM sessions")]
        assert stored == hashlib.sha256(token.encode()).hexdigest()       # a copy of the database logs nobody in

        page = await (await e.c.get("/account")).text()
        assert "Ada Rider" in page and "rider@example.com" in page
        assert (await e.c.get("/login", allow_redirects=False)).headers["Location"] == "/account"
        assert (await e.c.get("/", allow_redirects=False)).headers["Location"] == "/account"

        r = await e.post("/logout", form_at="/account")
        assert r.status == 303 and r.headers["Location"] == "/login" and not await e.logged_in()
        assert e.sessions() == 0 and e.cookie(e.c) is None
        # the old cookie, replayed by someone who copied it: the login is gone on the server
        r = await e.c.get("/account", headers={"Cookie": f"openride_session={token}"}, allow_redirects=False)
        assert r.status == 303
    run(test, tmp_path)


def test_a_wrong_password_and_an_unknown_address_look_the_same(tmp_path):
    async def test(e):
        await e.register()
        wrong = await e.login(password="not-the-right-password")
        ghost = await e.login(email="ghost@example.com")
        odd = await e.login(email="not an address")
        texts = [re.sub(r'value="[^"]*"', "", await r.text()) for r in (wrong, ghost, odd)]
        assert wrong.status == ghost.status == odd.status == 401 and texts[0] == texts[1] == texts[2]
        r = await e.login(email='"><script>alert(1)</script>')
        assert "<script>" not in await r.text()
    run(test, tmp_path)


def test_an_unconfirmed_account_cannot_log_in(tmp_path):
    async def test(e):
        await e.sign_up()
        r = await e.login()
        assert r.status == 403 and "Confirm your email" in await r.text() and e.sessions() == 0
        assert (await e.login(password="not-the-right-password")).status == 401      # and only its owner learns why
    run(test, tmp_path)


def test_guessing_passwords_is_slowed_down(tmp_path):
    async def test(e):
        await e.register()
        await e.register("other@example.com")
        for who in ("rider@example.com", "ghost@example.com"):       # the same for an address with no account
            assert [(await e.login(who, "wrong-guess-number-%d" % i)).status for i in range(6)] == [401] * 5 + [429]
        r = await e.login()                                           # even the right password has to wait
        assert r.status == 429 and "Too many attempts" in await r.text() and e.sessions() == 0
        assert (await e.login("other@example.com")).status == 303    # other riders are not held up
        e.clock.t += 901
        assert (await e.login()).status == 303

        # a success wipes the slate: four slips, a login, four more slips, and still not blocked
        b = await e.browser()
        for _ in range(2):
            assert [(await e.login("other@example.com", "wrong-guess", c=b)).status for i in range(4)] == [401] * 4
            assert (await e.login("other@example.com", c=b)).status == 303
            await e.post("/logout", c=b, form_at="/account")
    run(test, tmp_path)


def test_one_network_address_cannot_try_many_accounts(tmp_path):
    async def test(e):
        await e.register()
        statuses = [(await e.login(f"r{i}@example.com", "wrong-guess")).status for i in range(21)]
        assert statuses == [401] * 20 + [429] and (await e.login()).status == 429
        e.clock.t += 901
        assert (await e.login()).status == 303
    run(test, tmp_path)


def test_logins_end_after_a_month_or_two_idle_weeks(tmp_path):
    async def test(e):
        await e.register()
        await e.login()
        for _ in range(2):                                 # visiting keeps it alive...
            e.clock.t += 13 * 86400
            assert await e.logged_in()
        e.clock.t += 5 * 86400                             # ...but not past a month
        assert not await e.logged_in()

        await e.login()
        e.clock.t += 14 * 86400 + 1                        # two weeks without a visit
        assert not await e.logged_in()
        assert e.sessions() == 2 and e.acc.store.purge() == 0 and e.sessions() == 0
    run(test, tmp_path)


def test_every_login_is_a_new_session(tmp_path):
    async def test(e):
        await e.register()
        planted = "attacker-chosen-session-value-0123456789"
        e.c.session.cookie_jar.update_cookies({"openride_session": planted}, e.c.make_url("/"))
        assert not await e.logged_in()
        assert (await e.login()).status == 303
        first = e.cookie(e.c)
        assert first != planted and await e.logged_in()    # a cookie set before logging in is never adopted
        r = await e.c.get("/account", headers={"Cookie": f"openride_session={planted}"}, allow_redirects=False)
        b = await e.browser()
        await e.login(c=b)
        assert e.cookie(b) not in (first, planted) and e.sessions() == 2
        assert await e.logged_in() and await e.logged_in(b)

        r = await e.post("/logout/everywhere", c=b, form_at="/account")
        assert r.status == 303 and e.sessions() == 0 and not await e.logged_in() and not await e.logged_in(b)
    run(test, tmp_path)


def test_logged_in_forms_are_tied_to_the_login(tmp_path):
    async def test(e):
        await e.register()
        await e.register("other@example.com")
        anonymous = await e.csrf("/login")
        e.c.session.cookie_jar.clear()
        assert (await e.c.post("/login", data={"csrf": anonymous, "email": "rider@example.com", "password": GOOD})).status == 403
        await e.login()
        b = await e.browser()
        await e.login("other@example.com", c=b)
        theirs = await e.csrf("/account", b)
        for forged in (None, "", anonymous, theirs):       # another site, or another rider, can't post our forms
            data = {} if forged is None else {"csrf": forged}
            assert (await e.c.post("/logout", data=data, allow_redirects=False)).status == 403
            assert (await e.c.post("/logout/everywhere", data=data, allow_redirects=False)).status == 403
            r = await e.c.post("/account/password", data={**data, "current": GOOD, "password": "a-brand-new-passphrase",
                                                          "password2": "a-brand-new-passphrase"}, allow_redirects=False)
            assert r.status == 403
        assert await e.logged_in() and (await e.login(c=await e.browser())).status == 303     # nothing changed
        assert (await e.c.post("/logout", data={}, allow_redirects=False)).status == 403
        c = await e.browser()                              # logged out already: nothing to protect
        assert (await c.post("/logout", data={}, allow_redirects=False)).headers["Location"] == "/login"
    run(test, tmp_path)


def test_old_hashes_are_upgraded_at_login(tmp_path):
    async def test(e):
        await e.register()
        old = e.user()["password_hash"]
        e.acc.hasher = passwords.Hasher(time_cost=2, memory_cost=16, parallelism=1)      # the settings were raised
        assert (await e.login()).status == 303
        new = e.user()["password_hash"]
        assert new != old and "t=2" in new and e.acc.hasher.verify(new, GOOD)
        assert e.user()["password_changed_at"] is None and await e.logged_in()           # same password: nobody is logged out
        await e.post("/logout", form_at="/account")
        assert (await e.login()).status == 303 and e.user()["password_hash"] == new      # and only once
    run(test, tmp_path)


def test_https_logins_use_a_host_bound_secure_cookie(tmp_path):
    async def test(e):
        uid = e.acc.store.db.execute(
            "INSERT INTO users (email, display_name, password_hash, created_at, email_verified_at, terms_version, "
            "terms_accepted_at) VALUES ('rider@example.com', 'Ada', ?, 1, 1, 't', 1)", (e.acc.hasher.hash(GOOD),)).lastrowid
        csrf = await e.csrf("/login")                      # the cookie by hand: it is Secure, the test client is not
        r = await e.c.post("/login", data={"csrf": csrf, "email": "rider@example.com", "password": GOOD},
                           headers={"Cookie": f"__Host-openride_csrf={csrf}"}, allow_redirects=False)
        cookie = next(v for v in r.headers.getall("Set-Cookie") if "session" in v)
        assert r.status == 303 and cookie.startswith("__Host-openride_session=")
        assert "Secure" in cookie and "HttpOnly" in cookie and "SameSite=Lax" in cookie and "Path=/" in cookie and "Domain" not in cookie
        token = cookie.split("=", 1)[1].split(";")[0]
        r = await e.c.get("/account", headers={"Cookie": f"__Host-openride_session={token}"})
        assert r.status == 200 and uid
        r = await e.c.get("/account", headers={"Cookie": f"openride_session={token}"}, allow_redirects=False)
        assert r.status == 303                             # the plain name is not accepted over https
    run(test, tmp_path, base_url="https://accounts.example.org", behind_proxy=True)


# --------------------------------------------------------------- passwords --
NEW = "walnut-ferry-ticket-cloud"


def test_change_password(tmp_path):
    async def test(e):
        await e.register()
        await e.login()
        b = await e.browser()
        await e.login(c=b)
        e.outbox.sent.clear()                              # the "new login" notice for the second browser
        before = e.cookie(e.c)

        async def change(**over):
            form = {"current": GOOD, "password": NEW, "password2": NEW, **over}
            return await e.post("/account/password", **form)
        for over, says in (({"current": "not-my-current-password"}, "not your current password"),
                           ({"password": "short", "password2": "short"}, "at least 15"),
                           ({"password2": NEW + "x"}, "not the same"),
                           ({"password": GOOD, "password2": GOOD}, "different from the current"),
                           ({"password": "rider@example.com1", "password2": "rider@example.com1"}, "your email")):
            r = await change(**over)
            html = await r.text()
            assert r.status == 400 and says in html and GOOD not in html and NEW not in html
        e.breached = True
        assert "data breach" in await (await change()).text()
        e.breached = False
        assert e.acc.hasher.verify(e.user()["password_hash"], GOOD) and not e.outbox.sent and await e.logged_in(b)

        r = await change()
        assert r.status == 303 and r.headers["Location"] == "/account?changed"
        assert "has been changed" in await (await e.c.get("/account?changed")).text()
        u = e.user()
        assert e.acc.hasher.verify(u["password_hash"], NEW) and u["password_changed_at"] == int(e.clock.t)
        # this browser stays in, on a new session; every other login is over
        assert await e.logged_in() and e.cookie(e.c) != before and not await e.logged_in(b) and e.sessions() == 1
        r = await e.c.get("/account", headers={"Cookie": f"openride_session={before}"}, allow_redirects=False)
        m, = e.outbox.sent
        assert m["to"] == "rider@example.com" and "was changed" in m["subject"] and "/forgot" in m["text"]
        assert NEW not in m["text"] and GOOD not in m["text"]
        assert (await e.login(c=b)).status == 401 and (await e.login(password=NEW, c=b)).status == 303
    run(test, tmp_path)


def test_changing_a_password_needs_the_login_and_the_current_password(tmp_path):
    async def test(e):
        await e.register()
        r = await e.c.post("/account/password", data={"current": GOOD, "password": NEW, "password2": NEW}, allow_redirects=False)
        assert r.status == 303 and r.headers["Location"] == "/login"
        await e.login()
        guesses = [(await e.post("/account/password", current=f"guess-number-{i}-wrong", password=NEW, password2=NEW)).status
                   for i in range(6)]
        assert guesses == [400] * 5 + [429]                # a borrowed browser can't guess its way in
        r = await e.post("/account/password", current=GOOD, password=NEW, password2=NEW)
        assert r.status == 429 and e.acc.hasher.verify(e.user()["password_hash"], GOOD)
        e.clock.t += 901
        assert (await e.post("/account/password", current=GOOD, password=NEW, password2=NEW)).status == 303
    run(test, tmp_path)


def test_forgot_password_answers_everyone_the_same(tmp_path):
    async def test(e):
        await e.register()
        await e.sign_up("unconfirmed@example.com")
        e.outbox.sent.clear()
        answers = [await e.post("/forgot", email=who) for who in ("Rider@Example.com", "ghost@example.com", "unconfirmed@example.com")]
        assert {(r.status, r.headers["Location"]) for r in answers} == {(303, "/forgot/sent")}
        m, = e.outbox.sent                                 # only the real, confirmed account gets mail
        assert m["to"] == "rider@example.com" and "/reset?token=" in m["text"] and "30 minutes" in m["text"]
        r = await e.post("/forgot", email="not an address")
        assert r.status == 400 and "valid email" in await r.text()
        stored, = [row[0] for row in e.acc.store.db.execute("SELECT token_hash FROM email_tokens WHERE purpose = 'reset'")]
        assert stored == hashlib.sha256(e.reset_link().split("=")[1].encode()).hexdigest()
    run(test, tmp_path)


def test_reset_a_forgotten_password(tmp_path):
    async def test(e):
        await e.register()
        await e.login()
        b = await e.browser()
        await e.login(c=b)
        await e.post("/forgot", email="rider@example.com", c=await e.browser())
        link = e.reset_link()
        e.outbox.sent.clear()
        c = await e.browser()                              # the rider opens the email on yet another device

        async def reset(password, c=c):
            page = await (await c.get(link)).text()
            fields = dict(re.findall(r'name="(csrf|token)" value="([^"]+)"', page))
            r = await c.post("/reset", data={**fields, "password": password, "password2": password})
            await e.acc.idle()
            return r
        assert (await c.get(link)).status == 200 and (await c.get(link)).status == 200       # opening it uses nothing up
        r = await reset("short")
        assert r.status == 400 and "at least 15" in await r.text()
        e.breached = True
        assert "data breach" in await (await reset(NEW)).text()
        e.breached = False
        assert e.acc.hasher.verify(e.user()["password_hash"], GOOD) and await e.logged_in()  # a refused password changes nothing

        r = await reset(NEW)
        assert r.status == 200 and "Password changed" in await r.text()
        u = e.user()
        assert e.acc.hasher.verify(u["password_hash"], NEW) and u["password_hash"].startswith("$argon2id$")
        assert u["password_changed_at"] == int(e.clock.t)
        assert e.sessions() == 0 and not await e.logged_in() and not await e.logged_in(b)    # whoever had got in is out
        m, = e.outbox.sent
        assert "was changed" in m["subject"] and NEW not in m["text"]
        assert (await c.get(link)).status == 400           # once only
        fields = {"csrf": await e.csrf("/forgot", c), "token": link.split("=")[1], "password": GOOD, "password2": GOOD}
        assert (await c.post("/reset", data=fields)).status == 400
        assert (await e.login()).status == 401 and (await e.login(password=NEW)).status == 303
    run(test, tmp_path)


def test_reset_links_expire_and_only_the_newest_works(tmp_path):
    async def test(e):
        await e.register()
        await e.post("/forgot", email="rider@example.com")
        await e.post("/forgot", email="rider@example.com")
        first, second = e.reset_link(0), e.reset_link(1)
        assert (await e.c.get(first)).status == 400 and (await e.c.get(second)).status == 200
        e.clock.t += db.RESET_TTL_S - 1
        assert (await e.c.get(second)).status == 200
        e.clock.t += 2
        assert (await e.c.get(second)).status == 400
        fields = {"csrf": await e.csrf("/forgot"), "token": second.split("=")[1], "password": NEW, "password2": NEW}
        assert (await e.c.post("/reset", data=fields)).status == 400 and e.acc.hasher.verify(e.user()["password_hash"], GOOD)

        e.clock.t += 3600                                  # changing the password kills a pending reset link
        await e.post("/forgot", email="rider@example.com")
        pending = e.reset_link()
        assert (await e.c.get(pending)).status == 200
        await e.login()
        assert (await e.post("/account/password", current=GOOD, password=NEW, password2=NEW)).status == 303
        assert (await e.c.get(pending)).status == 400
    run(test, tmp_path)


def test_a_link_only_does_what_it_was_sent_for(tmp_path):
    async def test(e):
        await e.sign_up("new@example.com")
        confirm_token = e.link().split("=")[1]
        await e.register()
        await e.post("/forgot", email="rider@example.com")
        reset_token = e.reset_link().split("=")[1]
        assert (await e.c.get("/reset", params={"token": confirm_token})).status == 400
        assert (await e.c.get("/verify", params={"token": reset_token})).status == 400
        csrf = await e.csrf("/forgot")
        r = await e.c.post("/reset", data={"csrf": csrf, "token": confirm_token, "password": NEW, "password2": NEW})
        assert r.status == 400 and e.user("new@example.com")["email_verified_at"] is None
        assert (await e.c.post("/verify", data={"csrf": csrf, "token": reset_token})).status == 400
        assert (await e.c.get(e.reset_link())).status == 200                 # and trying didn't use it up
    run(test, tmp_path)


def test_reset_requests_are_limited(tmp_path):
    async def test(e):
        await e.register()
        for _ in range(5):                                 # one inbox can't be flooded through us:
            assert (await e.post("/forgot", email="rider@example.com")).status == 303
        assert len(e.outbox.sent) == 2                     # three emails an hour, and signing up was one
        statuses = [(await e.post("/forgot", email=f"r{i}@example.com")).status for i in range(6)]
        assert statuses == [303] * 5 + [429]               # ten an hour from one network address
        assert (await e.c.post("/forgot", data={"email": "rider@example.com"})).status == 403
    run(test, tmp_path)


# ------------------------------------------ NIST SP 800-63B-4 follow-ups --
def test_the_minimum_is_fifteen_characters_counted_as_people_count(tmp_path):
    assert passwords.MIN_LENGTH == 15
    assert passwords.problem("a" * 7 + "bcdefgh") and passwords.problem("fourteen-chars") is not None
    assert passwords.problem("exactly-fifteen") is None
    # one accented letter is one character, however the keyboard sent it
    composed, decomposed = "caf\u00e9-au-lait-x", "cafe\u0301-au-lait-x"
    assert len(composed) == 14 and len(decomposed) == 15
    assert "at least 15" in passwords.problem(composed) and "at least 15" in passwords.problem(decomposed)

    async def test(e):
        r = await e.sign_up(password="fourteen-chars")
        assert r.status == 400 and "at least 15" in await r.text() and e.count() == 0
        assert (await e.sign_up(password="exactly-fifteen")).status == 303
    run(test, tmp_path)


def test_a_password_is_the_same_however_its_accents_were_typed(tmp_path):
    composed, decomposed = "\u00e9t\u00e9-\u00e0-v\u00e9lo-toujours", "e\u0301te\u0301-a\u0300-ve\u0301lo-toujours"
    assert composed != decomposed and passwords.normalize(decomposed) == composed
    h = passwords.Hasher(**FAST)
    assert h.verify(h.hash(decomposed), composed) and h.verify(h.hash(composed), decomposed)
    assert not h.verify(h.hash(composed), "ete-a-velo-toujours")          # but an accent is still not optional

    async def test(e):
        await e.register(password=decomposed)              # signed up on a laptop...
        assert (await e.login(password=composed)).status == 303           # ...logs in from a phone
        r = await e.post("/account/password", current=decomposed, password=NEW, password2=NEW)
        assert r.status == 303
    run(test, tmp_path)


def test_breach_check_uses_the_normalised_password(monkeypatch):
    asked = []
    monkeypatch.setattr(passwords, "_pwned_range", lambda prefix: asked.append(prefix) or "")
    passwords.breached("e\u0301te\u0301-toujours-ici")
    passwords.breached("\u00e9t\u00e9-toujours-ici")
    assert len(asked) == 2 and asked[0] == asked[1]


def test_limits_are_kept_in_the_database_without_names(tmp_path):
    s = Store(tmp_path / "x.db", now=(clock := Clock()))
    assert [s.add_attempt("login:rider@example.com", 2, 60) for _ in range(3)] == [True, True, False]
    assert s.attempts("login:rider@example.com", 60) == 2 and s.attempts("login:other@example.com", 60) == 0
    dump = " ".join(str(v) for row in s.db.execute("SELECT * FROM attempts") for v in row)
    assert "rider" not in dump and "example" not in dump   # only a hash of the key is written down
    s.add_attempt("login:rider@example.com")               # a plain count ignores the limit
    assert s.attempts("login:rider@example.com", 60) == 3
    clock.t += 61
    assert s.attempts("login:rider@example.com", 60) == 0 and s.add_attempt("login:rider@example.com", 2, 60)
    s.clear_attempts("login:rider@example.com")
    assert s.attempts("login:rider@example.com", 60) == 0
    s.add_attempt("old")
    clock.t += db.ATTEMPTS_KEEP_S + 1
    s.add_attempt("new")
    s.purge()
    assert s.db.execute("SELECT COUNT(*) FROM attempts").fetchone()[0] == 1


def test_restarting_the_service_gives_no_fresh_guesses(tmp_path):
    async def go():
        async with Env(tmp_path) as e:
            await e.register()
            assert [(await e.login(password=f"wrong-guess-number-{i}")).status for i in range(5)] == [401] * 5
            for i in range(3):
                await e.post("/forgot", email="rider@example.com")
            sent = len(e.outbox.sent)
        async with Env(tmp_path) as e:                     # the same database, a new process
            r = await e.login()
            assert r.status == 429 and "Too many attempts" in await r.text()
            await e.post("/forgot", email="rider@example.com")
            assert sent == 2 and not e.outbox.sent         # the email allowance carried over too
            e.clock.t += 3601
            assert (await e.login()).status == 303
    asyncio.run(go())


def test_the_in_memory_limiter_still_works_as_a_stand_in(tmp_path):
    async def go():
        async with Env(tmp_path) as e:
            e.acc.limiter = RateLimiter(now=e.clock)
            await e.register()
            assert [(await e.login(password="wrong-guess-again")).status for i in range(6)] == [401] * 5 + [429]
            assert e.count("attempts") == 0                # nothing was written down
    asyncio.run(go())


# =========================================================== two-step login --
def test_authenticator_codes_follow_the_standard():
    secret = base64.b32encode(b"12345678901234567890").decode()       # RFC 6238, appendix B
    assert [totp.code_at(secret, t // 30) for t in (59, 1111111109, 1234567890, 2000000000)] == ["287082", "081804", "005924", "279037"]
    now = 1111111109
    assert totp.verify(secret, "081804", now) == now // 30
    assert totp.verify(secret, " 081 804 ", now) == now // 30          # typed with spaces
    assert totp.verify(secret, "081804", now + 30) == now // 30 and totp.verify(secret, "081804", now - 30) == now // 30
    assert totp.verify(secret, "081804", now + 61) is None             # two steps late
    assert totp.verify(secret, "081804", now, last_step=now // 30) is None      # already used
    for junk in ("", "08180", "0818045", "abcdef", "０８１８０４", "081804\n1"):
        assert totp.verify(secret, junk, now) is None
    fresh = totp.new_secret()
    assert len(fresh) == 32 and fresh != totp.new_secret() and base64.b32decode(fresh)
    assert totp.uri(fresh, "rider+x@example.com").startswith("otpauth://totp/openride:rider%2Bx%40example.com?secret=" + fresh)
    codes = totp.new_recovery_codes()
    assert len(set(codes)) == 10 and all(re.fullmatch(r"[a-z2-9]{4}-[a-z2-9]{4}-[a-z2-9]{4}", c) for c in codes)
    assert totp.recovery_hash(1, codes[0]) == totp.recovery_hash(1, codes[0].upper().replace("-", " "))
    assert totp.recovery_hash(1, codes[0]) != totp.recovery_hash(2, codes[0]) and codes[0] not in totp.recovery_hash(1, codes[0])


def app_code(e, secret):
    return totp.code_at(secret, int(e.clock.t // 30))


async def turn_on_two_step(e, c=None, password=GOOD):
    """Set up two-step login the way a rider does. Returns the app's secret and the recovery codes."""
    r = await e.post("/account/2fa/start", c=c, form_at="/account/security", current=password)
    assert r.status == 200
    secret = re.search(r'<code class="key">([A-Z2-7 ]+)</code>', await r.text()).group(1).replace(" ", "")
    proof = re.search(r'name="setup" value="([^"]+)"', await r.text()).group(1)
    r = await e.post("/account/2fa/confirm", setup=proof, c=c, form_at="/account/security", code=app_code(e, secret))
    html = await r.text()
    assert r.status == 200 and "Two-step login is on" in html
    e.clock.t += 30                                        # a code works once: the next login needs the next one
    return secret, re.search(r'<pre class="codes">([^<]+)</pre>', html).group(1).split()


def test_two_step_login(tmp_path):
    async def test(e):
        await e.register()
        await e.login()
        assert "Off." in await (await e.c.get("/account/security")).text()
        r = await e.post("/account/2fa/start", form_at="/account/security", current="not-the-right-password")
        assert r.status == 400 and "not your password" in await r.text() and e.user()["totp_secret"] is None
        r = await e.post("/account/2fa/start", form_at="/account/security", current=GOOD)
        html = await r.text()
        secret = re.search(r'<code class="key">([A-Z2-7 ]+)</code>', html).group(1).replace(" ", "")
        assert "otpauth://totp/openride:rider%40example.com" in html and e.user()["totp_enabled_at"] is None
        proof = re.search(r'name="setup" value="([^"]+)"', html).group(1)
        r = await e.post("/account/2fa/confirm", form_at="/account/security", setup=proof, code="000000")
        assert r.status == 400 and "not right" in await r.text() and secret.replace(" ", "")[:4] in await r.text()
        assert (await e.login(c=await e.browser())).headers["Location"] == "/account"       # not on until confirmed
        e.outbox.sent.clear()

        used = app_code(e, secret)
        r = await e.post("/account/2fa/confirm", form_at="/account/security", setup=proof, code=used)
        html = await r.text()
        codes = re.search(r'<pre class="codes">([^<]+)</pre>', html).group(1).split()
        assert r.status == 200 and len(codes) == 10 and "shown only now" in html
        u = e.user()
        assert u["totp_enabled_at"] == int(e.clock.t) and e.acc.store.recovery_codes_left(u["id"]) == 10
        stored = " ".join(row[0] for row in e.acc.store.db.execute("SELECT code_hash FROM recovery_codes"))
        assert not any(c in stored for c in codes)         # recovery codes are kept as hashes
        m, = e.outbox.sent
        assert "turned on" in m["subject"] and secret not in m["text"]
        page = await (await e.c.get("/account/security")).text()
        assert "Recovery codes left: <b>10</b>" in page and secret not in page and codes[0] not in page

        # now logging in takes both steps
        b = await e.browser()
        r = await e.login(c=b)
        assert r.status == 303 and r.headers["Location"] == "/login/code" and not await e.logged_in(b)
        assert e.cookie(b) is None and e.cookie(b, "openride_step2")
        form = await (await b.get("/login/code")).text()
        assert 'autocomplete="one-time-code"' in form
        r = await e.post("/login/code", c=b, code="123456")
        assert r.status == 401 and "not right" in await r.text() and not await e.logged_in(b)
        r = await e.post("/login/code", c=b, code=used)    # the code from setup, seen over a shoulder: used up
        assert r.status == 401
        e.clock.t += 30
        r = await e.post("/login/code", c=b, code=app_code(e, secret))
        assert r.status == 303 and r.headers["Location"] == "/account" and await e.logged_in(b)
        assert e.cookie(b, "openride_step2") is None
        assert "Logged in (password + code)" in await (await b.get("/account/security")).text()
    run(test, tmp_path)


def test_the_second_step_cannot_be_skipped(tmp_path):
    async def test(e):
        await e.register()
        await e.login()
        secret, codes = await turn_on_two_step(e)
        await e.post("/logout", form_at="/account")
        b = await e.browser()
        assert (await b.get("/login/code", allow_redirects=False)).headers["Location"] == "/login"     # no password yet
        r = await b.post("/login/code", data={"csrf": await e.csrf("/login", b), "code": app_code(e, secret)}, allow_redirects=False)
        assert r.headers["Location"] == "/login" and not await e.logged_in(b)

        await e.login(c=b)                                 # the password alone opens nothing
        for url in ("/account", "/account/security", "/account/password"):
            assert (await b.get(url, allow_redirects=False)).headers["Location"] == "/login"
        e.clock.t += 301                                   # and the second step has to come within five minutes
        r = await e.post("/login/code", c=b, form_at="/login", code=app_code(e, secret))
        assert r.headers["Location"] == "/login" and not await e.logged_in(b)

        # resetting the password by email is not a way round it either
        await e.post("/forgot", email="rider@example.com", c=b)
        link = e.reset_link()
        fields = dict(re.findall(r'name="(csrf|token)" value="([^"]+)"', await (await b.get(link)).text()))
        assert (await b.post("/reset", data={**fields, "password": NEW, "password2": NEW})).status == 200
        assert not await e.logged_in(b) and e.user()["totp_enabled_at"]
        r = await e.login(password=NEW, c=b)
        assert r.headers["Location"] == "/login/code" and not await e.logged_in(b)
        e.clock.t += 30
        assert (await e.post("/login/code", c=b, code=app_code(e, secret))).headers["Location"] == "/account"
    run(test, tmp_path)


def test_recovery_codes_work_once(tmp_path):
    async def test(e):
        await e.register()
        await e.login()
        secret, codes = await turn_on_two_step(e)
        e.outbox.sent.clear()
        b = await e.browser()
        await e.login(c=b)
        r = await e.post("/login/code", c=b, code=codes[3].upper().replace("-", " "))      # however it is typed
        assert r.headers["Location"] == "/account" and await e.logged_in(b)
        note = next(m for m in e.outbox.sent if "recovery code" in m["subject"])
        assert "9 left" in note["text"] and codes[3] not in note["text"]
        assert "Recovery codes left: <b>9</b>" in await (await b.get("/account/security")).text()

        c = await e.browser()
        await e.login(c=c)
        assert (await e.post("/login/code", c=c, code=codes[3])).status == 401             # spent
        assert (await e.post("/login/code", c=c, code="aaaa-bbbb-cccc")).status == 401
        assert (await e.post("/login/code", c=c, code=codes[4])).headers["Location"] == "/account"

        # a new set, which takes a code from the app, replaces the old one
        r = await e.post("/account/2fa/codes", form_at="/account/security", code="000000")
        assert r.status == 400
        r = await e.post("/account/2fa/codes", form_at="/account/security", code=app_code(e, secret))
        fresh = re.search(r'<pre class="codes">([^<]+)</pre>', await r.text()).group(1).split()
        assert len(fresh) == 10 and not set(fresh) & set(codes) and e.acc.store.recovery_codes_left(e.user()["id"]) == 10
        d = await e.browser()
        await e.login(c=d)
        assert (await e.post("/login/code", c=d, code=codes[5])).status == 401
        assert (await e.post("/login/code", c=d, code=fresh[0])).headers["Location"] == "/account"
    run(test, tmp_path)


def test_guessing_login_codes_is_slowed_down(tmp_path):
    async def test(e):
        await e.register()
        await e.login()
        secret, codes = await turn_on_two_step(e)
        b = await e.browser()
        await e.login(c=b)
        statuses = [(await e.post("/login/code", c=b, code=f"{i:06d}")).status for i in range(6)]
        assert statuses == [401] * 5 + [429]
        r = await e.post("/login/code", c=b, code=app_code(e, secret))
        assert r.status == 429 and not await e.logged_in(b)                # even the right code waits
        assert (await e.post("/login/code", c=b, code=codes[0])).status == 429
        assert e.acc.store.recovery_codes_left(e.user()["id"]) == 10       # and no recovery code was spent
        e.clock.t += 901
        await e.login(c=b)
        assert (await e.post("/login/code", c=b, code=app_code(e, secret))).headers["Location"] == "/account"
        assert "Wrong login code" in await (await b.get("/account/security")).text()
    run(test, tmp_path)


def test_turning_two_step_off_takes_the_password_and_a_code(tmp_path):
    async def test(e):
        await e.register()
        await e.login()
        secret, codes = await turn_on_two_step(e)
        e.outbox.sent.clear()

        async def off(**form):
            return await e.post("/account/2fa/disable", form_at="/account/security", **form)
        for form in ({"current": GOOD}, {"code": app_code(e, secret)}, {"current": "wrong-password-here", "code": app_code(e, secret)},
                     {"current": GOOD, "code": "000000"}, {}):
            r = await off(**form)
            assert r.status == 400 and e.user()["totp_enabled_at"], form
        e.clock.t += 30
        r = await off(current=GOOD, code=app_code(e, secret))
        assert r.status == 303 and r.headers["Location"] == "/account/security?off"
        u = e.user()
        assert u["totp_enabled_at"] is None and u["totp_secret"] is None and e.count("recovery_codes") == 0
        m, = e.outbox.sent
        assert "turned off" in m["subject"]
        assert (await e.login(c=await e.browser())).headers["Location"] == "/account"
        for url in ("/account/2fa/start", "/account/2fa/confirm", "/account/2fa/codes", "/account/2fa/disable"):
            assert (await e.c.post(url, data={"current": GOOD}, allow_redirects=False)).status == 403       # no form token
            anon = await e.browser()
            assert (await anon.post(url, data={}, allow_redirects=False)).headers["Location"] == "/login"
    run(test, tmp_path)


# ============================================ a password that leaks later --
def test_a_password_found_in_a_breach_after_sign_up_must_be_changed(tmp_path):
    async def test(e):
        await e.register()
        assert (await e.login()).headers["Location"] == "/account" and await e.logged_in()
        await e.post("/logout", form_at="/account")
        assert not e.outbox.sent and not e.user()["must_change_password"]

        e.breached = True                                  # the password turns up in someone else's breach
        assert (await e.login()).headers["Location"] == "/account"         # the login itself is not held up
        assert e.user()["must_change_password"] == 1
        m, = e.outbox.sent
        assert m["subject"] == "Change your openride password" and GOOD not in m["text"]
        for url in ("/account", "/account/security"):
            assert (await e.c.get(url, allow_redirects=False)).headers["Location"] == "/account/password"
        r = await e.post("/account/2fa/start", form_at="/account/password", current=GOOD)
        assert r.headers["Location"] == "/account/password" and e.user()["totp_secret"] is None
        assert "appeared in a data breach" in await (await e.c.get("/account/password")).text()
        r = await e.post("/account/password", current=GOOD, password=NEW, password2=NEW)
        assert r.status == 400 and "data breach" in await r.text()         # and the new one is checked too

        e.breached = False
        r = await e.post("/account/password", current=GOOD, password=NEW, password2=NEW)
        assert r.headers["Location"] == "/account?changed" and not e.user()["must_change_password"]
        assert (await e.c.get("/account")).status == 200
        log = await (await e.c.get("/account/security")).text()
        assert "Password found in a data breach" in log and "Password changed" in log
    run(test, tmp_path)


def test_a_breached_password_is_reported_once_and_logging_out_still_works(tmp_path):
    async def test(e):
        await e.register()
        e.breached = True
        await e.login()
        await e.login(c=await e.browser())
        assert [m["subject"] for m in e.outbox.sent].count("Change your openride password") == 1
        r = await e.post("/logout", form_at="/account/password")
        assert r.headers["Location"] == "/login" and not await e.logged_in()
        e.breached = False                                 # a reset by email clears it as well
        await e.post("/forgot", email="rider@example.com")
        fields = dict(re.findall(r'name="(csrf|token)" value="([^"]+)"', await (await e.c.get(e.reset_link())).text()))
        await e.c.post("/reset", data={**fields, "password": NEW, "password2": NEW})
        assert not e.user()["must_change_password"]
    run(test, tmp_path)


# ============================================= security log and devices --
def test_security_log_devices_and_new_login_notice(tmp_path):
    async def test(e):
        await e.register()
        await e.login(password="not-the-right-password")
        await e.login()
        assert not e.outbox.sent                           # the account's first browser is not news
        page = await (await e.c.get("/account/security")).text()
        for line in ("Account created", "Email address confirmed", "Wrong password", "Logged in (password)", "(this device)"):
            assert line in page
        assert page.index("Logged in (password)") < page.index("Wrong password") < page.index("Account created")       # newest first

        phone = await e.browser()
        phone.session.headers["User-Agent"] = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) Safari/604.1"
        e.clock.t += 3600
        await e.login(c=phone)
        m, = e.outbox.sent
        assert m["subject"] == "New login to your openride account" and "Safari on iPhone" in m["text"] and "/account/security" in m["text"]
        e.outbox.sent.clear()
        await e.post("/logout", c=phone, form_at="/account")
        await e.login(c=phone)
        assert not e.outbox.sent                           # the same browser again: no second notice

        page = await (await e.c.get("/account/security")).text()
        assert page.count("<li><b>") == 2 and "Safari on iPhone" in page and "First login from this browser" in page
        assert page.count("(this device)") == 1 and page.count("Log this device out") == 1
        other = int(re.search(r'name="id" value="(\d+)"', page).group(1))
        r = await e.post("/account/sessions/end", form_at="/account/security", id=str(other))
        assert r.headers["Location"] == "/account/security?ended" and not await e.logged_in(phone) and await e.logged_in()
        assert "A device was logged out" in await (await e.c.get("/account/security")).text()
    run(test, tmp_path)


def test_one_rider_cannot_see_or_end_another_riders_logins(tmp_path):
    async def test(e):
        await e.register()
        await e.register("other@example.com", name="Bo Other")
        await e.login()
        b = await e.browser()
        b.session.headers["User-Agent"] = '<script>alert(1)</script> Firefox/130.0'
        await e.login("other@example.com", c=b)
        mine = e.acc.store.sessions(e.user()["id"])[0]["id"]
        for bad in (str(mine), "0", "-1", "abc", "", "9" * 30):
            r = await e.post("/account/sessions/end", c=b, form_at="/account/security", id=bad)
            assert r.headers["Location"] == "/account/security"
        assert await e.logged_in() and e.sessions() == 2
        theirs = await (await b.get("/account/security")).text()
        assert "rider@example.com" not in theirs and "Ada Rider" not in theirs and "<script>alert" not in theirs
        assert "Firefox" in theirs
        assert (await (await e.browser()).get("/account/security", allow_redirects=False)).headers["Location"] == "/login"
    run(test, tmp_path)


def test_the_security_log_is_kept_for_half_a_year(tmp_path):
    s = Store(tmp_path / "x.db", now=(clock := Clock()))
    uid = s.db.execute("INSERT INTO users (email, display_name, password_hash, created_at, email_verified_at, terms_version, "
                       "terms_accepted_at) VALUES ('a@example.com', 'A', 'h', 1, 1, 't', 1)").lastrowid
    s.log_event(uid, "login", "203.0.113.9", "Firefox/130.0", "password")
    clock.t += db.EVENTS_KEEP_S - 10
    s.log_event(uid, "logout")
    s.purge()
    assert [x["kind"] for x in s.events(uid)] == ["logout", "login"]
    clock.t += 20
    s.purge()
    assert [x["kind"] for x in s.events(uid)] == ["logout"]
    assert s.seen_device(uid, "device-a") == (True, True) and s.seen_device(uid, "device-a") == (False, False)
    assert s.seen_device(uid, "device-b") == (True, False)
    s.db.execute("DELETE FROM users")                      # deleting an account takes its log and devices with it
    assert s.db.execute("SELECT (SELECT COUNT(*) FROM events) + (SELECT COUNT(*) FROM devices)").fetchone()[0] == 0


def test_browser_names_are_readable():
    from openride.accounts.pages import browser
    assert browser("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36") == "Chrome on macOS"
    assert browser("Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0 Safari/537.36 Edg/131.0") == "Edge on Windows"
    assert browser("Mozilla/5.0 (X11; Linux x86_64; rv:130.0) Gecko/20100101 Firefox/130.0") == "Firefox on Linux"
    assert browser("Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/605.1.15 Version/18.0 Safari/605.1.15") == "Safari on macOS"
    assert browser("") == "Unknown browser" and browser("curl/8.7.1") == "curl"


# ====================================== signing in with Google or Microsoft --
GOOGLE = dict(google_client_id="google-app-id", google_client_secret="google-app-secret")
BOTH = dict(GOOGLE, microsoft_client_id="ms-app-id", microsoft_client_secret="ms-app-secret")
MS_ISSUER = "https://login.microsoftonline.com/9188040d-6c67-4c5b-b112-36a304b66dad/v2.0"


@pytest.fixture(autouse=True)
def offline_signatures(monkeypatch, signing_key, provider_keys):
    monkeypatch.setattr(sys.modules[__name__], "_signer", signing_key, raising=False)


def id_token(**claims):
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding

    def part(d):
        return base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()
    data = f'{part({"alg": "RS256", "kid": "test"})}.{part(claims)}'
    signature = _signer.sign(data.encode(), padding.PKCS1v15(), hashes.SHA256())
    return data + "." + base64.urlsafe_b64encode(signature).rstrip(b"=").decode()


def test_id_tokens_are_only_believed_for_this_request(provider_keys):
    g = providers.google("google-app-id", "s3cret-value")
    now = 1_800_000_000
    good = dict(iss="https://accounts.google.com", aud="google-app-id", exp=now + 600, nonce="n-1", sub="g-123",
                email="Rider@Example.com", email_verified=True, name="Ada Rider")
    token = id_token(**good)
    with pytest.raises(providers.ProviderError):
        g.identity(token, "n-1", now, [])
    header, payload, signature = token.split(".")
    changed = id_token(**{**good, "sub": "other"}).split(".")[1]
    with pytest.raises(providers.ProviderError):
        g.identity(f"{header}.{changed}.{signature}", "n-1", now, provider_keys)
    who = g.identity(id_token(**good), "n-1", now, provider_keys)
    assert (who.subject, who.email, who.name, who.email_verified) == ("g-123", "Rider@Example.com", "Ada Rider", True)
    assert g.identity(id_token(**{**good, "aud": ["google-app-id", "x"], "azp": "google-app-id"}), "n-1", now, provider_keys).subject == "g-123"
    for change, why in (({"iss": "https://evil.example"}, "did not come from"), ({"aud": "another-app"}, "another application"),
                        ({"aud": ["google-app-id", "x"]}, "another application"), ({"exp": now - 120}, "expired"),
                        ({"exp": "soon"}, "expired"), ({"nonce": "n-2"}, "does not belong"), ({"nonce": None}, "does not belong"),
                        ({"sub": ""}, "who you are"), ({"sub": 5}, "who you are"), ({"email": None}, "email address"),
                        ({"email_verified": False}, "not confirmed"), ({"email_verified": "true"}, "not confirmed")):
        with pytest.raises(providers.ProviderError, match=why):
            g.identity(id_token(**{**good, **change}), "n-1", now, provider_keys)
    with pytest.raises(providers.ProviderError):
        g.identity(id_token(**good), "", now, provider_keys)              # no nonce remembered: nothing can match it
    for junk in ("", "abc", "a.b.c", "a.%s.c" % base64.urlsafe_b64encode(b"[1]").decode()):
        with pytest.raises(providers.ProviderError, match="could not be read"):
            g.identity(junk, "n-1", now, provider_keys)

    m = providers.microsoft("ms-app-id", "s")
    who = m.identity(id_token(**{**good, "iss": MS_ISSUER, "aud": "ms-app-id", "email_verified": True}), "n-1", now, provider_keys)
    assert who.email_verified is False                     # Microsoft's word about an address is never taken
    with pytest.raises(providers.ProviderError):           # a work or school tenant is not the consumer service
        m.identity(id_token(**{**good, "iss": "https://login.microsoftonline.com/some-company-tenant/v2.0", "aud": "ms-app-id"}), "n-1", now, provider_keys)

    verifier, challenge = providers.pkce()
    assert challenge == base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    q = parse_qs(urlsplit(g.authorize("https://a.example/cb", "st", "no", challenge)).query)
    assert q["code_challenge_method"] == ["S256"] and q["response_type"] == ["code"] and "openid" in q["scope"][0]
    assert q["client_id"] == ["google-app-id"] and "s3cret-value" not in g.authorize("https://a.example/cb", "st", "no", challenge)
    assert "s3cret-value" not in repr(g)
    assert list(providers.configured("id", "", "ms", "secret")) == ["microsoft"]            # half set up counts as not set up
    assert providers.configured() == {}


async def provider_sign_in(e, c, key="google", **claims):
    """Go to the provider and come back, as a browser would. Returns the response to the way back."""
    p = e.acc.providers[key]
    r = await c.get(f"/login/{key}", allow_redirects=False)
    return await come_back(e, c, key, r.headers["Location"], **claims)


async def come_back(e, c, key, provider_url, code="one-time-code", state=None, **claims):
    p = e.acc.providers[key]
    q = {k: v[0] for k, v in parse_qs(urlsplit(provider_url).query).items()}
    assert provider_url.startswith(p.authorize_url) and q["redirect_uri"] == f"http://127.0.0.1:8767/login/{key}/callback"
    seen = {}

    async def tokens(code, verifier, redirect_uri):        # stands in for the provider's token endpoint
        seen.update(code=code, redirect_uri=redirect_uri)
        assert base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode() == q["code_challenge"]
        base = dict(iss=p.issuers[0], aud=p.client_id, exp=e.clock.t + 600, nonce=q["nonce"], email_verified=True)
        return {"id_token": id_token(**{**base, **claims})}
    p._fetch_tokens = tokens
    r = await c.get(f"/login/{key}/callback", params={"code": code, "state": state or q["state"]}, allow_redirects=False)
    await e.acc.idle()
    e.last_exchange = seen
    return r


def test_sign_in_buttons_appear_only_when_set_up(tmp_path):
    async def plain(e):
        for url in ("/login", "/signup"):
            assert "with Google" not in await (await e.c.get(url)).text()
        assert (await e.c.get("/login/google")).status == 404 and (await e.c.get("/login/google/callback")).status == 404

    async def google_only(e):
        login, signup = await (await e.c.get("/login")).text(), await (await e.c.get("/signup")).text()
        assert 'href="/login/google">Log in with Google' in login and 'href="/login/google">Sign up with Google' in signup
        assert "Microsoft" not in login and "agree to the" in login
        assert (await e.c.get("/login/microsoft")).status == 404 and (await e.c.get("/login/nothing")).status == 404
        r = await e.c.get("/login/google", allow_redirects=False)
        cookie = next(v for v in r.headers.getall("Set-Cookie") if v.startswith("openride_signin="))
        assert r.status == 303 and "HttpOnly" in cookie and "SameSite=Lax" in cookie and "google-app-secret" not in r.headers["Location"]
    run(plain, tmp_path / "a")
    run(google_only, tmp_path / "b", **GOOGLE)


def test_sign_up_and_log_in_with_google(tmp_path):
    async def test(e):
        r = await provider_sign_in(e, e.c, sub="g-ada", email="Ada.Rider@Gmail.com", name="Ada Rider")
        assert r.status == 303 and r.headers["Location"] == "/account" and await e.logged_in()
        assert e.last_exchange == {"code": "one-time-code", "redirect_uri": "http://127.0.0.1:8767/login/google/callback"}
        u = e.user("ada.rider@gmail.com")
        assert u["display_name"] == "Ada Rider" and u["email_verified_at"] and u["password_hash"] == "" and u["terms_version"]
        assert not e.outbox.sent and e.cookie(e.c, "openride_signin") is None
        page = await (await e.c.get("/account/security")).text()
        assert "Logged in (google)" in page and "Account created (Google)" in page and "Google: connected (ada.rider@gmail.com)" in page
        assert "You have no password" in await (await e.c.get("/account/password")).text()

        b = await e.browser()                              # next time, anywhere: the same account, by Google's id for her
        r = await provider_sign_in(e, b, sub="g-ada", email="new.address@gmail.com", name="Ada R.")
        assert r.headers["Location"] == "/account" and e.count() == 1 and e.count("identities") == 1
        assert "ada.rider@gmail.com" in await (await b.get("/account")).text()
        assert (await e.login("ada.rider@gmail.com", GOOD, c=await e.browser())).status == 401      # no password to guess

        # a password can be added through the reset link, and then both ways work
        await e.post("/forgot", email="ada.rider@gmail.com", c=b)
        fields = dict(re.findall(r'name="(csrf|token)" value="([^"]+)"', await (await b.get(e.reset_link())).text()))
        assert (await b.post("/reset", data={**fields, "password": GOOD, "password2": GOOD})).status == 200
        assert (await e.login("ada.rider@gmail.com", GOOD, c=await e.browser())).headers["Location"] == "/account"
        assert (await provider_sign_in(e, await e.browser(), sub="g-ada", email="ada.rider@gmail.com")).headers["Location"] == "/account"
    run(test, tmp_path, **GOOGLE)


def test_a_provider_is_never_attached_by_matching_addresses(tmp_path):
    async def test(e):
        await e.register()                                 # Ada's account, with a password
        b = await e.browser()                              # someone arrives from Google with her address
        r = await provider_sign_in(e, b, sub="g-someone", email="rider@example.com", name="Someone")
        html = await r.text()
        assert r.status == 409 and "already exists" in html and "connect Google from your security page" in html
        assert not await e.logged_in(b) and e.count("identities") == 0 and e.count() == 1
        assert e.acc.hasher.verify(e.user()["password_hash"], GOOD)

        # from Microsoft, whose word about an address isn't taken, not even that much is said
        r = await provider_sign_in(e, b, "microsoft", sub="ms-someone", email="rider@example.com", name="Someone")
        assert r.headers["Location"] == "/signup/sent" and not await e.logged_in(b) and e.count("identities") == 0
        m, = e.outbox.sent
        assert m["to"] == "rider@example.com" and "already" in m["subject"]
    run(test, tmp_path, **BOTH)


def test_connect_and_disconnect_a_provider_from_the_account(tmp_path):
    async def test(e):
        await e.register()
        await e.login()
        r = await e.post("/account/connect/google", form_at="/account/security", current="not-the-right-password")
        assert r.status == 400 and "not your password" in await r.text()
        assert (await e.c.post("/account/connect/google", data={"current": GOOD})).status == 403        # no other site can start it
        r = await e.post("/account/connect/google", form_at="/account/security", current=GOOD)
        url = re.search(r'<a class="provider" href="([^"]+)">Continue to Google', await r.text()).group(1).replace("&amp;", "&")
        r = await come_back(e, e.c, "google", url, sub="g-ada", email="ada@gmail.com")
        assert r.headers["Location"] == "/account/security?connected"
        m, = e.outbox.sent
        assert m["subject"] == "Google was connected to your openride account"
        assert "Google: connected (ada@gmail.com)" in await (await e.c.get("/account/security")).text()

        b = await e.browser()                              # now Google logs her in to that account
        assert (await provider_sign_in(e, b, sub="g-ada", email="ada@gmail.com")).headers["Location"] == "/account"
        assert "rider@example.com" in await (await b.get("/account")).text() and e.count() == 1

        await e.register("other@example.com", name="Bo Other")       # the same Google account can't be on two riders
        c = await e.browser()
        await e.login("other@example.com", c=c)
        r = await e.post("/account/connect/google", c=c, form_at="/account/security", current=GOOD)
        url = re.search(r'href="(https://accounts[^"]+)"', await r.text()).group(1).replace("&amp;", "&")
        r = await come_back(e, c, "google", url, sub="g-ada", email="ada@gmail.com")
        assert r.status == 400 and "already connected" in await r.text() and e.count("identities") == 1

        e.outbox.sent.clear()
        r = await e.post("/account/disconnect/google", form_at="/account/security", current="wrong-password-here")
        assert r.status == 400 and e.count("identities") == 1
        r = await e.post("/account/disconnect/google", form_at="/account/security", current=GOOD)
        assert r.headers["Location"] == "/account/security?disconnected" and e.count("identities") == 0
        assert e.outbox.sent[0]["subject"] == "Google was disconnected from your openride account"
        r = await provider_sign_in(e, await e.browser(), sub="g-ada", email="ada@gmail.com")
        assert r.headers["Location"] == "/account" and e.user("ada@gmail.com")       # no longer Ada's: a new, separate account
        assert e.user("ada@gmail.com")["id"] != e.user()["id"]
    run(test, tmp_path, **GOOGLE)


def test_the_only_way_in_cannot_be_disconnected(tmp_path):
    async def test(e):
        await provider_sign_in(e, e.c, sub="g-ada", email="ada@gmail.com", name="Ada")
        r = await e.post("/account/disconnect/google", form_at="/account/security")
        assert r.status == 400 and "only way you log in" in await r.text() and e.count("identities") == 1
    run(test, tmp_path, **GOOGLE)


def test_a_connection_started_by_one_rider_cannot_be_finished_by_another(tmp_path):
    async def test(e):
        await e.register()
        await e.register("other@example.com", name="Bo Other")
        await e.login()
        r = await e.post("/account/connect/google", form_at="/account/security", current=GOOD)
        url = re.search(r'href="(https://accounts[^"]+)"', await r.text()).group(1).replace("&amp;", "&")
        state = parse_qs(urlsplit(url).query)["state"][0]
        b = await e.browser()                              # another rider's browser, handed the link
        await e.login("other@example.com", c=b)
        r = await come_back(e, b, "google", url, sub="g-x", email="x@gmail.com")
        assert r.status == 400 and e.count("identities") == 0                # it never started in that browser
        b.session.cookie_jar.update_cookies({"openride_signin": state}, b.make_url("/"))
        r = await come_back(e, b, "google", url, sub="g-x", email="x@gmail.com")
        assert r.status == 400 and e.count("identities") == 0                # and a trip is good for one try
    run(test, tmp_path, **GOOGLE)


def test_microsoft_accounts_confirm_their_address_by_email(tmp_path):
    async def test(e):
        r = await provider_sign_in(e, e.c, "microsoft", sub="ms-bo", email="bo@outlook.com", name="Bo Rider")
        assert r.headers["Location"] == "/signup/sent" and not await e.logged_in()
        u = e.user("bo@outlook.com")
        assert u["email_verified_at"] is None and u["password_hash"] == "" and len(e.outbox.sent) == 1
        r = await provider_sign_in(e, e.c, "microsoft", sub="ms-bo", email="bo@outlook.com")     # impatient: a fresh link, still no login
        assert r.headers["Location"] == "/signup/sent" and not await e.logged_in() and len(e.outbox.sent) == 2
        assert (await e.c.get(e.link(0))).status == 400 and (await e.confirm(e.link())).status == 200
        r = await provider_sign_in(e, e.c, "microsoft", sub="ms-bo", email="bo@outlook.com")
        assert r.headers["Location"] == "/account" and await e.logged_in() and e.count() == 1
    run(test, tmp_path, **BOTH)


def test_claiming_someone_elses_address_through_a_provider_gains_nothing(tmp_path):
    async def test(e):
        mallory = await e.browser()                        # Mallory's Microsoft account says it is Ada's address
        await provider_sign_in(e, mallory, "microsoft", sub="ms-mallory", email="rider@example.com", name="Mallory")
        assert e.count("identities") == 1 and e.user()["email_verified_at"] is None
        await e.sign_up()                                  # Ada signs up herself: hers replaces it
        assert e.count("identities") == 0 and e.user()["display_name"] == "Ada Rider"
        assert (await e.confirm(e.link())).status == 200
        e.outbox.sent.clear()
        r = await provider_sign_in(e, mallory, "microsoft", sub="ms-mallory", email="rider@example.com", name="Mallory")
        assert r.headers["Location"] == "/signup/sent" and not await e.logged_in(mallory) and e.count("identities") == 0
        assert e.acc.hasher.verify(e.user()["password_hash"], GOOD)

        # and the other way round: an unconfirmed password sign-up doesn't block the address's real owner
        await e.sign_up("victim@gmail.com", password="mallorys-own-password", name="Mallory")
        r = await provider_sign_in(e, e.c, sub="g-victim", email="victim@gmail.com", name="Vic Tim")
        u = e.user("victim@gmail.com")
        assert r.headers["Location"] == "/account" and u["display_name"] == "Vic Tim" and u["password_hash"] == ""
        assert (await e.login("victim@gmail.com", "mallorys-own-password", c=await e.browser())).status == 401
    run(test, tmp_path, **BOTH)


def test_the_way_back_from_a_provider_is_checked(tmp_path):
    async def test(e):
        async def start(c, key="google"):
            return (await c.get(f"/login/{key}", allow_redirects=False)).headers["Location"]

        url = await start(e.c)
        state = parse_qs(urlsplit(url).query)["state"][0]
        stranger = await e.browser()                       # the address pasted into another browser
        assert (await come_back(e, stranger, "google", url, sub="g-1", email="a@gmail.com")).status == 400
        assert (await come_back(e, e.c, "google", url, state="x" * 43, sub="g-1", email="a@gmail.com")).status == 400
        assert (await e.c.get("/login/google/callback", params={"code": "c"})).status == 400
        assert (await come_back(e, e.c, "google", url, sub="g-1", email="a@gmail.com")).status == 400     # a failed try ends the trip

        url = await start(e.c)                             # said no at Google's consent screen
        state = parse_qs(urlsplit(url).query)["state"][0]
        r = await e.c.get("/login/google/callback", params={"error": "access_denied", "state": state})
        assert r.status == 400 and "did not complete" in await r.text()

        url = await start(e.c)                             # a Google trip finished at Microsoft's door
        state = parse_qs(urlsplit(url).query)["state"][0]
        assert (await e.c.get("/login/microsoft/callback", params={"code": "c", "state": state})).status == 400

        url = await start(e.c)                             # too slow
        e.clock.t += db.OAUTH_TTL_S + 1
        assert (await come_back(e, e.c, "google", url, sub="g-1", email="a@gmail.com")).status == 400

        for claims, says in ((dict(sub="g-1", email="a@gmail.com", email_verified=False), "not confirmed"),
                             (dict(sub="g-1", email="a@gmail.com", aud="another-app"), "another application"),
                             (dict(sub="g-1", email="a@gmail.com", nonce="replayed"), "does not belong"),
                             (dict(sub="g-1", email="not an address"), "usable email")):
            r = await come_back(e, e.c, "google", await start(e.c), **claims)
            assert r.status == 400 and says in await r.text(), claims

        url = await start(e.c)                             # Google is down
        state = parse_qs(urlsplit(url).query)["state"][0]

        async def down(code, verifier, redirect_uri):
            raise providers.ProviderError("Google could not be reached")
        e.acc.providers["google"]._fetch_tokens = down
        r = await e.c.get("/login/google/callback", params={"code": "c", "state": state})
        assert r.status == 400 and "could not be reached" in await r.text()
        assert e.count() == 0 and e.count("identities") == 0
        e.clock.t += db.OAUTH_TTL_S + 1                    # abandoned trips are forgotten
        e.acc.store.purge()
        assert e.count("oauth_states") == 0
    run(test, tmp_path, **BOTH)


def test_two_step_login_applies_to_provider_sign_in_too(tmp_path):
    async def test(e):
        await provider_sign_in(e, e.c, sub="g-ada", email="ada@gmail.com", name="Ada")
        await confirm_with_provider(e, e.c, sub="g-ada", email="ada@gmail.com")     # no password: a fresh sign-in instead
        secret, codes = await turn_on_two_step(e, password=None)
        b = await e.browser()
        r = await provider_sign_in(e, b, sub="g-ada", email="ada@gmail.com")
        assert r.headers["Location"] == "/login/code" and not await e.logged_in(b)
        assert (await e.post("/login/code", c=b, code=app_code(e, secret))).headers["Location"] == "/account"
        assert "Logged in (google + code)" in await (await b.get("/account/security")).text()
    run(test, tmp_path, **GOOGLE)


def test_provider_settings_come_from_the_environment_and_stay_out_of_logs():
    cfg = Config.from_env({"OPENRIDE_GOOGLE_CLIENT_ID": " id ", "OPENRIDE_GOOGLE_CLIENT_SECRET": "g-secret-value",
                           "OPENRIDE_MICROSOFT_CLIENT_ID": "ms", "OPENRIDE_MICROSOFT_CLIENT_SECRET": "ms-secret-value"})
    assert cfg.google_client_id == "id" and "g-secret-value" not in repr(cfg) and "ms-secret-value" not in repr(cfg)


def test_older_accounts_keep_working_after_the_security_upgrade(tmp_path):
    """A database from before two-step login: its riders, sessions and passwords carry over."""
    path = tmp_path / "v3.db"
    raw = sqlite3.connect(path)
    for n in range(3):
        raw.executescript(db.MIGRATIONS[n])
    hashed = passwords.Hasher(**FAST).hash(GOOD)
    raw.execute("INSERT INTO users (email, display_name, password_hash, created_at, email_verified_at, terms_version, "
                "terms_accepted_at) VALUES ('rider@example.com', 'Ada Rider', ?, 5, 6, 't', 5)", (hashed,))
    raw.execute("INSERT INTO sessions (user_id, token_hash, created_at, last_seen_at, expires_at) VALUES (1, ?, ?, ?, ?)",
                (hashlib.sha256(b"old-session-token-0123456789").hexdigest(), 1_800_000_000, 1_800_000_000, 1_900_000_000))
    raw.execute("PRAGMA user_version = 3")
    raw.commit()
    raw.close()

    env = Env(tmp_path)
    env.cfg.db_path = str(path)

    async def test():
        async with env as e:
            assert e.acc.store.version() == len(db.MIGRATIONS)
            u = e.user()
            assert u["totp_enabled_at"] is None and u["must_change_password"] == 0
            r = await e.c.get("/account/security", headers={"Cookie": "openride_session=old-session-token-0123456789"})
            assert r.status == 200 and "(this device)" in await r.text()
            assert (await e.login()).headers["Location"] == "/account"
    asyncio.run(test())


# ================================================= review fixes (PR #7) --
async def confirm_with_provider(e, c, key="google", auth_time=None, **claims):
    """Prove it is still the owner of an account with no password: sign in again at its provider."""
    r = await e.post(f"/account/confirm/{key}", c=c, form_at="/account/security")
    assert r.status == 200, r.status
    url = re.search(r'<a class="provider" href="([^"]+)">Continue to', await r.text()).group(1).replace("&amp;", "&")
    q = parse_qs(urlsplit(url).query)
    assert q["prompt"] == ["login"] and q["max_age"] == ["0"]          # the provider is asked for a fresh sign-in
    return await come_back(e, c, key, url, auth_time=e.clock.t if auth_time is None else auth_time, **claims)


def test_a_burst_of_wrong_passwords_is_held_to_the_limit(tmp_path):
    async def test(e):
        await e.register()
        checked = []
        verify = e.acc.hasher.verify

        def counting(stored, password):
            checked.append(password)
            return verify(stored, password)
        e.acc.hasher.verify = counting

        csrf = await e.csrf("/login")                      # 30 guesses sent at once, from one browser
        rs = await asyncio.gather(*[e.c.post("/login", data={"csrf": csrf, "email": "rider@example.com",
                                                               "password": f"wrong-password-{i:03d}-xx"}, allow_redirects=False)
                                    for i in range(30)])
        statuses = [r.status for r in rs]
        assert statuses.count(401) <= 5 and statuses.count(401) + statuses.count(429) == 30, statuses
        assert len(checked) <= 5                           # the rest were never even tried
        assert (await e.login()).status == 429             # and the account is now waiting, as after 5 in a row

        # the same with the password asked again inside the account
        e.clock.t += 901
        assert (await e.login()).headers["Location"] == "/account"
        checked.clear()
        csrf = await e.csrf("/account/security")
        rs = await asyncio.gather(*[e.c.post("/account/2fa/start", data={"csrf": csrf, "current": f"wrong-password-{i:03d}-xx"},
                                             allow_redirects=False) for i in range(30)])
        texts = [await r.text() for r in rs]
        assert sum("not your password" in t for t in texts) <= 5 and len(checked) <= 5
        assert sum("Too many attempts" in t for t in texts) >= 25 and e.user()["totp_secret"] is None
        rs = await asyncio.gather(*[e.c.post("/account/password", data={"csrf": csrf, "current": f"wrong-password-{i:03d}-xx",
                                                                        "password": NEW, "password2": NEW}, allow_redirects=False)
                                    for i in range(10)])
        assert {r.status for r in rs} == {429} and len(checked) <= 5
    run(test, tmp_path)


def test_a_burst_of_wrong_login_codes_is_held_to_the_limit(tmp_path):
    async def test(e):
        await e.register()
        await e.login()
        secret, codes = await turn_on_two_step(e)
        good = {totp.code_at(secret, int(e.clock.t // 30) + d) for d in (-1, 0, 1)}
        wrong = [f"{i:06d}" for i in range(100) if f"{i:06d}" not in good][:30]

        b = await e.browser()
        await e.login(c=b)
        csrf = await e.csrf("/login/code", b)
        rs = await asyncio.gather(*[b.post("/login/code", data={"csrf": csrf, "code": c}, allow_redirects=False) for c in wrong])
        statuses = [r.status for r in rs]
        assert statuses.count(401) <= 5 and statuses.count(401) + statuses.count(429) == 30, statuses
        assert (await e.post("/login/code", c=b, code=app_code(e, secret))).status == 429 and not await e.logged_in(b)

        e.clock.t += 901                                   # and for new recovery codes, from inside the account
        csrf = await e.csrf("/account/security")
        rs = await asyncio.gather(*[e.c.post("/account/2fa/codes", data={"csrf": csrf, "code": c}, allow_redirects=False)
                                    for c in wrong])
        statuses = [r.status for r in rs]
        assert statuses.count(400) <= 5 and statuses.count(400) + statuses.count(429) == 30, statuses
        assert e.acc.store.recovery_codes_left(e.user()["id"]) == 10
    run(test, tmp_path)


def test_a_right_password_takes_back_its_count(tmp_path):
    async def test(e):
        await e.register()
        for _ in range(30):                                # many good logins from one address are not failures
            assert (await e.login(c=await e.browser())).headers["Location"] == "/account"
        assert e.acc.store.attempts("login-ip:127.0.0.1", 900) == 0
        assert e.acc.store.attempts("login:127.0.0.1:rider@example.com", 900) == 0
    run(test, tmp_path)


def test_an_account_without_a_password_needs_a_fresh_provider_sign_in(tmp_path):
    async def test(e):
        await provider_sign_in(e, e.c, sub="g-ada", email="ada@gmail.com", name="Ada")
        page = await (await e.c.get("/account/security")).text()
        assert 'action="/account/confirm/google"' in page and 'action="/account/confirm/microsoft"' not in page

        # a logged-in browser alone changes nothing
        r = await e.post("/account/2fa/start", form_at="/account/security")
        assert r.status == 400 and "confirm it is you" in await r.text() and e.user("ada@gmail.com")["totp_secret"] is None
        r = await e.post("/account/connect/microsoft", form_at="/account/security")
        assert r.status == 400 and "Continue to" not in await r.text() and e.count("oauth_states") == 0

        # what doesn't count as proof
        assert (await e.post("/account/confirm/microsoft", form_at="/account/security")).status == 400      # not connected
        for claims, says in ((dict(auth_time=e.clock.t - 3600), "fresh sign-in"),                         # remembered from earlier
                             (dict(auth_time=e.clock.t + 3600), "fresh sign-in"),
                             (dict(sub="g-mallory"), "not the Google account")):                            # someone else's Google
            r = await confirm_with_provider(e, e.c, **{"sub": "g-ada", "email": "ada@gmail.com", **claims})
            assert r.status == 400 and says in await r.text(), claims
        r = await confirm_with_provider(e, e.c, sub="g-ada", email="ada@gmail.com", auth_time=False)
        assert r.status == 400                                                                              # no auth_time at all
        assert (await e.post("/account/2fa/start", form_at="/account/security")).status == 400

        # a fresh sign-in is good for one change, from this login, for five minutes
        r = await confirm_with_provider(e, e.c, sub="g-ada", email="ada@gmail.com")
        assert r.headers["Location"] == "/account/security?confirmed"
        other = await e.browser()
        await provider_sign_in(e, other, sub="g-ada", email="ada@gmail.com")
        assert (await e.post("/account/2fa/start", c=other, form_at="/account/security")).status == 400      # another login
        e.clock.t += 301
        assert (await e.post("/account/2fa/start", form_at="/account/security")).status == 400              # too late

        await confirm_with_provider(e, e.c, sub="g-ada", email="ada@gmail.com")
        r = await e.post("/account/connect/microsoft", form_at="/account/security")
        url = re.search(r'<a class="provider" href="([^"]+)">Continue to Microsoft', await r.text()).group(1).replace("&amp;", "&")
        assert (await come_back(e, e.c, "microsoft", url, sub="ms-ada", email="ada@outlook.com")).headers["Location"] \
            == "/account/security?connected"
        assert (await e.post("/account/2fa/start", form_at="/account/security")).status == 400              # used up

        r = await e.post("/account/disconnect/google", form_at="/account/security")
        assert r.status == 400 and e.count("identities") == 2
        await confirm_with_provider(e, e.c, "microsoft", sub="ms-ada", email="ada@outlook.com")
        r = await e.post("/account/disconnect/google", form_at="/account/security")
        assert r.headers["Location"] == "/account/security?disconnected" and e.count("identities") == 1
        assert "Confirmed it was you (Microsoft)" in await (await e.c.get("/account/security")).text()

        await confirm_with_provider(e, e.c, "microsoft", sub="ms-ada", email="ada@outlook.com")
        assert (await e.post("/account/2fa/start", form_at="/account/security")).status == 200
    run(test, tmp_path, **BOTH)


def test_form_tokens_that_are_not_ascii_are_refused_not_crashed_on(tmp_path):
    async def test(e):
        await e.csrf()                                     # a real cookie, a token with an accent
        form = {"name": "Ada Rider", "email": "rider@example.com", "password": GOOD, "password2": GOOD, "terms": "yes"}
        assert (await e.c.post("/signup", data={**form, "csrf": "é"})).status == 403
        await e.register()
        await e.login()
        assert (await e.c.post("/account/2fa/start", data={"csrf": "é", "current": GOOD})).status == 403
        assert (await e.c.post("/logout", data={"csrf": "ü" * 64})).status == 403 and await e.logged_in()
        await e.c.get("/login/google", allow_redirects=False)
        r = await e.c.get("/login/google/callback", params={"code": "c", "state": "é" * 30})
        assert r.status == 400
    run(test, tmp_path, **GOOGLE)


def test_a_provider_that_does_not_answer_in_time_is_reported(tmp_path):
    from aiohttp import web as aioweb

    async def slow(request):
        await asyncio.sleep(5)
        return aioweb.json_response({})

    async def go():
        app = aioweb.Application()
        app.router.add_post("/token", slow)
        server = TestServer(app)
        await server.start_server()
        try:
            g = providers.google("id", "secret")
            g.token_url, g.timeout_s = str(server.make_url("/token")), 0.2
            with pytest.raises(providers.ProviderError, match="could not be reached"):
                await g.identify("code", "verifier", "https://a.example/cb", "nonce", 0)
        finally:
            await server.close()
    asyncio.run(go())


def test_a_login_waiting_for_its_code_ends_when_the_password_changes(tmp_path):
    async def test(e):
        await e.register()
        await e.login()
        secret, codes = await turn_on_two_step(e)
        thief = await e.browser()                          # someone with the old password, at the second step
        assert (await e.login(c=thief)).headers["Location"] == "/login/code"
        r = await e.post("/account/password", form_at="/account/password", current=GOOD, password=NEW, password2=NEW)
        assert r.headers["Location"] == "/account?changed"
        assert e.acc.store.db.execute("SELECT COUNT(*) FROM email_tokens WHERE purpose = 'mfa'").fetchone()[0] == 0
        r = await e.post("/login/code", c=thief, form_at="/login", code=codes[0])
        assert r.headers["Location"] == "/login" and not await e.logged_in(thief)

        thief = await e.browser()                          # and the same after a reset by email
        assert (await e.login(password=NEW, c=thief)).headers["Location"] == "/login/code"
        await e.post("/forgot", email="rider@example.com", c=await e.browser())
        b = await e.browser()
        fields = dict(re.findall(r'name="(csrf|token)" value="([^"]+)"', await (await b.get(e.reset_link())).text()))
        assert (await b.post("/reset", data={**fields, "password": GOOD, "password2": GOOD})).status == 200
        r = await e.post("/login/code", c=thief, form_at="/login", code=codes[1])
        assert r.headers["Location"] == "/login" and not await e.logged_in(thief)
        assert e.acc.store.recovery_codes_left(e.user()["id"]) == 10
    run(test, tmp_path)


def test_https_binds_the_form_cookie_to_the_host(tmp_path):
    async def test(e):
        r = await e.c.get("/signup")
        cookie = next(v for v in r.headers.getall("Set-Cookie") if "csrf" in v)
        assert cookie.startswith("__Host-openride_csrf=") and "Secure" in cookie and "Path=/" in cookie and "Domain" not in cookie
        token = re.search(r'name="csrf" value="([^"]+)"', await r.text()).group(1)
        form = {"csrf": token, "name": "Ada", "email": "x", "password": "p", "password2": "p"}
        r = await e.c.post("/signup", data=form, headers={"Cookie": f"openride_csrf={token}"})
        assert r.status == 403                             # the plain name, as a sibling subdomain could set it, is ignored
        r = await e.c.post("/signup", data=form, headers={"Cookie": f"__Host-openride_csrf={token}"})
        assert r.status == 400                             # past the token: only the form itself is wrong
    run(test, tmp_path, base_url="https://accounts.example.org", behind_proxy=True)


def test_confirmation_needs_the_initiating_browser(tmp_path):
    async def test(e):
        await e.sign_up()
        original = e.link()
        owner = e.c
        e.c = await e.browser()
        await e.sign_up(password="another-riders-password")
        replacement = e.link()
        e.c = owner
        assert (await e.confirm(original)).status == 400
        assert (await e.confirm(replacement)).status == 400
        r = await e.post("/verify", form_at="/signup", token=replacement.split("=")[1])
        assert r.status == 400 and not e.user()["email_verified_at"]
        await e.sign_up()
        assert (await e.confirm(e.link())).status == 200
        assert (await e.login(password="another-riders-password")).status == 401
    run(test, tmp_path)


def test_login_throttle_is_local_to_source(tmp_path, monkeypatch):
    async def test(e):
        await e.register()
        for _ in range(5):
            assert (await e.login(password="wrong")).status == 401
        assert (await e.login()).status == 429
        monkeypatch.setattr(e.acc, "_ip", lambda request: "192.0.2.2")
        assert (await e.login()).status == 303
    run(test, tmp_path)


def test_abandoned_setup_requires_a_new_proof(tmp_path):
    async def test(e):
        await e.register()
        await e.login()
        b = await e.browser()
        await e.login(c=b)
        r = await e.post("/account/2fa/start", form_at="/account/security", current=GOOD)
        html = await r.text()
        secret = re.search(r'<code class="key">([A-Z2-7 ]+)</code>', html).group(1).replace(" ", "")
        proof = re.search(r'name="setup" value="([^"]+)"', html).group(1)
        assert secret not in e.user()["totp_secret"]
        for browser, setup, delay in [(e.c, "", 0), (b, proof, 0), (e.c, proof, 301)]:
            e.clock.t += delay
            r = await e.post("/account/2fa/confirm", c=browser, form_at="/account/security",
                             setup=setup, code=app_code(e, secret))
            assert r.status == 303 and secret not in await r.text()
            assert e.user()["totp_enabled_at"] is None
    run(test, tmp_path)


def test_legacy_authenticators_are_encrypted_on_startup(tmp_path):
    cfg = Config(db_path=str(tmp_path / "old.db"))
    store = Store(cfg.db_path)
    store.sign_up("ada@example.com", "Ada", "hash", "t")
    uid = store.user_by_email("ada@example.com")["id"]
    secret = totp.new_secret()
    store.start_totp(uid, secret)
    store.close()
    for _ in range(2):
        acc = Accounts(cfg, hasher=passwords.Hasher(**FAST))
        value = acc.store.user(uid)["totp_secret"]
        assert value.startswith("v1:") and secret not in value
        assert acc.vault.open(uid, value) == secret
        acc.store.close()
    cfg.totp_key = "01" * 32
    with pytest.raises(ConfigError):
        Accounts(cfg)


def test_refused_recipient_is_private(tmp_path, caplog):
    async def test(e):
        def refused(to, subject, text):
            raise mail.smtplib.SMTPRecipientsRefused({to: (550, b"refused")})
        e.acc.mailer.send = refused
        await e.sign_up()
        assert "mail not sent" in caplog.text and "rider@example.com" not in caplog.text
    run(test, tmp_path)


def test_rider_profile_and_account_export(tmp_path):
    async def test(e):
        await e.register()
        await e.login()
        fields = dict(display_name="  Ada   Rider ", age="38", weight_kg="72.5", height_cm="176",
                      ftp_w="290", max_hr="185", country="Australia", region="<script>test</script>",
                      avatar="mountain", units="imperial")
        for key, invalid in (("age", "-1"), ("weight_kg", "nan"), ("height_cm", "999"),
                             ("ftp_w", "0"), ("max_hr", "90.5"), ("display_name", " "),
                             ("country", "a" * 81), ("avatar", "url"), ("units", "bad")):
            r = await e.post("/account/profile", **{**fields, key: invalid})
            assert r.status == 400 and e.user()["age"] is None
        r = await e.post("/account/profile", **fields, email="other@example.com", password_hash="bogus")
        assert r.headers["Location"] == "/account?saved"
        u = e.user()
        assert u["display_name"] == "Ada Rider" and u["age"] == 38 and u["password_hash"] != "bogus"
        page = await (await e.c.get("/account")).text()
        assert "4.00 W/kg" in page and "159.8 lb" in page and "&lt;script&gt;" in page
        html = await (await e.c.get("/account/profile")).text()
        assert 'value="72.5"' in html and "<script>test" not in html
        assert (await e.post("/account/export", current="wrong")).status == 400
        r = await e.post("/account/export", current=GOOD)
        assert "attachment" in r.headers["Content-Disposition"] and r.headers["Cache-Control"] == "no-store"
        data = await r.json()
        assert data["ftp_w"] == 290 and data["weight_kg"] == 72.5 and data["events"]
        raw = await r.text()
        for key in ("password_hash", "totp_secret", "token_hash", "device_hash", e.cookie(e.c)):
            assert key not in raw
        assert (await e.post("/account/profile", display_name="Ada", weight_kg="")).status == 303
        assert e.user()["weight_kg"] is None
    run(test, tmp_path)


def test_account_changes_require_login_and_csrf(tmp_path):
    async def test(e):
        paths = ("/account/profile", "/account/email", "/account/email/confirm", "/account/export", "/account/delete")
        for path in paths:
            assert (await e.c.get(path, allow_redirects=False)).headers["Location"] == "/login"
        await e.register()
        await e.login()
        for path in paths:
            assert (await e.c.post(path, data={"current": GOOD, "confirm": "DELETE"})).status == 403
        assert e.count() == 1
    run(test, tmp_path)


def test_change_email_needs_both_proofs_and_ends_other_sessions(tmp_path):
    async def test(e):
        await e.register()
        await e.register("taken@example.com")
        await e.login()
        b = await e.browser()
        await e.login(c=b)
        await e.post("/forgot", c=await e.browser(), email="rider@example.com")
        reset = e.reset_link()
        e.outbox.sent.clear()
        new = "new@example.com"
        assert (await e.post("/account/email", current="wrong", email=new)).status == 400
        taken = await e.post("/account/email", current=GOOD, email="taken@example.com")
        assert not e.outbox.sent
        sent = await e.post("/account/email", current=GOOD, email=new.upper())
        assert taken.status == sent.status == 200 and await taken.text() == await sent.text()
        assert e.outbox.sent[-1]["to"] == new
        path = re.search(r"(/account/email/confirm\?token=\S+)", e.outbox.sent[-1]["text"]).group(1)
        token = path.split("=")[1]
        url = "/account/email/confirm"
        assert (await e.c.get(path)).status == 200 and not e.user(new)
        assert (await e.post(url, form_at="/account", token=token, c=b)).status == 400
        assert (await e.post(url, form_at=path, token=token)).status == 303
        assert e.user(new) and not e.user() and await e.logged_in() and not await e.logged_in(b)
        assert e.outbox.sent[-1]["to"] == "rider@example.com"
        assert (await e.c.get(path)).status == 400 and (await b.get(reset)).status == 400
        assert e.acc.store.start_reset(e.user(new)["id"], "rider@example.com") is None
        assert (await e.login(email=new, c=b)).status == 303
    run(test, tmp_path)


def test_delete_requires_explicit_confirmation_and_removes_related_data(tmp_path):
    async def test(e):
        await e.register()
        await e.register("other@example.com")
        await e.login()
        await turn_on_two_step(e)
        assert (await e.post("/account/delete", current=GOOD)).status == 400
        assert (await e.post("/account/delete", confirm="DELETE", current="wrong")).status == 400
        assert e.count() == 2
        uid = e.user()["id"]
        r = await e.post("/account/delete", confirm="DELETE", current=GOOD)
        assert r.status == 200 and not await e.logged_in() and not e.user() and e.user("other@example.com")
        for table in ("sessions", "devices", "events", "recovery_codes", "email_tokens", "identities", "oauth_states"):
            assert not e.acc.store.db.execute(f"SELECT 1 FROM {table} WHERE user_id = ?", (uid,)).fetchone()
    run(test, tmp_path)


def test_provider_account_actions_consume_one_fresh_sign_in(tmp_path):
    async def test(e):
        await provider_sign_in(e, e.c, sub="g-ada", email="ada@gmail.com", name="Ada")
        for action, values in (("delete", {"confirm": "DELETE"}), ("email", {"email": "a@example.com"}), ("export", {})):
            assert (await e.post("/account/" + action, **values)).status == 400
        await confirm_with_provider(e, e.c, sub="g-ada", email="ada@gmail.com")
        assert (await e.post("/account/export")).status == 200
        assert (await e.post("/account/delete", confirm="DELETE")).status == 400
    run(test, tmp_path, **GOOGLE)


def test_deleted_rider_id_is_not_reassigned(tmp_path):
    async def test(e):
        await e.register()
        await e.login()
        uid = e.user()["id"]
        await e.post("/account/delete", current=GOOD, confirm="DELETE")
        await e.register("new@example.com")
        assert e.user("new@example.com")["id"] > uid
    run(test, tmp_path)


def test_email_change_link_expires_and_is_replaced(tmp_path):
    async def test(e):
        await e.register()
        await e.login()
        links = []
        for address in ("one@example.com", "two@example.com"):
            await e.post("/account/email", current=GOOD, email=address)
            links.append(re.search(r"(/account/email/confirm\?token=\S+)", e.outbox.sent[-1]["text"]).group(1))
        assert (await e.c.get(links[0])).status == 400
        assert (await e.c.get(links[1])).status == 200
        e.clock.t += db.VERIFY_TTL_S
        assert (await e.c.get(links[1])).status == 400
        assert e.user()["email"] == "rider@example.com"
    run(test, tmp_path)


def test_a_bad_confirmation_link_says_where_and_in_which_browser(tmp_path):
    """The error page names the service's public address and the same-browser rule, with a
    localhost / 127.0.0.1 note on this computer; a page opened at another address than the
    service's own says so (the sign-up's cookie would not reach the link)."""
    async def test(e):
        await e.sign_up()
        other = await e.browser()                       # opened in another browser: no cookie half
        r = await other.get(e.link())
        text = await r.text()
        assert r.status == 400 and "http://127.0.0.1:8767" in text and "same browser" in text
        assert "localhost" in text and "127.0.0.1" in text
        # this test server is not at 127.0.0.1:8767 (the configured address): every page says so
        port = e.c.server.port
        assert f"You opened this page at http://127.0.0.1:{port}" in text
        assert "Use http://127.0.0.1:8767 instead" in await (await e.c.get("/signup")).text()
        assert "It opens at http://127.0.0.1:8767" in await (await e.c.get("/signup/sent")).text()
    run(test, tmp_path)

    async def here(e):                                  # at its own address: no note
        e.acc.cfg.base_url = f"http://127.0.0.1:{e.c.server.port}"
        assert "You opened this page" not in await (await e.c.get("/signup")).text()
        r = await e.c.get("/verify?token=" + "a" * 22)
        assert r.status == 400 and "You opened this page" not in await r.text()
    run(here, tmp_path / "b")

    async def public(e):                                # a public address: no loopback note
        text = await (await e.c.get("/verify?token=" + "a" * 22)).text()
        assert "https://accounts.example.org" in text and "localhost" not in text
    run(public, tmp_path / "c", base_url="https://accounts.example.org")


def test_login_and_forgot_do_the_same_work_for_unknown_addresses(tmp_path, monkeypatch):
    """Structural: what only an existing account causes (the failed-login log line, the
    reset link and its log line) is not waited for on the request path. The writes are held
    until the answers are back; an answer that waited would not come."""
    import threading
    import time as _time

    async def test(e):
        await e.register()
        gate, writes = threading.Event(), []
        store = e.acc.store
        real_log, real_reset = store.log_event, store.start_reset

        def held(real, name):
            def f(*a, **k):
                writes.append(name)
                gate.wait(10)
                return real(*a, **k)
            return f
        monkeypatch.setattr(store, "log_event", held(real_log, "log_event"))
        monkeypatch.setattr(store, "start_reset", held(real_reset, "start_reset"))

        async def answer(url, **form):
            c = e.c
            data = {"csrf": await e.csrf(url, c), **form}
            return await asyncio.wait_for(c.post(url, data=data, allow_redirects=False), 5)

        r = await answer("/login", email="rider@example.com", password="wrong-password-1")
        assert r.status == 401
        r = await answer("/forgot", email="rider@example.com")
        assert r.status == 303 and r.headers["Location"] == "/forgot/sent"
        assert not e.outbox.sent                          # still held: the answer came first
        gate.set()
        await e.acc.idle()
        assert sorted(set(writes)) == ["log_event", "start_reset"]
        kinds = [row[0] for row in store.db.execute("SELECT kind FROM events ORDER BY id")]
        assert "login_failed" in kinds and "reset_requested" in kinds
        m, = e.outbox.sent
        assert m["to"] == "rider@example.com" and "/reset?token=" in m["text"]

        # loosely, by the clock: slow writes make no difference between the two kinds of address
        writes.clear()
        gate.clear()

        def slow(real):
            def f(*a, **k):
                _time.sleep(0.2)
                return real(*a, **k)
            return f
        monkeypatch.setattr(store, "log_event", slow(real_log))
        monkeypatch.setattr(store, "start_reset", slow(real_reset))
        took = {}
        for who in ("rider@example.com", "ghost@example.com"):
            ts = []
            for i in range(3):
                t0 = _time.perf_counter()
                await answer("/login", email=who, password=f"wrong-password-{i}")
                await answer("/forgot", email=who)
                ts.append(_time.perf_counter() - t0)
            took[who] = sorted(ts)[1]
        # an awaited write would add at least 0.4 s (two of them) to every known-address round
        assert took["rider@example.com"] < took["ghost@example.com"] + 0.3, took
        await e.acc.idle()
    run(test, tmp_path)


def test_a_loopback_proxy_without_behind_proxy_is_warned_about(tmp_path, caplog):
    async def test(e):
        with caplog.at_level("WARNING", logger="openride.accounts"):
            await e.c.get("/login")
            assert "behind-proxy" not in caplog.text                       # no proxy: nothing to say
            for _ in range(2):
                await e.c.get("/login", headers={"X-Forwarded-For": "203.0.113.9"})
        assert caplog.text.count("--behind-proxy is off") == 1             # once
    run(test, tmp_path)

    async def behind(e):
        with caplog.at_level("WARNING", logger="openride.accounts"):
            await e.c.get("/login", headers={"X-Forwarded-For": "203.0.113.9"})
        assert "--behind-proxy is off" not in caplog.text
    caplog.clear()
    run(behind, tmp_path / "b", behind_proxy=True, base_url="https://accounts.example.org")


def test_logging_in_again_in_the_same_browser_ends_its_previous_login(tmp_path):
    """A browser already logged in that logs in again (password or second step) keeps one
    login: the previous session ends instead of being left behind."""
    async def test(e):
        await e.register()
        assert (await e.login()).status == 303
        first = e.cookie(e.c)
        r = await e.post("/login", form_at="/account/security", email="rider@example.com", password=GOOD)
        assert r.status == 303 and e.cookie(e.c) != first
        assert e.sessions() == 1
        page = await (await e.c.get("/account/security")).text()
        assert page.count("(this device)") == 1 and "Log this device out" not in page
        old = await e.browser()                            # the first cookie no longer logs anyone in
        old.session.cookie_jar.update_cookies({"openride_session": first})
        assert not await e.logged_in(old)
        # with two-step login on, the second step ends it too
        secret, _ = await turn_on_two_step(e)
        before = e.cookie(e.c)
        r = await e.post("/login", form_at="/account/security", email="rider@example.com", password=GOOD)
        assert r.headers["Location"] == "/login/code"
        r = await e.post("/login/code", code=app_code(e, secret))
        assert r.status == 303 and e.cookie(e.c) != before and e.sessions() == 1
    run(test, tmp_path)
