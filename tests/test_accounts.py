"""The online accounts service: database, password rules, and sign-up with email
confirmation through the real HTTP API. Mail goes to an in-memory outbox, the clock is
a variable, and nothing touches the network."""
import asyncio
import hashlib
import re
import sqlite3
import sys

import pytest
from aiohttp.test_utils import TestClient, TestServer

from openride import cli
from openride.accounts import db, mail, passwords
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
        headers = {"Cookie": f"openride_csrf={form['csrf']}"}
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
                           headers={"Cookie": f"openride_csrf={csrf}"}, allow_redirects=False)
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
