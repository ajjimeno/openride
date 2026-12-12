"""The accounts web service: sign-up, email confirmation, logging in and passwords.

Run it with ``openride accounts``. On a server it sits behind an HTTPS proxy, like the
relay. Settings come from the environment (see ``Config.from_env``), so no secret has to
be written into a file in the repository.

What it takes care of:

- A sign-up never reveals whether an address already has an account: the page shown is
  the same, and the difference only reaches the address's own inbox.
- The emailed link is confirmed with a button, so a mail scanner that opens links can't
  use it up, and it works once, for an hour.
- The limits on wrong passwords, sign-ups and emails are counted in the database, so a
  restart doesn't reset them.
- Forms carry a token that must match a cookie, or the login once there is one
  (cross-site posts are refused), sign-ups are limited per address and per network
  address, and passwords are hashed off the event loop, a few at a time.
- A wrong password and an unknown address get the same answer in the same time, and
  repeated failures are slowed down per account and per network address.
- A login is a random token in an HttpOnly cookie, kept here only as a hash. Logging in
  always makes a new one; changing or resetting the password ends all the others.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import os
import re
import secrets
import time
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import quote, urlsplit

from aiohttp import web

from .. import config as core_config
from . import pages, passwords
from .db import SESSION_TTL_S, Store
from .mail import SmtpMailer

log = logging.getLogger("openride.accounts")

STATIC = Path(__file__).parent / "static"
CSRF_COOKIE = "openride_csrf"
SESSION_COOKIE = "openride_session"      # "__Host-openride_session" over https
TERMS_VERSION = "draft-1"
SIGNUPS_PER_IP = (10, 3600.0)        # attempts from one network address an hour
MAILS_PER_ADDRESS = (3, 3600.0)      # emails to one address an hour
RESETS_PER_IP = (10, 3600.0)         # password-reset requests from one network address an hour
LOGIN_FAILS_PER_ACCOUNT = (5, 900.0)     # wrong passwords for one account in 15 minutes
LOGIN_FAILS_PER_IP = (20, 900.0)         # wrong passwords from one network address in 15 minutes
PURGE_EVERY_S = 600.0
_EMAIL = re.compile(r"^[a-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+$")
_CSRF = re.compile(r"^[A-Za-z0-9_-]{20,64}$")
ACCOUNTS = web.AppKey("accounts", object)
try:                                     # who is logged in, kept on the request by the middleware
    USER, SESSION = web.RequestKey("user", object), web.RequestKey("session", object)
except AttributeError:                   # aiohttp before request keys existed
    USER, SESSION = "user", "session"


class ConfigError(RuntimeError):
    pass


@dataclass
class Config:
    base_url: str = "http://127.0.0.1:8767"     # how riders reach the service: goes into emailed links
    db_path: str = ""
    behind_proxy: bool = False
    breach_check: bool = True
    smtp_host: str = "127.0.0.1"
    smtp_port: int = 1025
    smtp_user: str = ""
    smtp_password: str = field(default="", repr=False)
    smtp_tls: str = "auto"
    mail_from: str = "openride <no-reply@openride.test>"

    @classmethod
    def from_env(cls, env=os.environ, **over) -> "Config":
        """``OPENRIDE_ACCOUNTS_URL``, ``OPENRIDE_ACCOUNTS_DB``, ``OPENRIDE_ACCOUNTS_BREACH_CHECK`` (0 turns
        it off), ``OPENRIDE_SMTP_HOST`` / ``_PORT`` / ``_USER`` / ``_PASSWORD`` / ``_TLS`` and
        ``OPENRIDE_MAIL_FROM``. The defaults suit a test on one computer with a local inbox."""
        c = cls(**over)
        c.base_url = env.get("OPENRIDE_ACCOUNTS_URL", c.base_url)
        c.db_path = env.get("OPENRIDE_ACCOUNTS_DB", c.db_path)
        c.breach_check = env.get("OPENRIDE_ACCOUNTS_BREACH_CHECK", "1").strip().lower() not in ("0", "no", "off", "false")
        c.smtp_host = env.get("OPENRIDE_SMTP_HOST", c.smtp_host)
        try:
            c.smtp_port = int(env.get("OPENRIDE_SMTP_PORT", c.smtp_port))
        except ValueError:
            raise ConfigError("OPENRIDE_SMTP_PORT must be a number") from None
        c.smtp_user = env.get("OPENRIDE_SMTP_USER", c.smtp_user)
        c.smtp_password = env.get("OPENRIDE_SMTP_PASSWORD", c.smtp_password)
        c.smtp_tls = env.get("OPENRIDE_SMTP_TLS", c.smtp_tls)
        c.mail_from = env.get("OPENRIDE_MAIL_FROM", c.mail_from)
        return c

    def check(self, public: bool = False) -> None:
        """Refuse settings that would break sign-up or weaken it. ``public`` is True when
        the service is reachable from other machines."""
        self.base_url = self.base_url.rstrip("/")
        u = urlsplit(self.base_url)
        if u.scheme not in ("http", "https") or not u.netloc or u.path or u.query:
            raise ConfigError("OPENRIDE_ACCOUNTS_URL must look like https://accounts.example.org")
        if (public or self.behind_proxy) and u.scheme != "https":
            raise ConfigError("set OPENRIDE_ACCOUNTS_URL to the service's public https:// address: "
                              "it goes into the links sent by email, and passwords must not travel over plain http")

    @property
    def secure(self) -> bool:
        return self.base_url.startswith("https://")


class Limiter:
    """The limits that slow down guessing and flooding, counted in the database: restarting
    the service gives nobody a fresh set of tries."""

    def __init__(self, store: Store):
        self.store = store

    def allow(self, key: str, limit: int, window: float) -> bool:
        """Count one more, unless the limit is reached."""
        return self.store.add_attempt(key, limit, window)

    def blocked(self, key: str, limit: int, window: float) -> bool:
        return self.store.attempts(key, window) >= limit

    def hit(self, key: str) -> None:
        self.store.add_attempt(key)

    def clear(self, key: str) -> None:
        self.store.clear_attempts(key)


class RateLimiter:
    """The same limits kept in memory only (tests, or a service that must not write them down)."""

    def __init__(self, now: Callable[[], float] = time.monotonic):
        self.now = now
        self.hits: dict[str, list[float]] = {}

    def allow(self, key: str, limit: int, window: float) -> bool:
        """Count one more, unless the limit is reached."""
        ok = not self.blocked(key, limit, window)
        if ok:
            self.hit(key)
        return ok

    def blocked(self, key: str, limit: int, window: float) -> bool:
        t = self.now()
        recent = [x for x in self.hits.get(key, ()) if t - x < window]
        if recent:
            self.hits[key] = recent
        else:
            self.hits.pop(key, None)
        return len(recent) >= limit

    def hit(self, key: str) -> None:
        t = self.now()
        self.hits.setdefault(key, []).append(t)
        if len(self.hits) > 50_000:       # forget the keys that have been quiet longest
            for k in sorted(self.hits, key=lambda k: self.hits[k][-1])[:10_000]:
                del self.hits[k]

    def clear(self, key: str) -> None:
        self.hits.pop(key, None)


def clean_email(raw: str) -> Optional[str]:
    """The address in the one form it is stored and compared in, or None if it isn't one."""
    e = unicodedata.normalize("NFKC", raw or "").strip().lower()
    return e if len(e) <= 254 and _EMAIL.match(e) else None


