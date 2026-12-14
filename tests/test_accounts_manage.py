"""Managing the accounts service from /admin: the mail server's settings (saved in the
database, password sealed, a test email), listing accounts, invitations, new confirmation
links, changing an account's address, deleting it, and the administrator role given on the
pages. Same harness as test_accounts.py and test_accounts_admin.py."""
import re
import socketserver
import threading
from urllib.parse import unquote

import pytest

from openride.accounts import db, mail
from openride.accounts.app import ADMIN_FRESH_S, Config
from test_accounts import GOOD, run
from test_accounts_admin import BOSS, admin_post, kinds, setup
from test_accounts_apps import connected

NEW = "brand-new-password-for-you"


def admin_run(test, tmp_path, **cfg):
    run(test, tmp_path, admins=[BOSS], **cfg)


async def mail_post(e, action, c=None, **data):
    return await e.post(f"/admin/mail/{action}", c=c, form_at="/admin/mail", **data)


MAIL = dict(host="smtp.example.org", port="587", tls="starttls", user="mailer", sender="openride <no-reply@example.org>")


def link(e, path, n=-1):
    return re.search(rf"http://127\.0\.0\.1:8767({path}\?token=\S+)", e.outbox.sent[n]["text"]).group(1)


async def form_fields(e, path, c=None):
    html = await (await (c or e.c).get(path)).text()
    return dict(re.findall(r'name="(csrf|token)" value="([^"]+)"', html))


async def welcome(e, path, password=NEW, name="Invited Rider", c=None):
    fields = await form_fields(e, path, c)
    return await (c or e.c).post("/welcome", data={**fields, "name": name, "password": password, "password2": password,
                                                   "terms": "yes"}, allow_redirects=False)


async def make_db_admin(e, email="rider@example.com"):
    """Give the role from the pages, then that account turns on two-step login."""
    from test_accounts import turn_on_two_step
    uid = e.user(email)["id"]
    r = await admin_post(e, uid, "grant-admin")
    assert r.headers["Location"].endswith("?ok=granted")
    other = await e.browser()
    await e.login(email, c=other)
    await turn_on_two_step(e, other)
    return other, uid


# ------------------------------------------------------------ mail server --
def test_mail_settings_saved_sealed_and_never_shown(tmp_path):
    async def test(e):
        await setup(e)
        html = await (await e.c.get("/admin/mail")).text()
        assert "the built-in default" in html and "Not set." in html
        assert "not really going out" in html                                   # still the local test inbox
        assert "not really going out" in await (await e.c.get("/admin")).text()
        r = await mail_post(e, "save", **MAIL, password="smtp-secret-123")
        assert r.status == 303 and r.headers["Location"] == "/admin/mail?ok=saved"
        stored = e.acc.store.settings("mail.")
        assert stored["mail.host"] == "smtp.example.org" and stored["mail.port"] == "587"
        assert stored["mail.password"].startswith("v1:") and "smtp-secret-123" not in stored["mail.password"]
        raw = open(tmp_path / "accounts.db", "rb").read()
        assert b"smtp-secret-123" not in raw                                    # sealed at rest
        html = await (await e.c.get("/admin/mail")).text()
        assert "smtp-secret-123" not in html and "Set. Leave empty to keep it." in html and "saved here" in html
        assert "not really going out" not in html
        assert "not really going out" not in await (await e.c.get("/admin")).text()
        m = e.acc.mail_settings()
        assert m["password"] == ("smtp-secret-123", "saved") and m["host"] == ("smtp.example.org", "saved")
        # left empty: the password stays
        await mail_post(e, "save", **{**MAIL, "user": "mailer2"}, password="")
        assert e.acc.mail_settings()["password"][0] == "smtp-secret-123"
        assert e.acc.mail_settings()["user"] == ("mailer2", "saved")
        # cleared
        await mail_post(e, "save", **MAIL, password="", clear_password="yes")
        assert e.acc.mail_settings()["password"] == ("", "saved")
        assert "Not set." in await (await e.c.get("/admin/mail")).text()
        # the admin's own log says what changed, never the secret
        boss = e.user(BOSS)["id"]
        details = [x["detail"] for x in e.acc.store.events(boss, 100) if x["kind"] == "admin_action"]
        assert any("mail_settings" in d and "password" in d for d in details)
        assert not any("smtp-secret" in d or "mailer" in d for d in details)
        # forget them: back to the defaults
        r = await mail_post(e, "reset")
        assert r.headers["Location"] == "/admin/mail?ok=reset" and e.acc.store.settings("mail.") == {}
        assert e.acc.mail_settings()["host"] == ("127.0.0.1", "default")
    admin_run(test, tmp_path)


