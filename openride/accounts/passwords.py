"""Password rules and hashing.

The rules follow NIST SP 800-63B-4 and the OWASP guidance: length is what counts, so a
password needs 15 characters (NIST's minimum when the password is the only thing asked
for) and may have up to 128, with no "one capital, one symbol" rules and no forced
changes; anything a guesser would try first is refused (a known breached password, the
rider's own email or name, one character repeated, a keyboard run).

Hashes are Argon2id (the ``argon2-cffi`` package, from the ``server`` extra). The whole
password is hashed, nothing is cut off. The one thing done to it first is Unicode
normalisation (NFC), so "é" typed as one key on a phone and as two on a laptop is the
same password.
"""
from __future__ import annotations

import hashlib
import logging
import unicodedata
import urllib.request
from typing import Optional

log = logging.getLogger("openride.accounts")

MIN_LENGTH = 15             # NIST SP 800-63B-4, sec. 3.1.1.2: single-factor passwords
MAX_LENGTH = 128            # long passphrases are fine; this only bounds the hashing work
PWNED_RANGE = "https://api.pwnedpasswords.com/range/"
USER_AGENT = "openride-accounts/0.1 (password breach check)"

# What a guesser tries first at this length. The breach check below covers far more;
# this list still works with that check turned off or unreachable.
_COMMON = {
    "passwordpassword", "password123456789", "passwordpassword1", "mypasswordispassword", "thisismypassword",
    "pleaseletmeinnow", "iloveyouforever1", "welcometoopenride", "qwertyqwertyqwerty", "administrator123", "password1234", "password12345", "password123456", "passw0rd1234", "mypassword123",
    "qwertyuiop12", "qwertyuiop123", "qwertyuiopas", "qwertyuiopasdf", "qwerty123456", "1q2w3e4r5t6y",
    "1qaz2wsx3edc", "zaq12wsxcde3", "qazwsxedcrfv", "asdfghjkl123", "asdfghjklzxc", "iloveyou1234",
    "iloveyouiloveyou", "letmein12345", "letmeinplease", "welcome12345", "welcome123456", "administrator",
    "administrator1", "changeme1234", "changemeplease", "trustno1trustno1", "correcthorsebatterystaple",
    "abcdefghijkl", "abcdefghijklm", "abcdefgh1234", "abcd1234abcd", "abc123abc123", "monkey123456",
    "dragon123456", "football1234", "baseball1234", "superman1234", "sunshine1234", "princess1234",
    "openrideopenride", "openride1234", "cycling12345", "ilovecycling",
}
_RUNS = ("01234567890123456789", "98765432109876543210", "abcdefghijklmnopqrstuvwxyz", "zyxwvutsrqponmlkjihgfedcba",
         "qwertyuiopasdfghjklzxcvbnm", "qwertyuiop", "asdfghjkl", "zxcvbnm")


def normalize(password: str) -> str:
    """The form a password is checked and hashed in (NFC). Each code point counts as one character."""
    return unicodedata.normalize("NFC", password)


def problem(password: str, email: str = "", name: str = "") -> Optional[str]:
    """Why a password is not acceptable, in words for the rider, or None when it is fine.
    (The breach check is separate: see ``breached``.)"""
    password = normalize(password)
    if len(password) < MIN_LENGTH:
        return f"Use at least {MIN_LENGTH} characters. A few unrelated words make a good password."
    if len(password) > MAX_LENGTH:
        return f"Use at most {MAX_LENGTH} characters."
    low = password.casefold()
    if len(set(low)) < 5:
        return "That password repeats the same few characters. Choose something harder to guess."
    if low in _COMMON or any(low in run * 3 for run in _RUNS):
        return "That password is one of the first anyone would guess. Choose a different one."
    # a short pattern repeated: "abcabcabcabc"
    if any(low == (low[:n] * (len(low) // n + 1))[:len(low)] for n in range(1, len(low) // 3 + 1)):
        return "That password is a short pattern repeated. Choose something harder to guess."
    local = email.casefold().split("@")[0]
    for own, what in ((email.casefold(), "your email address"), (local, "your email address"), (name.casefold().strip(), "your name")):
        if len(own) >= 4 and own in low and len(own) * 2 >= len(low):       # mostly made of it
            return f"That password is too close to {what}. Choose a different one."
    return None


def _pwned_range(prefix: str) -> str:
    req = urllib.request.Request(PWNED_RANGE + prefix, headers={"User-Agent": USER_AGENT, "Add-Padding": "true"})
    with urllib.request.urlopen(req, timeout=4) as r:
        return r.read().decode("ascii", errors="replace")


def breached(password: str) -> bool:
    """Whether the password appears in a known data breach (Have I Been Pwned).

    Only the first five characters of the password's SHA-1 are sent, so the service never
    learns the password. If it can't be reached the answer is False: sign-up must not
    depend on someone else's server being up.
    """
    digest = hashlib.sha1(normalize(password).encode()).hexdigest().upper()
    try:
        body = _pwned_range(digest[:5])
    except Exception as e:
        log.info("breach check unavailable: %s", e)
        return False
    for line in body.splitlines():
        suffix, _, count = line.strip().partition(":")
        if suffix == digest[5:]:
            return count.strip() not in ("", "0")      # padding rows have a count of 0
    return False


class Unavailable(RuntimeError):
    pass


class Hasher:
    """Argon2id. ``hash`` and ``verify`` take tens of milliseconds on purpose: call them
    from a worker thread."""

    def __init__(self, **params):
        try:
            import argon2
        except ImportError:
            raise Unavailable('the accounts service needs argon2-cffi: pip install "openride[server]"') from None
        self._argon2 = argon2
        self._ph = argon2.PasswordHasher(**params)      # the library's defaults follow RFC 9106

    def hash(self, password: str) -> str:
        return self._ph.hash(normalize(password))

    def verify(self, stored: str, password: str) -> bool:
        try:
            return self._ph.verify(stored, normalize(password))
        except (self._argon2.exceptions.VerificationError, self._argon2.exceptions.InvalidHashError):
            return False

    def needs_rehash(self, stored: str) -> bool:
        return self._ph.check_needs_rehash(stored)
