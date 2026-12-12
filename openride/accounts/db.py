"""The accounts database: SQLite, with numbered migrations.

One connection, used from worker threads behind a lock (the web handlers call the store
through ``asyncio.to_thread``). The schema version is SQLite's ``user_version``; a
migration is a script that takes the database from one version to the next, and they are
only ever added, never edited.

Secrets are never stored as they are: passwords are Argon2id hashes and the tokens sent
by email are kept as SHA-256 digests, so a copy of the database opens no account.
"""
from __future__ import annotations

import hashlib
import secrets
import sqlite3
import threading
import time
from pathlib import Path
from typing import Callable, Optional

MIGRATIONS = [
    # 1: accounts and the single-use links sent by email
    """
    CREATE TABLE users (
        id                INTEGER PRIMARY KEY,
        email             TEXT NOT NULL UNIQUE,      -- normalised: see app.clean_email
        display_name      TEXT NOT NULL,
        password_hash     TEXT NOT NULL,
        created_at        INTEGER NOT NULL,
        email_verified_at INTEGER,                   -- NULL until the emailed link is confirmed
        terms_version     TEXT NOT NULL,
        terms_accepted_at INTEGER NOT NULL
    );
    CREATE TABLE email_tokens (
        id         INTEGER PRIMARY KEY,
        user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        purpose    TEXT NOT NULL,                    -- 'verify' (and 'reset' from schema 2)
        token_hash TEXT NOT NULL UNIQUE,
        created_at INTEGER NOT NULL,
        expires_at INTEGER NOT NULL,
        used_at    INTEGER
    );
    CREATE INDEX email_tokens_user ON email_tokens(user_id, purpose);
    """,
    # 2: logging in. A session is one browser's login; email_tokens.purpose gains 'reset'.
    """
    CREATE TABLE sessions (
        id           INTEGER PRIMARY KEY,
        user_id      INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        token_hash   TEXT NOT NULL UNIQUE,
        created_at   INTEGER NOT NULL,
        last_seen_at INTEGER NOT NULL,
        expires_at   INTEGER NOT NULL,
        user_agent   TEXT NOT NULL DEFAULT ''
    );
    CREATE INDEX sessions_user ON sessions(user_id);
    ALTER TABLE users ADD COLUMN password_changed_at INTEGER;
    """,
    # 3: the counters that slow down guessing, kept here so a restart doesn't reset them.
    #    key_hash is a SHA-256: no address or email is written down for this.
    """
    CREATE TABLE attempts (
        key_hash TEXT NOT NULL,
        at       INTEGER NOT NULL
    );
    CREATE INDEX attempts_key ON attempts(key_hash, at);
    """,
]

VERIFY_TTL_S = 3600            # an emailed confirmation link works for an hour
RESET_TTL_S = 1800             # a password-reset link for half an hour
SESSION_TTL_S = 30 * 86400     # a login lasts a month at most...
SESSION_IDLE_S = 14 * 86400    # ...and ends after two weeks without a visit
SESSION_TOUCH_S = 300          # how often a visit is written down
ATTEMPTS_KEEP_S = 3600         # the longest window any limit looks back over
UNVERIFIED_TTL_S = 86400       # a sign-up that is never confirmed is forgotten after a day