def test_mail_settings_are_checked(tmp_path):
    async def test(e):
        await setup(e)
        r = await mail_post(e, "save", **{**MAIL, "tls": "none"}, password="pw")
        html = await r.text()
        assert r.status == 400 and "refusing to send mail to smtp.example.org without encryption" in html
        assert "pw" not in re.findall(r'name="password"[^>]*value="([^"]*)"', html)
        for bad, field in ((dict(port="0"), "port"), (dict(port="x"), "port"), (dict(host="bad host!"), "host"),
                           (dict(tls="plain"), "tls"), (dict(sender="nobody"), "sender"),
                           (dict(sender="a <x@example.org>\r\nBcc: y@example.org"), ""),
                           (dict(sender="a <x@example.org>\rBcc: y@example.org"), ""),
                           (dict(sender="a <x@example.org> Bcc: y@example.org"), ""),
                           (dict(sender="a <x@example.org>, y@example.org"), ""),
                           (dict(host="smtp.example.org\r\nRCPT TO:<y@example.org>"), ""),
                           (dict(user="me\r\nRCPT TO:<y@example.org>"), ""),
                           (dict(user="me\x00"), "")):
            r = await mail_post(e, "save", **{**MAIL, **bad}, password="pw")
            assert r.status == 400, bad
        assert e.acc.store.settings("mail.") == {}
        # a server on this machine may go without encryption
        r = await mail_post(e, "save", **{**MAIL, "host": "127.0.0.1", "port": "2525", "tls": "none"})
        assert r.status == 303 and e.acc.mail_settings()["port"] == (2525, "saved")
    admin_run(test, tmp_path)


def test_mail_headers_refuse_line_breaks_on_every_python():
    """Header injection is refused by our own checks, not only by newer Pythons' email package."""
    from openride.accounts.app import sender_ok
    from openride.accounts.mail import MailError, SmtpMailer
    assert sender_ok("openride <no-reply@example.org>") and sender_ok("no-reply@example.org")
    assert sender_ok('"Open, Ride" <no-reply@example.org>')
    for bad in ("a <x@example.org>\r\nBcc: y@example.org", "a <x@example.org>\rBcc: y@example.org",
                "a <x@example.org>\nBcc: y@example.org", "a <x@example.org> Bcc: y@example.org",
                "a <x@example.org>, y@example.org", "x@example.org y@example.org", "nobody", "",
                "a <x@example.org>\u2028Bcc: y@example.org", "a\x00 <x@example.org>"):
        assert not sender_ok(bad), bad
    for kw in (dict(sender="a <x@example.org>\r\nBcc: y@example.org"), dict(host="127.0.0.1\r\nQUIT"),
               dict(user="me\nRCPT TO:<y@example.org>")):
        with pytest.raises(MailError):
            SmtpMailer(**kw)
    m = SmtpMailer()
    for to, subject in (("x@example.org\r\nBcc: y@example.org", "hi"), ("x@example.org", "hi\r\nBcc: y@example.org"),
                        ("x@example.org", "hi\rBcc: y@example.org")):
        with pytest.raises(MailError):
            m.send(to, subject, "text")


