"""Who is asking: a race server's rider identities, pluggable next to the ProfileStore.

A race server never takes a rider id from a request body on trust. Its ``Authenticator``
turns the request's credential into an ``Identity`` (id, display name, verified) or None:

- ``RiderKeyAuth`` (the default, ``simbici race-server --auth rider-key``): the server
  issues a rider id and a random rider key the first time a rider registers
  (``POST /api/riders``) or signs up without one; only the key's sha256 is kept
  (``<data>/rider_keys.json``). simbici keeps the key in ``race_tokens.json`` and sends it
  as ``Authorization: Bearer <key>``. Ids bound to a credential by older servers
  (``<data>/rider_claims.json``) keep working with that credential.
- ``AccountsAuth`` (``--auth accounts --accounts-url URL``, key in the environment
  ``SIMBICI_ACCOUNTS_INTROSPECT_KEY``): the bearer is a simbici accounts app token; the
  server asks the accounts service (``POST /api/introspect``) who it belongs to, caching
  the answer (60 s when valid, 10 s when not). The rider id is the account id
  ``acct-<n>``, and the ProfileStore is keyed by it.

``authenticate(request_or_hello)`` takes an aiohttp request (the ``Authorization`` header)
or a dict (a websocket hello's ``"auth"``) and is a coroutine: the accounts check is a
network call.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from .. import names

log = logging.getLogger(__name__)

ACCOUNT_ID = re.compile(r"^acct-[0-9]{1,18}$")
RIDER_KEY_ID = re.compile(r"^rk-[0-9a-f]{12}$")
BEARER = re.compile(r"^[A-Za-z0-9_.~+/=-]{16,256}$")
MAX_KEYS = 500_000
INTROSPECT_HEADER = "X-Simbici-Introspect-Key"


class AuthUnavailable(Exception):
    """The identity service could not be asked (the caller answers 503)."""


@dataclass(frozen=True)
class Identity:
    id: str              # the rider id in races (profiles.PROFILE_ID)
    name: str            # a display name ("" when the method has none)
    verified: bool = False   # the accounts service has confirmed the rider's email


def bearer(request_or_hello: Any) -> str:
    """The credential a request carries ("" when none, or not credential-shaped)."""
    if isinstance(request_or_hello, dict):
        tok = str(request_or_hello.get("auth") or "")
    else:
        h = getattr(request_or_hello, "headers", {}).get("Authorization", "")
        scheme, _, tok = str(h).partition(" ")
        if scheme.lower() != "bearer":
            tok = ""
    tok = tok.strip()
    return tok if BEARER.match(tok) else ""


def _sha(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


class RiderKeyAuth:
    """Server-issued rider keys (see the module docstring)."""

    kind = "rider-key"

    def __init__(self, data_dir: Path, clock=time.time):
        self.dir = Path(data_dir)
        self.path = self.dir / "rider_keys.json"
        self.claims_path = self.dir / "rider_claims.json"
        self.clock = clock
        self._keys: Optional[dict] = None       # sha256(key) -> {"id", "at"}
        self._claims: Optional[dict] = None     # legacy: rider id -> sha256(credential)

    def _load(self) -> dict:
        if self._keys is None:
            try:
                d = json.loads(self.path.read_text(encoding="utf-8"))
                self._keys = {k: v for k, v in d.items() if isinstance(v, dict) and isinstance(v.get("id"), str)} \
                    if isinstance(d, dict) else {}
            except (OSError, ValueError):
                self._keys = {}
        return self._keys

    def _claimed(self) -> dict:
        if self._claims is None:
            try:
                d = json.loads(self.claims_path.read_text(encoding="utf-8"))
                self._claims = {k: v for k, v in d.items() if isinstance(v, str)} if isinstance(d, dict) else {}
            except (OSError, ValueError):
                self._claims = {}
        return self._claims

    def _save(self) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".part")
        tmp.write_text(json.dumps(self._keys), encoding="utf-8")
        os.replace(tmp, self.path)

    def register(self) -> tuple[Identity, str]:
        """A new rider: (identity, key). The key is shown once; only its hash is kept."""
        keys = self._load()
        if len(keys) >= MAX_KEYS:
            raise OverflowError("too many riders")
        key = "rk_" + secrets.token_urlsafe(32)
        rid = "rk-" + secrets.token_hex(6)
        keys[_sha(key)] = {"id": rid, "at": round(self.clock(), 1)}
        self._save()
        return Identity(rid, "", False), key

    def lookup(self, token: str) -> Optional[Identity]:
        if not token:
            return None
        got = self._load().get(_sha(token))
        return Identity(got["id"], "", False) if got else None

    def legacy(self, rid: str, credential: Any) -> Optional[Identity]:
        """An id an older server bound to this credential (rider_claims.json)."""
        have = self._claimed().get(str(rid or ""))
        cred = str(credential or "")
        if have and cred and hmac.compare_digest(have, _sha(cred)):
            return Identity(str(rid), "", False)
        return None

    async def authenticate(self, request_or_hello: Any, fresh: bool = False) -> Optional[Identity]:
        return self.lookup(bearer(request_or_hello))

    async def close(self) -> None:
        pass


class AccountsAuth:
    """simbici accounts app tokens, checked with the accounts service's introspection."""

    kind = "accounts"
    OK_TTL_S = 30.0                # a disabled account is refused by new requests this soon ...
                                   # ... and at once on a hello or at the gun (fresh=True)
    BAD_TTL_S = 10.0
    MAX_CACHE = 50_000

    def __init__(self, url: str, introspect_key: str, clock=time.monotonic, session=None):
        if not url:
            raise ValueError("accounts auth needs --accounts-url")
        if not introspect_key:
            raise ValueError("accounts auth needs SIMBICI_ACCOUNTS_INTROSPECT_KEY")
        self.url = url.rstrip("/")
        self.key = introspect_key
        self.clock = clock
        self._http = session
        self._cache: dict = {}         # sha256(token) -> (expires, Identity | None)

    async def _ask(self, token: str) -> Optional[Identity]:
        import aiohttp
        if self._http is None or self._http.closed:
            self._http = aiohttp.ClientSession()
        try:
            async with self._http.post(self.url + "/api/introspect", json={"token": token},
                                       headers={names.wire(INTROSPECT_HEADER): self.key},
                                       timeout=aiohttp.ClientTimeout(total=10)) as r:
                if r.status != 200:
                    raise AuthUnavailable(f"the accounts service answered {r.status}")
                d = await r.json(content_type=None)
        except AuthUnavailable:
            raise
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError, ValueError) as e:
            raise AuthUnavailable(f"couldn't reach the accounts service: {e or type(e).__name__}") from None
        if not isinstance(d, dict) or d.get("active") is not True:
            return None
        aid, name = str(d.get("id") or ""), " ".join(str(d.get("name") or "").split())[:24]
        if not ACCOUNT_ID.match(aid):
            return None
        return Identity(aid, name, bool(d.get("verified")))

    async def authenticate(self, request_or_hello: Any, fresh: bool = False) -> Optional[Identity]:
        """``fresh``: ask the accounts service even when a good answer is cached (a disabled
        account answers inactive), for a race hello and at the start of a race."""
        token = bearer(request_or_hello)
        if not token:
            return None
        h, now = _sha(token), self.clock()
        got = self._cache.get(h)
        if got is not None and got[0] > now and not (fresh and got[1] is not None):
            return got[1]
        ident = await self._ask(token)        # AuthUnavailable is not cached
        if len(self._cache) >= self.MAX_CACHE:
            for k in [k for k, v in self._cache.items() if v[0] <= now] or list(self._cache)[: self.MAX_CACHE // 2]:
                del self._cache[k]
        self._cache[h] = (now + (self.OK_TTL_S if ident else self.BAD_TTL_S), ident)
        return ident

    async def close(self) -> None:
        if self._http is not None:
            await self._http.close()
            self._http = None


def make_authenticator(kind: str, data_dir: Path, accounts_url: str = "", introspect_key: str = ""):
    """``simbici race-server --auth``: "rider-key" (default) or "accounts"."""
    if kind in ("", "rider-key"):
        return RiderKeyAuth(data_dir)
    if kind == "accounts":
        return AccountsAuth(accounts_url, introspect_key)
    raise ValueError(f"--auth: rider-key or accounts, not {kind!r}")