class SchemaError(RuntimeError):
    pass


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class Store:
    def __init__(self, path: Path | str, now: Callable[[], float] = time.time):
        self.now = now
        self._lock = threading.Lock()
        memory = str(path) == ":memory:"
        if not memory:
            p = Path(path)
            p.parent.mkdir(parents=True, exist_ok=True)
            if not p.exists():
                p.touch(mode=0o600)       # personal data: readable by the service's user only
        self.db = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys = ON")
        self.db.execute("PRAGMA busy_timeout = 5000")
        if not memory:
            self.db.execute("PRAGMA journal_mode = WAL")
        self.migrate()

    # -------------------------------------------------------------- schema --
    def version(self) -> int:
        return self.db.execute("PRAGMA user_version").fetchone()[0]

    def migrate(self) -> int:
        """Bring the schema up to date. Returns how many migrations ran."""
        with self._lock:
            v = self.version()
            if v > len(MIGRATIONS):
                raise SchemaError(f"the database is at schema {v}, newer than this openride ({len(MIGRATIONS)}): "
                                  "update openride before starting the accounts service")
            ran = 0
            for n in range(v, len(MIGRATIONS)):
                # each migration and its version bump land together or not at all
                try:
                    self.db.executescript(f"BEGIN;\n{MIGRATIONS[n]}\nPRAGMA user_version = {n + 1};\nCOMMIT;")
                except sqlite3.Error:
                    if self.db.in_transaction:
                        self.db.execute("ROLLBACK")
                    raise
                ran += 1
            return ran

    def close(self) -> None:
        with self._lock:
            self.db.close()

    # --------------------------------------------------------------- users --
    def user_by_email(self, email: str) -> Optional[sqlite3.Row]:
        with self._lock:
            return self.db.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()

    def sign_up(self, email: str, display_name: str, password_hash: str, terms_version: str) -> tuple[str, Optional[str]]:
        """Record a sign-up. Returns ``(outcome, token)``:

        - ``("new", token)``: a new, unverified account; ``token`` goes in the emailed link.
        - ``("again", token)``: the address had signed up but never confirmed. The newest
          sign-up replaces the earlier one (name, password) and its links stop working, so
          whoever signed up first with someone else's address gains nothing.
        - ``("exists", None)``: a confirmed account already has this address; it is not touched.
        """
        now = int(self.now())
        with self._lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                row = self.db.execute("SELECT id, email_verified_at FROM users WHERE email = ?", (email,)).fetchone()
                if row and row["email_verified_at"]:
                    self.db.execute("COMMIT")
                    return "exists", None
                if row:
                    uid, outcome = row["id"], "again"
                    self.db.execute("UPDATE users SET display_name = ?, password_hash = ?, created_at = ?, "
                                    "terms_version = ?, terms_accepted_at = ? WHERE id = ?",
                                    (display_name, password_hash, now, terms_version, now, uid))
                    self.db.execute("DELETE FROM email_tokens WHERE user_id = ? AND purpose = 'verify'", (uid,))
                else:
                    outcome = "new"
                    uid = self.db.execute(
                        "INSERT INTO users (email, display_name, password_hash, created_at, terms_version, terms_accepted_at) "
                        "VALUES (?, ?, ?, ?, ?, ?)", (email, display_name, password_hash, now, terms_version, now)).lastrowid
                token = self._new_token(uid, "verify", VERIFY_TTL_S, now)
                self.db.execute("COMMIT")
                return outcome, token
            except BaseException:
                self.db.execute("ROLLBACK")
                raise

    def _new_token(self, uid: int, purpose: str, ttl: int, now: int) -> str:
        """A fresh emailed-link token (inside the caller's transaction). Only its hash is kept."""
        token = secrets.token_urlsafe(32)
        self.db.execute("INSERT INTO email_tokens (user_id, purpose, token_hash, created_at, expires_at) "
                        "VALUES (?, ?, ?, ?, ?)", (uid, purpose, token_hash(token), now, now + ttl))
        return token

    def token_user(self, token: str, purpose: str) -> Optional[sqlite3.Row]:
        """Whose link this is, if it would still work (it is not used up by asking). A link
        made for one purpose never works for another."""
        with self._lock:
            return self.db.execute(
                "SELECT u.* FROM email_tokens t JOIN users u ON u.id = t.user_id WHERE t.token_hash = ? AND t.purpose = ? "
                "AND t.used_at IS NULL AND t.expires_at > ?", (token_hash(token), purpose, int(self.now()))).fetchone()

    def token_is_live(self, token: str, purpose: str = "verify") -> bool:
        return self.token_user(token, purpose) is not None

    def verify_email(self, token: str) -> Optional[sqlite3.Row]:
        """Confirm the address behind an emailed link. The link works once; returns the user,
        or None when the link is unknown, used or expired."""
        now = int(self.now())
        with self._lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                cur = self.db.execute("UPDATE email_tokens SET used_at = ? WHERE token_hash = ? AND purpose = 'verify' "
                                      "AND used_at IS NULL AND expires_at > ?", (now, token_hash(token), now))
                if cur.rowcount != 1:
                    self.db.execute("COMMIT")
                    return None
                uid = self.db.execute("SELECT user_id FROM email_tokens WHERE token_hash = ?", (token_hash(token),)).fetchone()[0]
                self.db.execute("UPDATE users SET email_verified_at = COALESCE(email_verified_at, ?) WHERE id = ?", (now, uid))
                user = self.db.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
                self.db.execute("COMMIT")
                return user
            except BaseException:
                self.db.execute("ROLLBACK")
                raise

    # ------------------------------------------------------------ sessions --
    def create_session(self, user_id: int, user_agent: str = "") -> str:
        """Log a browser in. Returns the token for its cookie; only the hash is kept."""
        now, token = int(self.now()), secrets.token_urlsafe(32)
        with self._lock:
            self.db.execute("INSERT INTO sessions (user_id, token_hash, created_at, last_seen_at, expires_at, user_agent) "
                            "VALUES (?, ?, ?, ?, ?, ?)", (user_id, token_hash(token), now, now, now + SESSION_TTL_S, user_agent[:200]))
        return token

    def session_user(self, token: str) -> Optional[sqlite3.Row]:
        """The user a session cookie belongs to, or None if the login has ended."""
        now, h = int(self.now()), token_hash(token)
        with self._lock:
            row = self.db.execute(
                "SELECT u.*, s.last_seen_at AS session_seen FROM sessions s JOIN users u ON u.id = s.user_id "
                "WHERE s.token_hash = ? AND s.expires_at > ? AND s.last_seen_at > ?", (h, now, now - SESSION_IDLE_S)).fetchone()
            if row and now - row["session_seen"] >= SESSION_TOUCH_S:
                self.db.execute("UPDATE sessions SET last_seen_at = ? WHERE token_hash = ?", (now, h))
        return row

    def delete_session(self, token: str) -> None:
        with self._lock:
            self.db.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash(token),))

    def delete_sessions(self, user_id: int) -> int:
        """Log the user out everywhere."""
        with self._lock:
            return self.db.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,)).rowcount

    # ----------------------------------------------------------- passwords --
    def upgrade_hash(self, user_id: int, password_hash: str) -> None:
        """Store the same password hashed with newer settings (nothing else changes)."""
        with self._lock:
            self.db.execute("UPDATE users SET password_hash = ? WHERE id = ?", (password_hash, user_id))

    def change_password(self, user_id: int, password_hash: str, user_agent: str = "") -> str:
        """Set a new password. Every login of the account ends, reset links stop working, and
        the browser that made the change gets a new session: its token is returned."""
        now, token = int(self.now()), secrets.token_urlsafe(32)
        with self._lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                self.db.execute("UPDATE users SET password_hash = ?, password_changed_at = ? WHERE id = ?",
                                (password_hash, now, user_id))
                self.db.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
                self.db.execute("DELETE FROM email_tokens WHERE user_id = ? AND purpose = 'reset'", (user_id,))
                self.db.execute("INSERT INTO sessions (user_id, token_hash, created_at, last_seen_at, expires_at, user_agent) "
                                "VALUES (?, ?, ?, ?, ?, ?)", (user_id, token_hash(token), now, now, now + SESSION_TTL_S, user_agent[:200]))
                self.db.execute("COMMIT")
            except BaseException:
                self.db.execute("ROLLBACK")
                raise
        return token

    def start_reset(self, user_id: int) -> str:
        """A password-reset link for the user. Asking again makes the earlier link useless."""
        now = int(self.now())
        with self._lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                self.db.execute("DELETE FROM email_tokens WHERE user_id = ? AND purpose = 'reset'", (user_id,))
                token = self._new_token(user_id, "reset", RESET_TTL_S, now)
                self.db.execute("COMMIT")
            except BaseException:
                self.db.execute("ROLLBACK")
                raise
        return token

    def reset_password(self, token: str, password_hash: str) -> Optional[sqlite3.Row]:
        """Use a reset link: set the password and end every login of the account. The link
        works once; returns the user, or None when it is unknown, used or expired."""
        now, h = int(self.now()), token_hash(token)
        with self._lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                cur = self.db.execute("UPDATE email_tokens SET used_at = ? WHERE token_hash = ? AND purpose = 'reset' "
                                      "AND used_at IS NULL AND expires_at > ?", (now, h, now))
                if cur.rowcount != 1:
                    self.db.execute("COMMIT")
                    return None
                uid = self.db.execute("SELECT user_id FROM email_tokens WHERE token_hash = ?", (h,)).fetchone()[0]
                self.db.execute("UPDATE users SET password_hash = ?, password_changed_at = ? WHERE id = ?", (password_hash, now, uid))
                self.db.execute("DELETE FROM sessions WHERE user_id = ?", (uid,))
                user = self.db.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
                self.db.execute("COMMIT")
                return user
            except BaseException:
                self.db.execute("ROLLBACK")
                raise

    # ------------------------------------------------------------ attempts --
    # What the limits count: wrong passwords, sign-ups, emails sent. See app.Limiter.
    def attempts(self, key: str, window: float) -> int:
        with self._lock:
            return self.db.execute("SELECT COUNT(*) FROM attempts WHERE key_hash = ? AND at > ?",
                                   (token_hash(key), int(self.now() - window))).fetchone()[0]

    def add_attempt(self, key: str, limit: Optional[int] = None, window: float = 0) -> bool:
        """Count one more. With a limit, only if it isn't reached yet (checked and counted in
        one step, so two requests at once can't both slip under it). Returns whether it counted."""
        now, h = int(self.now()), token_hash(key)
        with self._lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                ok = limit is None or self.db.execute("SELECT COUNT(*) FROM attempts WHERE key_hash = ? AND at > ?",
                                                      (h, int(now - window))).fetchone()[0] < limit
                if ok:
                    self.db.execute("INSERT INTO attempts (key_hash, at) VALUES (?, ?)", (h, now))
                self.db.execute("COMMIT")
                return ok
            except BaseException:
                self.db.execute("ROLLBACK")
                raise

    def clear_attempts(self, key: str) -> None:
        with self._lock:
            self.db.execute("DELETE FROM attempts WHERE key_hash = ?", (token_hash(key),))

    def purge(self) -> int:
        """Forget sign-ups that were never confirmed, and links and logins that have ended."""
        now = int(self.now())
        with self._lock:
            n = self.db.execute("DELETE FROM users WHERE email_verified_at IS NULL AND created_at < ?",
                                (now - UNVERIFIED_TTL_S,)).rowcount
            self.db.execute("DELETE FROM email_tokens WHERE expires_at < ? OR used_at IS NOT NULL", (now,))
            self.db.execute("DELETE FROM sessions WHERE expires_at < ? OR last_seen_at < ?", (now, now - SESSION_IDLE_S))
            self.db.execute("DELETE FROM attempts WHERE at < ?", (now - ATTEMPTS_KEEP_S,))
        return n