def test_environment_seeds_and_saved_settings_win(tmp_path):
    cfg = Config.from_env({"OPENRIDE_SMTP_HOST": "relay.example.net", "OPENRIDE_SMTP_PORT": "465",
                           "OPENRIDE_SMTP_PASSWORD": "env-secret-456"})
    assert cfg.mail_env == {"smtp_host", "smtp_port", "smtp_password"}

    async def test(e):
        await setup(e)
        e.acc.cfg.smtp_host, e.acc.cfg.smtp_port, e.acc.cfg.smtp_password = "relay.example.net", 465, "env-secret-456"
        e.acc.cfg.mail_env = cfg.mail_env
        html = await (await e.c.get("/admin/mail")).text()
        assert "from the environment (OPENRIDE_SMTP_HOST)" in html and "env-secret-456" not in html
        assert "Set. Leave empty to keep it." in html
        # saving only the sender: the rest keeps following the environment
        r = await mail_post(e, "save", host="relay.example.net", port="465", tls="auto", user="",
                            sender="Club <club@example.net>")
        assert r.status == 303
        m = e.acc.mail_settings()
        assert m["sender"] == ("Club <club@example.net>", "saved")
        assert m["host"] == ("relay.example.net", "env") and m["password"] == ("env-secret-456", "env")
        # a saved field wins over the environment
        await mail_post(e, "save", host="smtp.example.org", port="465", tls="auto", user="", sender="Club <club@example.net>")
        assert e.acc.mail_settings()["host"] == ("smtp.example.org", "saved")
    admin_run(test, tmp_path)


def test_mail_changes_need_an_owner_csrf_and_fresh_login(tmp_path):
    async def test(e):
        rider, uid, _ = await setup(e)
        e.outbox.sent.clear()
        r = await e.c.post("/admin/mail/save", data={**MAIL}, allow_redirects=False)
        assert r.status == 403 and e.acc.store.settings("mail.") == {}
        r = await rider.get("/admin/mail")
        assert r.status == 403
        e.clock.t += ADMIN_FRESH_S + 1
        assert (await e.c.get("/admin/mail")).status == 200
        r = await mail_post(e, "save", **MAIL)
        assert r.status == 303 and unquote(r.headers["Location"]) == "/admin/again?next=/admin/mail"
        r = await mail_post(e, "test")
        assert r.status == 303 and "/admin/again" in r.headers["Location"] and not e.outbox.sent
        assert e.acc.store.settings("mail.") == {}
    admin_run(test, tmp_path)


def test_a_role_admin_sees_but_cannot_change_the_mail_server(tmp_path):
    async def test(e):
        rider, uid, _ = await setup(e)
        other, _ = await make_db_admin(e)
        html = await (await other.get("/admin/mail")).text()
        assert "Only the administrators named in OPENRIDE_ACCOUNTS_ADMINS" in html and 'action="/admin/mail/save"' not in html
        r = await mail_post(e, "save", c=other, **MAIL)
        assert r.status == 403 and e.acc.store.settings("mail.") == {}
        r = await mail_post(e, "test", c=other)                                   # a test is fine
        assert r.status == 200 and e.outbox.sent[-1]["to"] == "rider@example.com"
    admin_run(test, tmp_path)


def test_test_email_reports_success_or_the_error(tmp_path):
    async def test(e):
        await setup(e)
        r = await mail_post(e, "test")
        assert r.status == 200 and f"Test email sent to {BOSS}" in await r.text()
        assert e.outbox.sent[-1]["to"] == BOSS and e.outbox.sent[-1]["subject"] == "openride test email"

        def down(to, subject, text):
            raise mail.MailError("could not send mail through smtp.example.org:587 (SMTPAuthenticationError)")
        e.acc.mailer.send = down
        r = await mail_post(e, "test")
        assert r.status == 502 and "Not sent: could not send mail through smtp.example.org:587" in await r.text()

        def weird(to, subject, text):
            raise RuntimeError("login secret-leak")
        e.acc.mailer.send = weird
        r = await mail_post(e, "test")
        assert r.status == 502 and "RuntimeError" in await r.text() and "secret-leak" not in await r.text()
        boss = e.user(BOSS)["id"]
        assert [x["detail"] for x in e.acc.store.events(boss, 3)] == ["mail_test the mail server: failed"] * 2 + [
            "mail_test the mail server: sent"]
        for _ in range(7):
            await mail_post(e, "test")
        r = await mail_post(e, "test")
        assert r.status == 429                                                   # ten an hour
    admin_run(test, tmp_path)


