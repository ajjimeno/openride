"""Two-step login: codes from an authenticator app (TOTP, RFC 6238) and recovery codes.

The app and the service share a secret; every 30 seconds both derive the same six digits
from it and the time. Nothing else is needed, so this is the standard library only.

A code is accepted for the current 30 seconds and the one either side (clocks drift), and
never twice: the caller keeps the last step used and passes it back in.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
from typing import Optional
from urllib.parse import quote

DIGITS = 6
STEP_S = 30
_RECOVERY_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"      # no 0/o, 1/l/i: they get misread


def new_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode()


def code_at(secret: str, step: int) -> str:
    mac = hmac.new(base64.b32decode(secret), struct.pack(">Q", step), hashlib.sha1).digest()
    at = mac[-1] & 15
    return f"{(struct.unpack('>I', mac[at:at + 4])[0] & 0x7FFFFFFF) % 10 ** DIGITS:0{DIGITS}d}"


def verify(secret: str, code: str, now: float, last_step: int = 0, drift: int = 1) -> Optional[int]:
    """The time step a code belongs to, or None if it is wrong, stale or already used."""
    code = "".join(code.split())
    if len(code) != DIGITS or not code.isdigit() or not code.isascii():
        return None
    current = int(now // STEP_S)
    found = None
    for step in range(current - drift, current + drift + 1):       # every candidate is compared: no early exit
        if hmac.compare_digest(code_at(secret, step), code) and step > last_step:
            found = step
    return found


def uri(secret: str, account: str, issuer: str = "openride") -> str:
    """What an authenticator app reads to add the account."""
    return (f"otpauth://totp/{quote(issuer)}:{quote(account)}?secret={secret}&issuer={quote(issuer)}"
            f"&algorithm=SHA1&digits={DIGITS}&period={STEP_S}")


def grouped(secret: str) -> str:
    """The secret in fours, for typing into an app by hand."""
    return " ".join(secret[i:i + 4] for i in range(0, len(secret), 4))


def new_recovery_codes(n: int = 10) -> list[str]:
    """Single-use codes for when the phone is lost: 12 characters (about 59 bits) each."""
    def one() -> str:
        raw = "".join(secrets.choice(_RECOVERY_ALPHABET) for _ in range(12))
        return f"{raw[:4]}-{raw[4:8]}-{raw[8:]}"
    return [one() for _ in range(n)]


def clean_recovery(code: str) -> str:
    return "".join(ch for ch in code.lower() if ch.isalnum())


def recovery_hash(user_id: int, code: str) -> str:
    return hashlib.sha256(f"recovery:{user_id}:{clean_recovery(code)}".encode()).hexdigest()