def clean_name(raw: str) -> str:
    s = "".join(ch for ch in unicodedata.normalize("NFKC", raw or "") if unicodedata.category(ch)[0] != "C")
    return " ".join(s.split())


class Accounts:
    def __init__(self, cfg: Config, store: Optional[Store] = None, mailer=None, hasher=None,
                 breached: Optional[Callable[[str], bool]] = None, limiter=None):
        self.cfg = cfg
        self.store = store or Store(cfg.db_path or core_config.home() / "accounts" / "accounts.db")
        self.mailer = mailer or SmtpMailer(cfg.smtp_host, cfg.smtp_port, cfg.mail_from, cfg.smtp_user,
                                           cfg.smtp_password, cfg.smtp_tls)
        self.hasher = hasher or passwords.Hasher()
        self.breached = breached or (passwords.breached if cfg.breach_check else (lambda _p: False))
        self.limiter = limiter or Limiter(self.store)
        self._hashing: Optional[asyncio.Semaphore] = None      # made on the server's own event loop
        self._dummy = ""                  # a hash no password matches: see _password_ok
        self._tasks: set[asyncio.Task] = set()

    # ------------------------------------------------------------- helpers --
    def _ip(self, request) -> str:
        if self.cfg.behind_proxy:
            fwd = request.headers.get("X-Forwarded-For", "")
            if fwd:
                return fwd.split(",")[-1].strip()
        return request.remote or "?"

    def _page(self, request, html: str, status: int = 200, new_csrf: str = "") -> web.Response:
        resp = web.Response(text=html, content_type="text/html", status=status)
        if new_csrf:
            resp.set_cookie(CSRF_COOKIE, new_csrf, httponly=True, samesite="Strict", secure=self.cfg.secure, path="/")
        return resp

    # the limiter reads and writes the database: off the event loop, like the rest of the store
    async def _allow(self, key: str, limit: int, window: float) -> bool:
        return await asyncio.to_thread(self.limiter.allow, key, limit, window)

    async def _blocked(self, key: str, limit: int, window: float) -> bool:
        return await asyncio.to_thread(self.limiter.blocked, key, limit, window)

    async def _hit(self, key: str) -> None:
        await asyncio.to_thread(self.limiter.hit, key)

    async def _clear(self, key: str) -> None:
        await asyncio.to_thread(self.limiter.clear, key)

    @staticmethod
    def _session_csrf(session: str) -> str:
        return hashlib.sha256(b"openride-form:" + session.encode()).hexdigest()

    def _csrf(self, request) -> tuple[str, str]:
        """The form token for this browser, and the same value again if a cookie has to be set.
        Logged in, the token is derived from the login, which no other site can read; before
        that it is a random value that must come back both in the form and in a cookie."""
        if request.get(SESSION):
            return self._session_csrf(request[SESSION]), ""
        have = request.cookies.get(CSRF_COOKIE, "")
        if _CSRF.match(have):
            return have, ""
        new = secrets.token_urlsafe(24)
        return new, new

    def _csrf_ok(self, request, form) -> bool:
        sent = str(form.get("csrf", ""))
        if request.get(SESSION):
            return hmac.compare_digest(self._session_csrf(request[SESSION]), sent)
        cookie = request.cookies.get(CSRF_COOKIE, "")
        return bool(_CSRF.match(cookie)) and hmac.compare_digest(cookie, sent)

    @property
    def _session_cookie(self) -> str:
        # the __Host- prefix makes browsers refuse the cookie unless it is Secure and bound to this host
        return "__Host-" + SESSION_COOKIE if self.cfg.secure else SESSION_COOKIE

    def _log_in(self, resp, token: str) -> None:
        resp.set_cookie(self._session_cookie, token, max_age=SESSION_TTL_S, httponly=True, samesite="Lax",
                        secure=self.cfg.secure, path="/")

    def _log_out(self, resp) -> None:
        resp.set_cookie(self._session_cookie, "", max_age=0, httponly=True, samesite="Lax", secure=self.cfg.secure, path="/")

    def _expired_form(self, request, text: str = "Go back, reload the page and try again.") -> web.Response:
        return self._page(request, pages.message("That form has expired", text), 403)

    async def _hash(self, password: str) -> str:
        if self._hashing is None:
            self._hashing = asyncio.Semaphore(4)      # Argon2 is heavy on purpose: a few at a time
        async with self._hashing:
            return await asyncio.to_thread(self.hasher.hash, password)

    async def _password_ok(self, stored: Optional[str], password: str) -> bool:
        """Check a password. With no account (``stored`` is None) the same work is done
        against a hash nothing matches, so the answer takes as long either way."""
        if not self._dummy:
            self._dummy = await self._hash(secrets.token_urlsafe(24))
        if self._hashing is None:
            self._hashing = asyncio.Semaphore(4)
        async with self._hashing:
            ok = await asyncio.to_thread(self.hasher.verify, stored or self._dummy, password[:passwords.MAX_LENGTH + 1])
        return ok and stored is not None

    async def _new_password_errors(self, password: str, password2: str, email: str, name: str) -> dict[str, str]:
        problem = passwords.problem(password, email, name)
        if problem:
            return {"password": problem}
        if password != password2:
            return {"password2": "The two passwords are not the same."}
        if await asyncio.to_thread(self.breached, password):
            return {"password": "That password has appeared in a data breach, so it is one of the first "
                                "an attacker would try. Choose a different one."}
        return {}

    def _later(self, coro) -> None:
        t = asyncio.ensure_future(coro)
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)

    async def idle(self) -> None:
        """Wait for the mail being sent in the background (tests, shutdown)."""
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)
            await asyncio.sleep(0)       # let finished tasks take themselves off the list

    async def _send(self, to: str, subject: str, text: str) -> None:
        try:
            await asyncio.to_thread(self.mailer.send, to, subject, text)
        except Exception as e:           # the rider sees the same page either way; the operator sees this
            log.error("mail not sent: %s", e)

    # ------------------------------------------------------------ handlers --
    async def home(self, request):
        raise web.HTTPSeeOther("/account" if request[USER] else "/login")

    async def health(self, request):
        return web.json_response({"ok": True, "schema": self.store.version()})

    async def signup_form(self, request):
        token, new = self._csrf(request)
        return self._page(request, pages.signup(token), new_csrf=new)

    async def signup(self, request):
        form = await request.post()
        if not self._csrf_ok(request, form):
            return self._expired_form(request)
        if not await self._allow("ip:" + self._ip(request), *SIGNUPS_PER_IP):
            return self._page(request, pages.message("Too many sign-ups", "Wait an hour before trying again."), 429)
        if str(form.get("website", "")).strip():       # a field people can't see: only a bot fills it in
            raise web.HTTPSeeOther("/signup/sent")

        name, email = clean_name(str(form.get("name", ""))), clean_email(str(form.get("email", "")))
        password, password2 = str(form.get("password", "")), str(form.get("password2", ""))
        errors: dict[str, str] = {}
        if not 2 <= len(name) <= 40:
            errors["name"] = "Enter a name of 2 to 40 characters."
        if not email:
            errors["email"] = "Enter a valid email address."
        if form.get("terms") != "yes":
            errors["terms"] = "You need to agree to the terms to create an account."
        problem = passwords.problem(password, email or "", name)       # the breach check only once the rest is right
        if problem:
            errors["password"] = problem
        elif password != password2:
            errors["password2"] = "The two passwords are not the same."
        elif not errors:
            errors.update(await self._new_password_errors(password, password2, email or "", name))
        if errors:
            values = {"name": name, "email": str(form.get("email", ""))[:254].strip()}
            return self._page(request, pages.signup(str(form.get("csrf", "")), values, errors), 400)

        if await self._allow("mail:" + email, *MAILS_PER_ADDRESS):
            # hashed whether or not the address is new, so the answer takes as long either way
            hashed = await self._hash(password)
            outcome, token = await asyncio.to_thread(self.store.sign_up, email, name, hashed, TERMS_VERSION)
            if token:
                subject, text = pages.verify_email(name, f"{self.cfg.base_url}/verify?token={quote(token)}")
            else:
                subject, text = pages.already_registered(self.cfg.base_url)
            self._later(self._send(email, subject, text))
            log.info("sign-up: %s", outcome)           # never the address
        raise web.HTTPSeeOther("/signup/sent")

    async def signup_sent(self, request):
        return self._page(request, pages.sent())

    async def verify_form(self, request):
        token = request.query.get("token", "")
        if not (0 < len(token) <= 128) or not await asyncio.to_thread(self.store.token_is_live, token):
            return self._page(request, pages.bad_link(), 400)
        csrf, new = self._csrf(request)
        return self._page(request, pages.confirm(csrf, token), new_csrf=new)

    async def verify(self, request):
        form = await request.post()
        if not self._csrf_ok(request, form):
            return self._expired_form(request, "Open the link in your email again.")
        token = str(form.get("token", ""))
        user = await asyncio.to_thread(self.store.verify_email, token) if 0 < len(token) <= 128 else None
        if not user:
            return self._page(request, pages.bad_link(), 400)
        log.info("email confirmed for user %s", user["id"])
        return self._page(request, pages.verified(user["display_name"]))

    # ------------------------------------------------- logging in and out --
    async def login_form(self, request):
        if request[USER]:
            raise web.HTTPSeeOther("/account")
        token, new = self._csrf(request)
        return self._page(request, pages.login(token), new_csrf=new)

    async def login(self, request):
        form = await request.post()
        if not self._csrf_ok(request, form):
            return self._expired_form(request)
        shown, password = str(form.get("email", ""))[:254].strip(), str(form.get("password", ""))
        email = clean_email(shown)
        by_ip, by_account = "login-ip:" + self._ip(request), "login:" + (email or "?")

        def again(text: str, status: int) -> web.Response:
            return self._page(request, pages.login(str(form.get("csrf", "")), shown, {"form": text}), status)

        # the limits don't depend on whether the account exists, so they give nothing away
        if await self._blocked(by_ip, *LOGIN_FAILS_PER_IP) or await self._blocked(by_account, *LOGIN_FAILS_PER_ACCOUNT):
            return again("Too many attempts. Wait 15 minutes and try again.", 429)
        user = await asyncio.to_thread(self.store.user_by_email, email) if email else None
        if not await self._password_ok(user["password_hash"] if user else None, password):
            await self._hit(by_ip)
            await self._hit(by_account)
            return again("Wrong email or password.", 401)
        if not user["email_verified_at"]:
            # only whoever chose the password gets this far, so it tells nobody else anything
            return again("Confirm your email address first: sign up again with the same address to get a new link.", 403)
        await self._clear(by_account)
        if self.hasher.needs_rehash(user["password_hash"]):      # the hashing settings were raised since
            await asyncio.to_thread(self.store.upgrade_hash, user["id"], await self._hash(password))
        # always a new session: a cookie planted before logging in is never adopted
        session = await asyncio.to_thread(self.store.create_session, user["id"], request.headers.get("User-Agent", ""))
        log.info("login: user %s", user["id"])
        resp = web.HTTPSeeOther("/account")
        self._log_in(resp, session)
        resp.del_cookie(CSRF_COOKIE, path="/")
        raise resp

    async def logout(self, request):
        form = await request.post()
        if not request[USER]:
            raise web.HTTPSeeOther("/login")
        if not self._csrf_ok(request, form):
            return self._expired_form(request)
        if request.path == "/logout/everywhere":
            await asyncio.to_thread(self.store.delete_sessions, request[USER]["id"])
        else:
            await asyncio.to_thread(self.store.delete_session, request[SESSION])
        resp = web.HTTPSeeOther("/login")
        self._log_out(resp)
        raise resp

    async def account(self, request):
        if not request[USER]:
            raise web.HTTPSeeOther("/login")
        note = "Your password has been changed. Every other device has been logged out." if "changed" in request.query else ""
        return self._page(request, pages.account(self._csrf(request)[0], request[USER], note))

    # ----------------------------------------------------------- passwords --
    async def password_form(self, request):
        if not request[USER]:
            raise web.HTTPSeeOther("/login")
        return self._page(request, pages.change_password(self._csrf(request)[0]))

    async def password_change(self, request):
        form = await request.post()
        user = request[USER]
        if not user:
            raise web.HTTPSeeOther("/login")
        if not self._csrf_ok(request, form):
            return self._expired_form(request)
        csrf, key = str(form.get("csrf", "")), f"password:{user['id']}"
        current, new, new2 = (str(form.get(k, "")) for k in ("current", "password", "password2"))
        if await self._blocked(key, *LOGIN_FAILS_PER_ACCOUNT):
            return self._page(request, pages.change_password(csrf, {"form": "Too many attempts. Wait 15 minutes and try again."}), 429)
        if not await self._password_ok(user["password_hash"], current):     # a borrowed, logged-in browser isn't enough
            await self._hit(key)
            return self._page(request, pages.change_password(csrf, {"current": "That is not your current password."}), 400)
        errors = await self._new_password_errors(new, new2, user["email"], user["display_name"])
        if not errors and new == current:
            errors["password"] = "Choose a password different from the current one."
        if errors:
            return self._page(request, pages.change_password(csrf, errors), 400)
        session = await asyncio.to_thread(self.store.change_password, user["id"], await self._hash(new),
                                          request.headers.get("User-Agent", ""))
        await self._clear(key)
        self._later(self._send(user["email"], *pages.password_changed(user["display_name"], self.cfg.base_url)))
        log.info("password changed: user %s", user["id"])
        resp = web.HTTPSeeOther("/account?changed")
        self._log_in(resp, session)
        raise resp

    async def forgot_form(self, request):
        token, new = self._csrf(request)
        return self._page(request, pages.forgot(token), new_csrf=new)

    async def forgot(self, request):
        form = await request.post()
        if not self._csrf_ok(request, form):
            return self._expired_form(request)
        if not await self._allow("reset-ip:" + self._ip(request), *RESETS_PER_IP):
            return self._page(request, pages.message("Too many requests", "Wait an hour before trying again."), 429)
        shown = str(form.get("email", ""))[:254].strip()
        email = clean_email(shown)
        if not email:
            return self._page(request, pages.forgot(str(form.get("csrf", "")), shown, {"email": "Enter a valid email address."}), 400)
        if await self._allow("mail:" + email, *MAILS_PER_ADDRESS):
            user = await asyncio.to_thread(self.store.user_by_email, email)
            if user and user["email_verified_at"]:       # anyone else gets no mail, and the same page
                token = await asyncio.to_thread(self.store.start_reset, user["id"])
                link = f"{self.cfg.base_url}/reset?token={quote(token)}"
                self._later(self._send(email, *pages.password_reset(user["display_name"], link)))
                log.info("reset link sent: user %s", user["id"])
        raise web.HTTPSeeOther("/forgot/sent")

    async def forgot_sent(self, request):
        return self._page(request, pages.forgot_sent())

    async def reset_form(self, request):
        token = request.query.get("token", "")
        if not (0 < len(token) <= 128) or not await asyncio.to_thread(self.store.token_user, token, "reset"):
            return self._page(request, pages.bad_link("reset"), 400)
        csrf, new = self._csrf(request)
        return self._page(request, pages.reset(csrf, token), new_csrf=new)

    async def reset(self, request):
        form = await request.post()
        if not self._csrf_ok(request, form):
            return self._expired_form(request, "Open the link in your email again.")
        token = str(form.get("token", ""))
        user = await asyncio.to_thread(self.store.token_user, token, "reset") if 0 < len(token) <= 128 else None
        if not user:
            return self._page(request, pages.bad_link("reset"), 400)
        errors = await self._new_password_errors(str(form.get("password", "")), str(form.get("password2", "")),
                                                 user["email"], user["display_name"])
        if errors:                                    # the link is not used up by a refused password
            return self._page(request, pages.reset(str(form.get("csrf", "")), token, errors), 400)
        user = await asyncio.to_thread(self.store.reset_password, token, await self._hash(str(form.get("password", ""))))
        if not user:
            return self._page(request, pages.bad_link("reset"), 400)
        await self._clear("login:" + user["email"])
        self._later(self._send(user["email"], *pages.password_changed(user["display_name"], self.cfg.base_url)))
        log.info("password reset: user %s", user["id"])
        resp = self._page(request, pages.reset_done())
        self._log_out(resp)                           # this browser's login ended with all the others
        return resp

    async def terms(self, request):
        return self._page(request, pages.legal("Terms"))

    async def privacy(self, request):
        return self._page(request, pages.legal("Privacy policy"))

    async def stylesheet(self, request):
        return web.FileResponse(STATIC / "accounts.css")

    async def script(self, request):
        return web.FileResponse(STATIC / "accounts.js")

    # ----------------------------------------------------------------- app --
    @web.middleware
    async def _harden(self, request, handler):
        request[USER] = request[SESSION] = None
        session = request.cookies.get(self._session_cookie, "")
        if 20 <= len(session) <= 128 and not request.path.startswith("/static/"):
            request[USER] = await asyncio.to_thread(self.store.session_user, session)
            request[SESSION] = session if request[USER] else None
        try:
            resp = await handler(request)
        except web.HTTPException as e:
            if e.status == 404:
                resp = self._page(request, pages.message("Page not found", "There is nothing at this address."), 404)
            elif e.status == 413:
                resp = self._page(request, pages.message("Too much data", "That form was too large."), 413)
            else:
                resp = e
        h = resp.headers
        h["Content-Security-Policy"] = ("default-src 'none'; style-src 'self'; script-src 'self'; img-src 'self'; form-action 'self'; "
                                        "frame-ancestors 'none'; base-uri 'none'")
        h["X-Content-Type-Options"] = "nosniff"
        h["X-Frame-Options"] = "DENY"
        h["Referrer-Policy"] = "no-referrer"          # the confirm page's address holds the link's token
        if not request.path.startswith("/static/"):
            h["Cache-Control"] = "no-store"
        if self.cfg.secure:
            h["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        if isinstance(resp, web.HTTPException):
            raise resp
        return resp

    async def _purge_loop(self) -> None:
        while True:
            try:
                n = await asyncio.to_thread(self.store.purge)
                if n:
                    log.info("forgot %d sign-ups that were never confirmed", n)
            except Exception:
                log.exception("purge failed")
            await asyncio.sleep(PURGE_EVERY_S)

    def app(self) -> web.Application:
        app = web.Application(client_max_size=64 * 1024, middlewares=[self._harden])
        app[ACCOUNTS] = self
        r = app.router
        r.add_get("/", self.home)
        r.add_get("/healthz", self.health)
        r.add_get("/signup", self.signup_form)
        r.add_post("/signup", self.signup)
        r.add_get("/signup/sent", self.signup_sent)
        r.add_get("/verify", self.verify_form)
        r.add_post("/verify", self.verify)
        r.add_get("/login", self.login_form)
        r.add_post("/login", self.login)
        r.add_post("/logout", self.logout)
        r.add_post("/logout/everywhere", self.logout)
        r.add_get("/account", self.account)
        r.add_get("/account/password", self.password_form)
        r.add_post("/account/password", self.password_change)
        r.add_get("/forgot", self.forgot_form)
        r.add_post("/forgot", self.forgot)
        r.add_get("/forgot/sent", self.forgot_sent)
        r.add_get("/reset", self.reset_form)
        r.add_post("/reset", self.reset)
        r.add_get("/terms", self.terms)
        r.add_get("/privacy", self.privacy)
        r.add_get("/static/accounts.css", self.stylesheet)
        r.add_get("/static/accounts.js", self.script)

        async def background(app):
            task = asyncio.ensure_future(self._purge_loop())
            yield
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            await self.idle()
            self.store.close()
        app.cleanup_ctx.append(background)
        return app


def run(host: str = "127.0.0.1", port: int = 8767, behind_proxy: bool = False) -> None:
    import ipaddress
    cfg = Config.from_env(base_url=f"http://127.0.0.1:{port}", behind_proxy=behind_proxy)
    try:
        local = host == "localhost" or ipaddress.ip_address(host).is_loopback
    except ValueError:
        local = False
    cfg.check(public=not local)
    accounts = Accounts(cfg)
    print(f"openride accounts on {host}:{port}  (riders reach it at {cfg.base_url})")
    print(f"  mail goes through {cfg.smtp_host}:{cfg.smtp_port}; the database is schema {accounts.store.version()}")
    web.run_app(accounts.app(), host=host, port=port, print=None)