class _Smtp(socketserver.StreamRequestHandler):
    """Just enough SMTP to take one message."""
    def handle(self):
        w = lambda line: self.wfile.write(line.encode() + b"\r\n")
        w("220 fake ESMTP")
        data = False
        while True:
            line = self.rfile.readline()
            if not line:
                return
            text = line.decode().rstrip("\r\n")
            if data:
                if text == ".":
                    data = False
                    w("250 queued")
                else:
                    self.server.got[-1]["data"] += text + "\n"
            elif text.upper().startswith("EHLO") or text.upper().startswith("HELO"):
                w("250 fake")
            elif text.upper().startswith("MAIL FROM"):
                self.server.got.append({"from": text, "rcpt": [], "data": ""})
                w("250 ok")
            elif text.upper().startswith("RCPT TO"):
                self.server.got[-1]["rcpt"].append(text)
                w("250 ok")
            elif text.upper() == "DATA":
                data = True
                w("354 go on")
            elif text.upper() == "QUIT":
                w("221 bye")
                return
            else:
                w("250 ok")


def test_saved_settings_take_effect_without_a_restart(tmp_path):
    server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), _Smtp)
    server.got = []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]

    async def test(e):
        await setup(e)
        e.acc.mail_fixed = False                     # as a real service: mail through the settings
        e.acc.reload_mail()
        assert isinstance(e.acc.mailer, mail.SmtpMailer) and e.acc.mailer.port == 1025
        r = await mail_post(e, "save", host="127.0.0.1", port=str(port), tls="auto", user="",
                            sender="Club <club@example.org>")
        assert r.status == 303 and e.acc.mailer.port == port
        r = await mail_post(e, "test")
        assert r.status == 200, await r.text()
        assert server.got and BOSS in server.got[-1]["rcpt"][0] and "club@example.org" in server.got[-1]["from"]
        assert "Subject: openride test email" in server.got[-1]["data"]
        server.shutdown()
        server.server_close()
        r = await mail_post(e, "test")                                          # nobody listening now
        assert r.status == 502 and f"could not send mail through 127.0.0.1:{port}" in await r.text()
    try:
        admin_run(test, tmp_path)
    finally:
        server.server_close()


def test_bad_saved_settings_fall_back_to_the_environment_at_startup(tmp_path):
    from openride.accounts.app import Accounts
    from openride.accounts.db import Store
    cfg = Config(db_path=str(tmp_path / "a.db"))
    store = Store(cfg.db_path)
    store.save_settings({"mail.host": "smtp.example.org", "mail.tls": "none"})
    acc = Accounts(cfg, store=store)
    assert acc.mailer.host == "127.0.0.1"
    acc.store.close()


# --------------------------------------------------------------- the list --
def test_list_filters_sorts_and_pages(tmp_path):
    async def test(e):
        rider, uid, _ = await setup(e)
        boss = e.user(BOSS)["id"]
        for n in range(3):
            e.clock.t += 10
            await e.sign_up(f"new{n}@example.com", name=f"New {n}")              # never confirmed
        html = await (await e.c.get("/admin")).text()
        assert "Ada Rider" in html and "new2@example.com" in html and "5 accounts" in html
        assert html.index("new2@example.com") < html.index("new0@example.com")  # newest first
        html = await (await e.c.get("/admin?sort=created_old")).text()
        assert html.index("boss@example.com") < html.index("new0@example.com")
        html = await (await e.c.get("/admin?only=unconfirmed")).text()
        assert "new0@example.com" in html and "Ada Rider" not in html and "3 accounts" in html
        html = await (await e.c.get("/admin?only=two_step_on")).text()
        assert "boss@example.com" in html and "Ada Rider" not in html
        html = await (await e.c.get("/admin?only=two_step_off")).text()
        assert "boss@example.com" not in html and "Ada Rider" in html
        html = await (await e.c.get("/admin?only=admins")).text()
        assert "boss@example.com" in html and "<b>owner</b>" in html and "1 account)" in html
        e.clock.t += 5
        await e.login("rider@example.com", c=rider)
        html = await (await e.c.get("/admin?sort=last_login")).text()
        rows = re.findall(r"<tr><td><a href=\"/admin/accounts/(\d+)\"", html)
        assert rows[:2] == [str(uid), str(boss)]                                  # logged in latest first; never last
        await admin_post(e, uid, "disable")
        html = await (await e.c.get("/admin?only=disabled")).text()
        assert "Ada Rider" in html and "1 account)" in html
        html = await (await e.c.get("/admin?only=nonsense&sort=nonsense&page=x")).text()
        assert "5 accounts" in html
        # pages of 50
        for n in range(50):
            e.acc.store.sign_up(f"bulk{n:02}@example.com", "Bulk", "hash", "t")
        html = await (await e.c.get("/admin")).text()
        assert "Page 1 of 2 (55 accounts)" in html and "page=2" in html and html.count("<tr><td>") == 50
        html = await (await e.c.get("/admin?page=2")).text()
        assert "Page 2 of 2" in html and html.count("<tr><td>") == 5 and "Previous" in html
        html = await (await e.c.get("/admin?q=bulk&only=unconfirmed")).text()
        assert "Page 1 of 1 (50 accounts)" in html and "q=bulk" not in html     # no next page to link to
    admin_run(test, tmp_path)


