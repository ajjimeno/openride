"""Signing in with an account the rider already has: Google or Microsoft (OpenID Connect).

The rider is sent to the provider, logs in there, and comes back with a one-time code that
this service exchanges, server to server, for an ID token saying who they are. openride
never sees their Google or Microsoft password.

What is checked: the ``state`` that came back is the one this browser was given; the code is
bound to a secret only this service holds (PKCE); and the ID token was issued by the
provider, for this application, just now, for this very request (``nonce``). The token's
signature is not checked separately: it is read straight from the provider's token endpoint
over TLS, which OpenID Connect Core (3.1.3.7) accepts in place of signature validation.

A provider's word about an email address is only taken when it says it has verified it.
Google does. Microsoft's ``email`` claim is not a verified address, so an account created
through Microsoft still confirms its address through openride's own emailed link.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import secrets
from dataclasses import dataclass, field
from typing import Optional
from urllib.parse import urlencode


class ProviderError(RuntimeError):
    """Signing in through the provider did not work; the message is safe to show the rider."""


@dataclass
class Identity:
    subject: str            # the provider's permanent id for the person: never their email
    email: str
    name: str
    email_verified: bool
    auth_time: Optional[float] = None     # when the person last signed in at the provider, if it says


def pkce() -> tuple[str, str]:
    """A verifier (kept here) and its challenge (sent to the provider)."""
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def _payload(id_token: str) -> dict:
    try:
        part = id_token.split(".")[1]
        data = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    except (IndexError, ValueError, AttributeError):
        raise ProviderError("the sign-in answer could not be read") from None
    if not isinstance(data, dict):
        raise ProviderError("the sign-in answer could not be read")
    return data


@dataclass
class Provider:
    key: str                # in addresses and the database: "google"
    name: str               # for people: "Google"
    client_id: str
    client_secret: str = field(repr=False)
    authorize_url: str = ""
    token_url: str = ""
    issuers: tuple = ()
    trust_email: bool = False     # whether its "this address is verified" can be relied on
    scope: str = "openid email profile"
    timeout_s: float = 15.0       # for the server-to-server exchange of the code

    def authorize(self, redirect_uri: str, state: str, nonce: str, challenge: str, fresh: bool = False) -> str:
        """Where to send the rider. ``fresh`` asks the provider to have them sign in again
        rather than reuse a login it remembers, and to say when that was (``auth_time``)."""
        q = {"client_id": self.client_id, "redirect_uri": redirect_uri, "response_type": "code", "scope": self.scope,
             "state": state, "nonce": nonce, "code_challenge": challenge, "code_challenge_method": "S256",
             "prompt": "select_account"}
        if fresh:
            q.update(prompt="login", max_age="0")
        return self.authorize_url + "?" + urlencode(q)

    async def _fetch_tokens(self, code: str, verifier: str, redirect_uri: str) -> dict:
        import aiohttp
        form = {"grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri,
                "client_id": self.client_id, "client_secret": self.client_secret, "code_verifier": verifier}
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=self.timeout_s)) as http:
                async with http.post(self.token_url, data=form) as r:
                    body = await r.json(content_type=None)
                    if r.status != 200 or not isinstance(body, dict):
                        raise ProviderError(f"{self.name} did not accept the sign-in")
                    return body
        # asyncio.TimeoutError is what aiohttp raises; before Python 3.11 it is not the builtin TimeoutError
        except (aiohttp.ClientError, ValueError, asyncio.TimeoutError, TimeoutError) as e:
            raise ProviderError(f"{self.name} could not be reached") from e

    def identity(self, id_token: str, nonce: str, now: float) -> Identity:
        """Who an ID token is about, once it is shown to be meant for this request."""
        c = _payload(id_token)
        aud = c.get("aud")
        if c.get("iss") not in self.issuers:
            raise ProviderError(f"that answer did not come from {self.name}")
        if not (aud == self.client_id or (isinstance(aud, list) and self.client_id in aud and c.get("azp") == self.client_id)):
            raise ProviderError("that sign-in was meant for another application")
        if not isinstance(c.get("exp"), (int, float)) or c["exp"] < now - 60:
            raise ProviderError("that sign-in has expired: try again")
        if not nonce or not secrets.compare_digest(str(c.get("nonce", "")), nonce):
            raise ProviderError("that sign-in does not belong to this request: try again")
        subject, email = c.get("sub"), c.get("email")
        if not isinstance(subject, str) or not subject or len(subject) > 255:
            raise ProviderError(f"{self.name} did not say who you are")
        if not isinstance(email, str) or not email:
            raise ProviderError(f"{self.name} did not share an email address: allow it and try again")
        verified = self.trust_email and c.get("email_verified") is True
        if self.trust_email and not verified:
            raise ProviderError(f"{self.name} has not confirmed that email address yet")
        at = c.get("auth_time")
        at = float(at) if isinstance(at, (int, float)) and not isinstance(at, bool) else None
        return Identity(subject, email, c.get("name") if isinstance(c.get("name"), str) else "", verified, at)

    async def identify(self, code: str, verifier: str, redirect_uri: str, nonce: str, now: float) -> Identity:
        tokens = await self._fetch_tokens(code, verifier, redirect_uri)
        if not isinstance(tokens.get("id_token"), str):
            raise ProviderError(f"{self.name} did not say who you are")
        return self.identity(tokens["id_token"], nonce, now)


# Personal Microsoft accounts (Outlook.com, Hotmail, Live) all belong to this one tenant.
_MICROSOFT_CONSUMERS = "9188040d-6c67-4c5b-b112-36a304b66dad"


def google(client_id: str, client_secret: str) -> Provider:
    return Provider("google", "Google", client_id, client_secret,
                    authorize_url="https://accounts.google.com/o/oauth2/v2/auth",
                    token_url="https://oauth2.googleapis.com/token",
                    issuers=("https://accounts.google.com", "accounts.google.com"), trust_email=True)


def microsoft(client_id: str, client_secret: str) -> Provider:
    return Provider("microsoft", "Microsoft", client_id, client_secret,
                    authorize_url="https://login.microsoftonline.com/consumers/oauth2/v2.0/authorize",
                    token_url="https://login.microsoftonline.com/consumers/oauth2/v2.0/token",
                    issuers=(f"https://login.microsoftonline.com/{_MICROSOFT_CONSUMERS}/v2.0",), trust_email=False)


def configured(google_id: str = "", google_secret: str = "", microsoft_id: str = "", microsoft_secret: str = "") -> dict:
    """The providers that have been set up, by key. One with only half its settings is left out."""
    out: dict[str, Provider] = {}
    if google_id and google_secret:
        out["google"] = google(google_id, google_secret)
    if microsoft_id and microsoft_secret:
        out["microsoft"] = microsoft(microsoft_id, microsoft_secret)
    return out