# ------------------------------------------------------------ invitations --
def test_invite_someone(tmp_path):
    async def test(e):
        await setup(e)
        r = await e.post("/admin/invite", form_at="/admin", email="Guest@Example.com", name="Guest Rider")
        assert r.status == 303
        uid = int(re.search(r"/admin/accounts/(\d+)\?ok=invited", r.headers["Location"]).group(1))
        guest = e.user("guest@example.com")
        assert guest["id"] == uid and guest["email_verified_at"] is None and guest["password_hash"] == ""
        msg = e.outbox.sent[-1]
        assert msg["to"] == "guest@example.com" and "Choose your" in msg["text"]
        assert "invited" in await (await e.c.get(f"/admin/accounts/{uid}")).text()
        # a confirmed address can't be invited
        r = await e.post("/admin/invite", form_at="/admin", email="rider@example.com")
        assert r.status == 400 and "already has this address" in await r.text()
        r = await e.post("/admin/invite", form_at="/admin", email="not an address")
        assert r.status == 400
        # a day later it is still there (a plain sign-up would be forgotten)
        e.clock.t += 2 * 86400
        e.acc.store.purge()
        assert e.user("guest@example.com")
        path = link(e, "/welcome")
        b = await e.browser()
        assert (await b.get(path)).status == 200
        r = await welcome(e, path, password="short", c=b)
        assert r.status == 400 and e.user("guest@example.com")["email_verified_at"] is None
        r = await welcome(e, path, c=b)
        assert r.status == 200 and "Your account is ready" in await r.text()
        guest = e.user("guest@example.com")
        assert guest["email_verified_at"] and guest["display_name"] == "Invited Rider" and guest["invited_at"] is None
        assert guest["terms_version"]
        assert (await e.login("guest@example.com", NEW, c=b)).status == 303 and await e.logged_in(b)
        assert (await e.c.get(path)).status == 400                              # once
        assert ("admin_invited", "acct-1") in kinds(e, uid) and ("invite_accepted", "") in kinds(e, uid)
    admin_run(test, tmp_path)


def test_invitation_links_expire(tmp_path):
    async def test(e):
        await setup(e)
        await e.post("/admin/invite", form_at="/admin", email="late@example.com")
        path = link(e, "/welcome")
        assert e.user("late@example.com")["display_name"] == "late"
        e.clock.t += db.INVITE_TTL_S + 1
        assert (await e.c.get(path)).status == 400
        e.acc.store.purge()
        assert e.user("late@example.com") is None
    admin_run(test, tmp_path)


def test_email_sending_actions_are_rate_limited(tmp_path):
    async def test(e):
        await setup(e)
        for _ in range(3):
            r = await e.post("/admin/invite", form_at="/admin", email="spam@example.com")
            assert r.status == 303
        r = await e.post("/admin/invite", form_at="/admin", email="spam@example.com")
        assert r.status == 429 and "Too many emails" in await r.text()
    admin_run(test, tmp_path)


# ------------------------------------------------------ the email address --
def test_resend_confirmation_and_mark_confirmed(tmp_path):
    async def test(e):
        await setup(e)
        await e.sign_up("lost@example.com", name="Lost Rider")
        uid = e.user("lost@example.com")["id"]
        e.outbox.sent.clear()
        r = await admin_post(e, uid, "resend")
        assert r.headers["Location"].endswith("?ok=resent") and e.outbox.sent[-1]["to"] == "lost@example.com"
        path = link(e, "/welcome")
        b = await e.browser()
        assert (await welcome(e, path, name="Lost Rider", c=b)).status == 200
        assert (await e.login("lost@example.com", GOOD, c=b)).status == 401   # whoever signed up chose that one
        assert (await e.login("lost@example.com", NEW, c=b)).status == 303
        assert (await admin_post(e, uid, "resend")).headers["Location"].endswith("?ok=nothing")
        # marking confirmed
        await e.sign_up("vouched@example.com")
        uid2 = e.user("vouched@example.com")["id"]
        r = await admin_post(e, uid2, "confirm-email")
        assert r.headers["Location"].endswith("?ok=confirmed") and e.user("vouched@example.com")["email_verified_at"]
        assert (await e.login("vouched@example.com", c=b)).status == 303
        assert ("admin_email_confirmed", "acct-1") in kinds(e, uid2) and ("admin_confirm_sent", "acct-1") in kinds(e, uid)
    admin_run(test, tmp_path)


def test_change_an_accounts_email(tmp_path):
    async def test(e):
        rider, uid, token = await setup(e)
        r = await admin_post(e, uid, "email", email="taken@example.com")
        assert r.headers["Location"].endswith("?ok=email_sent")
        assert e.outbox.sent[-1]["to"] == "taken@example.com" and e.user()["email"] == "rider@example.com"
        path = link(e, "/email/new")
        # someone takes the address meanwhile: the link no longer works
        await e.register("taken@example.com", GOOD, "Taker")
        fields = await form_fields(e, path)
        assert (await e.c.post("/email/new", data=fields)).status == 400
        r = await admin_post(e, uid, "email", email="taken@example.com")
        assert r.status == 400 and "Another account" in await r.text()
        r = await admin_post(e, uid, "email", email="rider@example.com")
        assert r.status == 400
        r = await admin_post(e, uid, "email", email="ada@example.com")
        path = link(e, "/email/new")
        b = await e.browser()
        html = await (await b.get(path)).text()
        assert "ada@example.com" in html and e.user("ada@example.com") is None  # opening it changes nothing
        r = await b.post("/email/new", data=await form_fields(e, path, b))
        assert r.status == 200 and e.user("ada@example.com")["id"] == uid and e.user() is None
        await e.acc.idle()
        assert e.outbox.sent[-1]["to"] == "rider@example.com" and "changed" in e.outbox.sent[-1]["subject"]
        assert not await e.logged_in(rider)                                      # its logins ended
        assert (await b.post("/email/new", data=await form_fields(e, "/login", b) | {"token": path.split("=")[1]})).status == 400
        assert ("admin_email_change", "acct-1") in kinds(e, uid) and ("email_changed", "") in kinds(e, uid)
        # not on your own account
        r = await admin_post(e, e.user(BOSS)["id"], "email", email="boss2@example.com")
        assert r.status == 400
    admin_run(test, tmp_path)


# ------------------------------------------------------------------ delete --
def test_delete_an_account(tmp_path):
    async def test(e):
        rider, uid, token = await setup(e)
        boss = e.user(BOSS)["id"]
        r = await admin_post(e, uid, "delete", confirm_email="someone@example.com")
        assert r.status == 400 and "Type the account" in await r.text() and e.user()
        r = await admin_post(e, uid, "delete", confirm_email=" Rider@Example.com ")
        assert r.status == 303 and r.headers["Location"] == "/admin?ok=deleted"
        assert e.user() is None and "The account was deleted." in await (await e.c.get(r.headers["Location"])).text()
        for table in ("sessions", "app_tokens", "events", "identities", "email_tokens"):
            assert e.acc.store.db.execute(f"SELECT COUNT(*) FROM {table} WHERE user_id = ?", (uid,)).fetchone()[0] == 0
        assert not await e.logged_in(rider)
        assert (await e.c.get("/api/me", headers={"Authorization": f"Bearer {token}"})).status == 401
        assert e.outbox.sent[-1]["to"] == "rider@example.com" and "deleted" in e.outbox.sent[-1]["subject"]
        details = [x["detail"] for x in e.acc.store.events(boss, 10) if x["kind"] == "admin_action"]
        assert details[0] == f"deleted acct-{uid}" and not any("rider@" in d for d in details)
        # a new account never takes the deleted one's id
        await e.register("rider@example.com", GOOD, "Again")
        assert e.user()["id"] != uid
        r = await admin_post(e, boss, "delete", confirm_email=BOSS)                # not your own
        assert r.status == 400 and e.user(BOSS)
        r = await e.c.post("/admin/accounts/999/delete", data={"csrf": await e.csrf("/admin"), "confirm_email": "x@example.com"})
        assert r.status == 404
    admin_run(test, tmp_path)


# -------------------------------------------------------- administrators --
def test_grant_and_revoke_the_admin_role(tmp_path):
    async def test(e):
        rider, uid, _ = await setup(e)
        boss = e.user(BOSS)["id"]
        assert (await rider.get("/admin")).status == 403
        other, _ = await make_db_admin(e)
        assert e.outbox.sent and any("administrator" in m["subject"] for m in e.outbox.sent)
        html = await (await other.get("/admin")).text()
        assert "Accounts" in html
        assert "<b>admin</b>" in await (await e.c.get("/admin?only=admins")).text()
        # the role admin can't touch the owner, nor revoke itself
        for action, data in (("disable", {}), ("delete", {"confirm_email": BOSS}), ("logout", {}),
                             ("email", {"email": "x@example.com"})):
            r = await admin_post(e, boss, action, c=other, **data)
            assert r.status == 403 and "only another owner" in await r.text(), action
        assert e.user(BOSS) and e.user(BOSS)["disabled_at"] is None
        r = await admin_post(e, uid, "revoke-admin", c=other)
        assert r.status == 400 and e.user()["admin_granted_at"]
        r = await admin_post(e, boss, "revoke-admin")                              # owners have no role to take
        assert r.status == 400                                                     # (and not on your own account)
        # it can manage the rest
        await e.sign_up("x@example.com")
        r = await admin_post(e, e.user("x@example.com")["id"], "confirm-email", c=other)
        assert r.headers["Location"].endswith("?ok=confirmed")
        # and loses the pages when the owner takes the role back
        r = await admin_post(e, uid, "revoke-admin")
        assert r.headers["Location"].endswith("?ok=revoked") and e.user()["admin_granted_at"] is None
        assert (await other.get("/admin")).status == 403
        assert [k for k, a in kinds(e, uid) if a][:2] == ["admin_revoked", "admin_granted"]
        # only a confirmed, enabled account
        await e.sign_up("unconfirmed@example.com")
        r = await admin_post(e, e.user("unconfirmed@example.com")["id"], "grant-admin")
        assert r.status == 400 and e.user("unconfirmed@example.com")["admin_granted_at"] is None
    admin_run(test, tmp_path)


def test_a_role_admin_needs_two_step(tmp_path):
    async def test(e):
        rider, uid, _ = await setup(e)
        await admin_post(e, uid, "grant-admin")
        r = await rider.get("/admin")
        assert r.status == 403 and "Two-step login needed" in await r.text()
    admin_run(test, tmp_path)


@pytest.mark.parametrize("action,data", [
    ("resend", {}), ("confirm-email", {}), ("email", {"email": "new@example.com"}),
    ("delete", {"confirm_email": "rider@example.com"}), ("grant-admin", {}), ("revoke-admin", {})])
def test_every_new_action_needs_the_form_token_and_a_fresh_login(tmp_path, action, data):
    async def test(e):
        rider, uid, _ = await setup(e)
        if action in ("resend", "confirm-email"):
            await e.sign_up("new-one@example.com", name="New One")
            uid = e.user("new-one@example.com")["id"]
        if action == "revoke-admin":
            e.acc.store.set_admin(uid, True)
        e.outbox.sent.clear()
        before = e.acc.store.user(uid)
        r = await e.c.post(f"/admin/accounts/{uid}/{action}", data=data, allow_redirects=False)
        assert r.status == 403
        r = await e.c.post(f"/admin/accounts/{uid}/{action}", data={"csrf": "x" * 40, **data}, allow_redirects=False)
        assert r.status == 403
        if action != "revoke-admin":                                              # (that rider is one now)
            r = await rider.post(f"/admin/accounts/{uid}/{action}", allow_redirects=False,
                                 data={"csrf": await e.csrf("/account", rider), **data})
            assert r.status == 403                                                # not an admin
        e.clock.t += ADMIN_FRESH_S + 1
        r = await admin_post(e, uid, action, **data)
        assert r.status == 303 and "/admin/again" in r.headers["Location"]
        assert dict(e.acc.store.user(uid)) == dict(before) and not e.outbox.sent
    admin_run(test, tmp_path)


def test_invite_needs_the_form_token_and_a_fresh_login(tmp_path):
    async def test(e):
        await setup(e)
        e.outbox.sent.clear()
        r = await e.c.post("/admin/invite", data={"email": "a@example.com"}, allow_redirects=False)
        assert r.status == 403
        e.clock.t += ADMIN_FRESH_S + 1
        r = await e.post("/admin/invite", form_at="/admin", email="a@example.com")
        assert r.status == 303 and unquote(r.headers["Location"]) == "/admin/again?next=/admin"
        assert e.user("a@example.com") is None and not e.outbox.sent
    admin_run(test, tmp_path)


def test_no_secret_and_escaped_names_on_the_new_pages(tmp_path):
    async def test(e):
        await setup(e)
        await mail_post(e, "save", **MAIL, password="smtp-secret-123")
        await e.post("/admin/invite", form_at="/admin", email="evil@example.com", name="<script>x</script>")
        uid = e.user("evil@example.com")["id"]
        token = link(e, "/welcome").split("token=")[1]
        html = ""
        for url in ("/admin", "/admin?only=unconfirmed", f"/admin/accounts/{uid}", "/admin/mail"):
            html += await (await e.c.get(url)).text()
        assert "smtp-secret-123" not in html and token not in html and "<script>x" not in html
        assert "&lt;script&gt;x&lt;/script&gt;" in html
        sealed = e.acc.store.settings("mail.")["mail.password"]
        assert sealed not in html
    admin_run(test, tmp_path)


def test_migration_keeps_last_logins(tmp_path):
    import sqlite3
    path = tmp_path / "v8.db"
    raw = sqlite3.connect(path)
    for n in range(8):
        raw.executescript(db.MIGRATIONS[n])
    raw.execute("PRAGMA user_version = 8")
    raw.execute("INSERT INTO users (id, email, display_name, password_hash, created_at, terms_version, terms_accepted_at) "
                "VALUES (1, 'a@example.com', 'A', 'h', 0, 't', 0)")
    raw.execute("INSERT INTO events (user_id, at, kind) VALUES (1, 100, 'login'), (1, 200, 'login'), (1, 300, 'logout')")
    raw.commit()
    raw.close()
    s = db.Store(path)
    assert s.user(1)["last_login_at"] == 200 and s.user(1)["admin_granted_at"] is None
    s.close()


def test_the_new_pages_in_spanish(tmp_path):
    async def test(e):
        rider, uid, _ = await setup(e)
        await e.post("/admin/invite", form_at="/admin", email="guest@example.com")
        html = ""
        for url in ("/admin", "/admin?only=admins", f"/admin/accounts/{uid}", f"/admin/accounts/{e.user('guest@example.com')['id']}",
                    "/admin/mail", link(e, "/welcome")):
            r = await e.c.get(url + ("&" if "?" in url else "?") + "lang=es")
            html += await r.text()
        assert "Servidor de correo" in html and "Invitar a alguien" in html and "Configura tu cuenta" in html
        assert "buzón local de pruebas" in html and "Más recientes primero" in html
        assert not re.search(r"\b(accounts|mail)\.[a-z_]+\.[a-z_]+", html)       # no key shown untranslated
    admin_run(test, tmp_path)
