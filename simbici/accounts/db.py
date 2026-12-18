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
import json
import re
import secrets
import sqlite3
import threading
import time
from pathlib import Path
from typing import Callable, Optional

from . import activities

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
    # 4: two-step login, the security log, known devices, and signing in through a provider.
    #    A user whose password_hash is '' has no password (they sign in through a provider).
    """
    ALTER TABLE users ADD COLUMN totp_secret TEXT;
    ALTER TABLE users ADD COLUMN totp_enabled_at INTEGER;
    ALTER TABLE users ADD COLUMN totp_last_step INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE users ADD COLUMN must_change_password INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE sessions ADD COLUMN ip TEXT NOT NULL DEFAULT '';
    CREATE TABLE recovery_codes (
        id        INTEGER PRIMARY KEY,
        user_id   INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        code_hash TEXT NOT NULL UNIQUE,
        used_at   INTEGER
    );
    CREATE TABLE events (
        id         INTEGER PRIMARY KEY,
        user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        at         INTEGER NOT NULL,
        kind       TEXT NOT NULL,
        ip         TEXT NOT NULL DEFAULT '',
        user_agent TEXT NOT NULL DEFAULT '',
        detail     TEXT NOT NULL DEFAULT ''
    );
    CREATE INDEX events_user ON events(user_id, at);
    CREATE TABLE devices (
        user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        device_hash TEXT NOT NULL,
        first_seen  INTEGER NOT NULL,
        PRIMARY KEY (user_id, device_hash)
    );
    CREATE TABLE identities (
        id         INTEGER PRIMARY KEY,
        user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        provider   TEXT NOT NULL,
        subject    TEXT NOT NULL,                    -- the provider's permanent id for the person
        email      TEXT NOT NULL DEFAULT '',
        created_at INTEGER NOT NULL,
        UNIQUE (provider, subject)
    );
    CREATE INDEX identities_user ON identities(user_id);
    CREATE TABLE oauth_states (
        state_hash TEXT PRIMARY KEY,
        provider   TEXT NOT NULL,
        nonce      TEXT NOT NULL,
        verifier   TEXT NOT NULL,
        user_id    INTEGER REFERENCES users(id) ON DELETE CASCADE,   -- set when connecting to an account
        expires_at INTEGER NOT NULL
    );
    """,
    # 5: an account with no password proves it is still its owner by signing in again at its
    #    provider. oauth_states.purpose is 'reauth' for such a trip; sessions.reauth_at is when
    #    that login last did so (used up by the change it allows).
    """
    ALTER TABLE oauth_states ADD COLUMN purpose TEXT NOT NULL DEFAULT '';
    ALTER TABLE sessions ADD COLUMN reauth_at INTEGER;
    """,
    # 6: apps acting for the rider (simbici on their computer). An app token is a long-lived
    #    bearer secret kept as a hash; app_codes are the one-time codes the browser carries back
    #    to the app, exchanged once for a token.
    """
    CREATE TABLE app_tokens (
        id           INTEGER PRIMARY KEY,
        user_id      INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        token_hash   TEXT NOT NULL UNIQUE,
        app          TEXT NOT NULL,
        label        TEXT NOT NULL DEFAULT '',
        scope        TEXT NOT NULL DEFAULT 'profile',
        created_at   INTEGER NOT NULL,
        last_used_at INTEGER,
        expires_at   INTEGER NOT NULL,
        revoked_at   INTEGER
    );
    CREATE INDEX app_tokens_user ON app_tokens(user_id);
    CREATE TABLE app_codes (
        code_hash    TEXT PRIMARY KEY,
        user_id      INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        redirect_uri TEXT NOT NULL,
        label        TEXT NOT NULL DEFAULT '',
        expires_at   INTEGER NOT NULL,
        used         INTEGER NOT NULL DEFAULT 0
    );
    """,
    # 7: rider profiles and session-bound email changes.
    """
    -- Keep the largest ID even after deletion. In-flight work must never target a new rider.
    CREATE TABLE rider_sequence (last_id INTEGER NOT NULL);
    INSERT INTO rider_sequence SELECT COALESCE(MAX(id), 0) FROM users;
    CREATE TRIGGER rider_id_inserted AFTER INSERT ON users BEGIN
        UPDATE rider_sequence SET last_id = MAX(last_id, NEW.id);
    END;
    ALTER TABLE users ADD COLUMN age INTEGER;
    ALTER TABLE users ADD COLUMN weight_kg REAL;
    ALTER TABLE users ADD COLUMN height_cm INTEGER;
    ALTER TABLE users ADD COLUMN ftp_w INTEGER;
    ALTER TABLE users ADD COLUMN max_hr INTEGER;
    ALTER TABLE users ADD COLUMN country TEXT NOT NULL DEFAULT '';
    ALTER TABLE users ADD COLUMN region TEXT NOT NULL DEFAULT '';
    ALTER TABLE users ADD COLUMN units TEXT NOT NULL DEFAULT 'metric';
    ALTER TABLE users ADD COLUMN avatar TEXT NOT NULL DEFAULT 'bike';
    ALTER TABLE email_tokens ADD COLUMN new_email TEXT;
    ALTER TABLE email_tokens ADD COLUMN change_session INTEGER REFERENCES sessions(id) ON DELETE CASCADE;
    """,
    # 8: administrators (SIMBICI_ACCOUNTS_ADMINS) can disable an account; the security log
    #    records which administrator did something to an account (actor: their acct-<n>).
    """
    ALTER TABLE users ADD COLUMN disabled_at INTEGER;
    ALTER TABLE users ADD COLUMN disabled_reason TEXT NOT NULL DEFAULT '';
    ALTER TABLE events ADD COLUMN actor TEXT NOT NULL DEFAULT '';
    """,
    # 9: managing accounts from /admin. last_login_at for sorting; invited_at keeps an
    #    invitation (or an administrator's new confirmation link) from being purged as a stale
    #    sign-up; admin_granted_at is the administrator role given from the admin pages (the
    #    ones in SIMBICI_ACCOUNTS_ADMINS never need it). settings holds what administrators
    #    change without a restart (the mail server); a secret in it is sealed with the vault.
    """
    ALTER TABLE users ADD COLUMN last_login_at INTEGER;
    ALTER TABLE users ADD COLUMN invited_at INTEGER;
    ALTER TABLE users ADD COLUMN admin_granted_at INTEGER;
    ALTER TABLE users ADD COLUMN admin_granted_by TEXT NOT NULL DEFAULT '';
    UPDATE users SET last_login_at = (SELECT MAX(at) FROM events WHERE events.user_id = users.id AND kind = 'login');
    CREATE TABLE settings (
        key        TEXT PRIMARY KEY,
        value      TEXT NOT NULL,
        updated_at INTEGER NOT NULL,
        updated_by TEXT NOT NULL DEFAULT ''
    );
    """,
    # 10: Profile sync is a separate grant. Race servers only receive the identity token.
    """
    ALTER TABLE users ADD COLUMN jersey_color TEXT NOT NULL DEFAULT '#ff6a13';
    ALTER TABLE users ADD COLUMN sync_location INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE users ADD COLUMN profile_revision INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE app_codes ADD COLUMN sync_allowed INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE app_tokens ADD COLUMN sync_hash TEXT;
    CREATE UNIQUE INDEX sync_tokens ON app_tokens(sync_hash);
    ALTER TABLE app_tokens ADD COLUMN synced_at INTEGER;
    """,
    # 11: private rides and an independent app permission, off for every existing connection.
    """
    ALTER TABLE app_codes ADD COLUMN activities_allowed INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE app_codes ADD COLUMN gps_allowed INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE app_tokens ADD COLUMN activity_hash TEXT;
    ALTER TABLE app_tokens ADD COLUMN gps_allowed INTEGER NOT NULL DEFAULT 0;
    CREATE UNIQUE INDEX activity_tokens ON app_tokens(activity_hash);
    CREATE TABLE activities (
        id TEXT PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        local_id TEXT NOT NULL,
        started_at REAL NOT NULL,
        uploaded_at REAL NOT NULL,
        route_id TEXT,
        summary TEXT NOT NULL,
        detail TEXT NOT NULL,
        digest TEXT NOT NULL,
        size_bytes INTEGER NOT NULL,
        UNIQUE(user_id, local_id)
    );
    CREATE INDEX activity_history ON activities(user_id, started_at, id);
    CREATE INDEX activity_expiry ON activities(started_at);
    CREATE INDEX activity_route ON activities(user_id, route_id, started_at);
    """,
    """
    ALTER TABLE app_codes ADD COLUMN progress_allowed INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE app_tokens ADD COLUMN progress_allowed INTEGER NOT NULL DEFAULT 0;
    CREATE TABLE rider_progress (
        user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
        archive TEXT NOT NULL
    );
    """,
]

VERIFY_TTL_S = 3600            # an emailed confirmation link works for an hour
RESET_TTL_S = 1800             # a password-reset link for half an hour
SESSION_TTL_S = 30 * 86400     # a login lasts a month at most...
SESSION_IDLE_S = 14 * 86400    # ...and ends after two weeks without a visit
SESSION_TOUCH_S = 300          # how often a visit is written down
ATTEMPTS_KEEP_S = 3600         # the longest window any limit looks back over
MFA_TTL_S = 300                # time to type the second step after the password
OAUTH_TTL_S = 600              # time to come back from Google or Microsoft
EVENTS_KEEP_S = 180 * 86400    # how long the security log goes back
UNVERIFIED_TTL_S = 86400       # a sign-up that is never confirmed is forgotten after a day
APP_TOKEN_TTL_S = 180 * 86400  # an app (simbici on a computer) stays connected half a year at most
APP_CODE_TTL_S = 120           # the code carried back to the app is exchanged within two minutes
APP_TOUCH_S = 300              # how often an app's use is written down
APP_KEEP_S = 30 * 86400        # ended app tokens are forgotten a month later
INVITE_TTL_S = 7 * 86400       # a link an administrator sends (invitation, new address) works for a week


class SchemaError(RuntimeError):
    pass


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class Store:
    def __init__(self, path: Path | str, now: Callable[[], float] = time.time):
        self.path = path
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
                raise SchemaError(f"the database is at schema {v}, newer than this simbici ({len(MIGRATIONS)}): "
                                  "update simbici before starting the accounts service")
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

    def _insert_rider(self, email, display_name, password_hash, now, terms_version):
        """Allocate an unused ID inside the sign-up transaction."""
        return self.db.execute(
            "INSERT INTO users (id, email, display_name, password_hash, created_at, terms_version, terms_accepted_at) "
            "SELECT last_id + 1, ?, ?, ?, ?, ?, ? FROM rider_sequence",
            (email, display_name, password_hash, now, terms_version, now)).lastrowid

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
                    self._forget_unconfirmed(uid)
                else:
                    outcome = "new"
                    uid = self._insert_rider(email, display_name, password_hash, now, terms_version)
                token = self._new_token(uid, "verify", VERIFY_TTL_S, now)
                self.db.execute("COMMIT")
                return outcome, token
            except BaseException:
                self.db.execute("ROLLBACK")
                raise

    def _forget_unconfirmed(self, uid: int) -> None:
        """Drop everything an earlier, never-confirmed sign-up left on an account that is
        being claimed again: its links, and any provider or second step it had attached."""
        self.db.execute("DELETE FROM email_tokens WHERE user_id = ?", (uid,))
        for table in ("identities", "sessions", "recovery_codes", "devices"):
            self.db.execute(f"DELETE FROM {table} WHERE user_id = ?", (uid,))
        self.db.execute("UPDATE users SET totp_secret = NULL, totp_enabled_at = NULL, totp_last_step = 0 WHERE id = ?", (uid,))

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

    # Rider profile and account settings
    def save_profile(self, session, values, revision):
        from .profile import FIELDS
        columns = ", ".join(f"{key} = ?" for key in FIELDS)
        with self._lock:
            return self.db.execute(f"UPDATE users SET {columns}, profile_revision = profile_revision + 1 WHERE id = "
                                   "(SELECT user_id FROM sessions WHERE token_hash = ?) AND profile_revision = ?",
                                   (*[values[k] for k in FIELDS], token_hash(session), revision)).rowcount == 1

    def delete_account(self, session):
        with self._lock:
            return self.db.execute("DELETE FROM users WHERE id = "
                                   "(SELECT user_id FROM sessions WHERE token_hash = ?)",
                                   (token_hash(session),)).rowcount == 1

    def export_account(self, session):
        from .profile import FIELDS
        with self._lock:
            user = self.db.execute("SELECT * FROM users WHERE id = "
                                   "(SELECT user_id FROM sessions WHERE token_hash = ?)",
                                   (token_hash(session),)).fetchone()
            if not user:
                return None
            data = {k: user[k] for k in (*FIELDS, "email", "created_at", "terms_version", "terms_accepted_at",
                                        "email_verified_at", "password_changed_at", "totp_enabled_at")}
            data["progress"] = self._archive(user["id"])
            for table, columns in (("identities", "provider, email, subject, created_at"),
                                   ("events", "at, kind, ip, user_agent, detail"),
                                   ("sessions", "created_at, last_seen_at, expires_at, ip, user_agent"),
                                   ("devices", "first_seen")):
                rows = self.db.execute(f"SELECT {columns} FROM {table} WHERE user_id = ?", (user["id"],))
                data[table] = [dict(row) for row in rows]
            rides = self.db.execute("SELECT id, summary, detail FROM activities WHERE user_id=? AND started_at>? "
                                    "ORDER BY started_at DESC", (user["id"], self.now() - activities.WINDOW)).fetchall()
        data["activities"] = [activities.document(row) for row in rides]
        return data

    def request_email(self, session, email):
        with self._lock, self.db:
            self.db.execute("BEGIN IMMEDIATE")
            row = self.db.execute("SELECT id, user_id FROM sessions WHERE token_hash = ?", (token_hash(session),)).fetchone()
            if not row:
                return None
            self.db.execute("DELETE FROM email_tokens WHERE user_id = ? AND purpose = 'change'", (row["user_id"],))
            if self.db.execute("SELECT 1 FROM users WHERE email = ?", (email,)).fetchone():
                return None
            token = self._new_token(row["user_id"], "change", VERIFY_TTL_S, int(self.now()))
            self.db.execute("UPDATE email_tokens SET new_email = ?, change_session = ? WHERE token_hash = ?",
                            (email, row["id"], token_hash(token)))
            return token

    def change_email(self, session, token, *, confirm=False):
        """A pending change belongs to the login that proved ownership."""
        with self._lock, self.db:
            if confirm:
                self.db.execute("BEGIN IMMEDIATE")
            now = int(self.now())
            row = self.db.execute(
                "SELECT t.new_email, t.user_id, s.id FROM email_tokens t JOIN sessions s ON s.id = t.change_session "
                "WHERE t.user_id = s.user_id AND s.token_hash = ? AND t.token_hash = ? AND t.purpose = 'change' "
                "AND t.expires_at > ? AND NOT EXISTS (SELECT 1 FROM users WHERE email = t.new_email)",
                (token_hash(session), token_hash(token), now)).fetchone()
            if not row:
                return None
            if confirm:
                uid = row["user_id"]
                self.db.execute("UPDATE users SET email = ?, email_verified_at = ? WHERE id = ?",
                                (row["new_email"], now, uid))
                self.db.execute("DELETE FROM email_tokens WHERE user_id = ?", (uid,))
                self.db.execute("DELETE FROM sessions WHERE user_id = ? AND id != ?", (uid, row["id"]))
                self.db.execute("DELETE FROM oauth_states WHERE user_id = ?", (uid,))
            return row["new_email"]

    def create_session(self, user_id: int, user_agent: str = "", ip: str = "") -> str:
        """Log a browser in. Returns the token for its cookie; only the hash is kept."""
        now, token = int(self.now()), secrets.token_urlsafe(32)
        with self._lock:
            self.db.execute("INSERT INTO sessions (user_id, token_hash, created_at, last_seen_at, expires_at, user_agent, ip) "
                            "VALUES (?, ?, ?, ?, ?, ?, ?)",
                            (user_id, token_hash(token), now, now, now + SESSION_TTL_S, user_agent[:200], ip[:64]))
            self.db.execute("UPDATE users SET last_login_at = ? WHERE id = ?", (now, user_id))
        return token

    def sessions(self, user_id: int) -> list[sqlite3.Row]:
        """The account's live logins, newest first."""
        now = int(self.now())
        with self._lock:
            return self.db.execute("SELECT id, token_hash, created_at, last_seen_at, user_agent, ip FROM sessions "
                                   "WHERE user_id = ? AND expires_at > ? AND last_seen_at > ? ORDER BY created_at DESC, id DESC",
                                   (user_id, now, now - SESSION_IDLE_S)).fetchall()

    def delete_session_id(self, user_id: int, session_id: int) -> bool:
        """End one of the account's logins (never anyone else's)."""
        with self._lock:
            return self.db.execute("DELETE FROM sessions WHERE id = ? AND user_id = ?", (session_id, user_id)).rowcount == 1

    def seen_device(self, user_id: int, device: str) -> tuple[bool, bool]:
        """Remember that this browser has logged in to the account. Returns ``(new, first)``:
        whether the account had not seen it before, and whether it is the account's first ever."""
        with self._lock:
            had = self.db.execute("SELECT COUNT(*) FROM devices WHERE user_id = ?", (user_id,)).fetchone()[0]
            new = self.db.execute("INSERT OR IGNORE INTO devices (user_id, device_hash, first_seen) VALUES (?, ?, ?)",
                                  (user_id, token_hash(device), int(self.now()))).rowcount == 1
        return new, had == 0

    def session_user(self, token: str) -> Optional[sqlite3.Row]:
        """The user a session cookie belongs to, or None if the login has ended."""
        now, h = int(self.now()), token_hash(token)
        with self._lock:
            row = self.db.execute(
                "SELECT u.*, s.last_seen_at AS session_seen, s.id AS session_id, s.created_at AS session_created "
                "FROM sessions s JOIN users u ON u.id = s.user_id "
                "WHERE s.token_hash = ? AND s.expires_at > ? AND s.last_seen_at > ? AND u.disabled_at IS NULL",
                (h, now, now - SESSION_IDLE_S)).fetchone()
            if row and now - row["session_seen"] >= SESSION_TOUCH_S:
                self.db.execute("UPDATE sessions SET last_seen_at = ? WHERE token_hash = ?", (now, h))
        return row

    def delete_session(self, token: str) -> None:
        with self._lock:
            self.db.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash(token),))

    def mark_reauth(self, session_id: int) -> None:
        """This login has just signed in again at the account's provider."""
        with self._lock:
            self.db.execute("UPDATE sessions SET reauth_at = ? WHERE id = ?", (int(self.now()), session_id))

    def take_reauth(self, session_id: int, since: float) -> bool:
        """Use up this login's fresh sign-in at the provider, if it made one after ``since``."""
        with self._lock:
            return self.db.execute("UPDATE sessions SET reauth_at = NULL WHERE id = ? AND reauth_at >= ?",
                                   (session_id, int(since))).rowcount == 1

    def delete_sessions(self, user_id: int) -> int:
        """Log the user out everywhere."""
        with self._lock:
            return self.db.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,)).rowcount

    # ----------------------------------------------------------- passwords --
    def upgrade_hash(self, user_id: int, password_hash: str) -> None:
        """Store the same password hashed with newer settings (nothing else changes)."""
        with self._lock:
            self.db.execute("UPDATE users SET password_hash = ? WHERE id = ?", (password_hash, user_id))

    def change_password(self, user_id: int, password_hash: str, user_agent: str = "", ip: str = "") -> str:
        """Set a new password. Every login of the account ends, reset links stop working, and
        the browser that made the change gets a new session: its token is returned."""
        now, token = int(self.now()), secrets.token_urlsafe(32)
        with self._lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                self.db.execute("UPDATE users SET password_hash = ?, password_changed_at = ?, must_change_password = 0 "
                                "WHERE id = ?", (password_hash, now, user_id))
                self.db.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
                self._revoke_apps(user_id, now)
                # and a login waiting for its second step, begun with the old password, can't finish
                self.db.execute("DELETE FROM email_tokens WHERE user_id = ? AND purpose IN ('reset', 'mfa')", (user_id,))
                self.db.execute("INSERT INTO sessions (user_id, token_hash, created_at, last_seen_at, expires_at, user_agent, ip) "
                                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                                (user_id, token_hash(token), now, now, now + SESSION_TTL_S, user_agent[:200], ip[:64]))
                self.db.execute("COMMIT")
            except BaseException:
                self.db.execute("ROLLBACK")
                raise
        return token

    def start_reset(self, user_id: int, email: str) -> Optional[str]:
        """A password-reset link for the user. Asking again makes the earlier link useless."""
        now = int(self.now())
        with self._lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                # The email may have changed since the handler looked up this rider.
                if not self.db.execute("SELECT 1 FROM users WHERE id = ? AND email = ? AND email_verified_at IS NOT NULL",
                                       (user_id, email)).fetchone():
                    self.db.execute("COMMIT")
                    return None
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
                self.db.execute("UPDATE users SET password_hash = ?, password_changed_at = ?, must_change_password = 0 "
                                "WHERE id = ?", (password_hash, now, uid))
                self.db.execute("DELETE FROM sessions WHERE user_id = ?", (uid,))
                self._revoke_apps(uid, now)
                self.db.execute("DELETE FROM email_tokens WHERE user_id = ? AND purpose = 'mfa'", (uid,))
                user = self.db.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
                self.db.execute("COMMIT")
                return user
            except BaseException:
                self.db.execute("ROLLBACK")
                raise

    def flag_breached(self, user_id: int) -> bool:
        """The account's password turned up in a breach: it has to be changed at the next
        visit. Returns False if that was already known."""
        with self._lock:
            return self.db.execute("UPDATE users SET must_change_password = 1 WHERE id = ? AND must_change_password = 0",
                                   (user_id,)).rowcount == 1

    # ------------------------------------------------------ two-step login --
    def protect_totp(self, vault):
        """Upgrade legacy base32 secrets and check the configured key before serving."""
        with self._lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                rows = self.db.execute("SELECT id, totp_secret FROM users WHERE totp_secret IS NOT NULL").fetchall()
                for uid, value in rows:
                    if ":" in value:
                        vault.open(uid, value)
                    else:
                        self.db.execute("UPDATE users SET totp_secret = ? WHERE id = ?", (vault.seal(uid, value), uid))
                self.db.execute("COMMIT")
            except BaseException:
                self.db.execute("ROLLBACK")
                raise

    def start_totp(self, user_id: int, secret: str) -> None:
        """Keep a new authenticator secret until its first code proves the app has it."""
        with self._lock:
            self.db.execute("UPDATE users SET totp_secret = ?, totp_last_step = 0 WHERE id = ? AND totp_enabled_at IS NULL",
                            (secret, user_id))

    def use_totp_step(self, user_id: int, step: int) -> bool:
        """Mark a code's time step as used. False if that step, or a later one, already was:
        a code seen over someone's shoulder can't be used again."""
        with self._lock:
            return self.db.execute("UPDATE users SET totp_last_step = ? WHERE id = ? AND totp_last_step < ?",
                                   (step, user_id, step)).rowcount == 1

    def enable_totp(self, user_id: int, secret: str, code_hashes: list[str]) -> bool:
        """Turn two-step login on, with a fresh set of recovery codes (given as hashes)."""
        with self._lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                changed = self.db.execute("UPDATE users SET totp_enabled_at = ? WHERE id = ? "
                                          "AND totp_secret = ? AND totp_enabled_at IS NULL",
                                          (int(self.now()), user_id, secret))
                if not changed.rowcount:
                    self.db.execute("ROLLBACK")
                    return False
                self.db.execute("DELETE FROM recovery_codes WHERE user_id = ?", (user_id,))
                self.db.executemany("INSERT INTO recovery_codes (user_id, code_hash) VALUES (?, ?)",
                                    [(user_id, h) for h in code_hashes])
                self.db.execute("COMMIT")
                return True
            except BaseException:
                self.db.execute("ROLLBACK")
                raise

    def replace_recovery_codes(self, user_id: int, code_hashes: list[str]) -> None:
        with self._lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                self.db.execute("DELETE FROM recovery_codes WHERE user_id = ?", (user_id,))
                self.db.executemany("INSERT INTO recovery_codes (user_id, code_hash) VALUES (?, ?)",
                                    [(user_id, h) for h in code_hashes])
                self.db.execute("COMMIT")
            except BaseException:
                self.db.execute("ROLLBACK")
                raise

    def disable_totp(self, user_id: int) -> None:
        with self._lock:
            self.db.execute("UPDATE users SET totp_secret = NULL, totp_enabled_at = NULL, totp_last_step = 0 WHERE id = ?", (user_id,))
            self.db.execute("DELETE FROM recovery_codes WHERE user_id = ?", (user_id,))

    def use_recovery_code(self, user_id: int, code_hash: str) -> bool:
        """Spend a recovery code. Each works once."""
        with self._lock:
            return self.db.execute("UPDATE recovery_codes SET used_at = ? WHERE user_id = ? AND code_hash = ? AND used_at IS NULL",
                                   (int(self.now()), user_id, code_hash)).rowcount == 1

    def recovery_codes_left(self, user_id: int) -> int:
        with self._lock:
            return self.db.execute("SELECT COUNT(*) FROM recovery_codes WHERE user_id = ? AND used_at IS NULL",
                                   (user_id,)).fetchone()[0]

    def start_mfa(self, user_id: int) -> str:
        """The password was right; this token stands for "now the second step" for a few minutes."""
        now = int(self.now())
        with self._lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                token = self._new_token(user_id, "mfa", MFA_TTL_S, now)
                self.db.execute("COMMIT")
            except BaseException:
                self.db.execute("ROLLBACK")
                raise
        return token

    def end_token(self, token: str) -> None:
        with self._lock:
            self.db.execute("DELETE FROM email_tokens WHERE token_hash = ?", (token_hash(token),))

    # -------------------------------------------------------- security log --
    def log_event(self, user_id: int, kind: str, ip: str = "", user_agent: str = "", detail: str = "",
                  actor: str = "") -> None:
        """``actor``: the administrator (acct-<n>) who did it to this account, "" for the rider."""
        with self._lock:
            self.db.execute("INSERT INTO events (user_id, at, kind, ip, user_agent, detail, actor) VALUES (?, ?, ?, ?, ?, ?, ?)",
                            (user_id, int(self.now()), kind, ip[:64], user_agent[:200], detail[:200], actor[:40]))

    def events(self, user_id: int, limit: int = 25) -> list[sqlite3.Row]:
        with self._lock:
            return self.db.execute("SELECT at, kind, ip, user_agent, detail, actor FROM events WHERE user_id = ? "
                                   "ORDER BY at DESC, id DESC LIMIT ?", (user_id, limit)).fetchall()

    # ----------------------------------------------- signing in elsewhere --
    def save_oauth_state(self, state: str, provider: str, nonce: str, verifier: str, user_id: Optional[int] = None,
                         purpose: str = "") -> None:
        with self._lock:
            self.db.execute("INSERT INTO oauth_states (state_hash, provider, nonce, verifier, user_id, expires_at, purpose) "
                            "VALUES (?, ?, ?, ?, ?, ?, ?)",
                            (token_hash(state), provider, nonce, verifier, user_id, int(self.now()) + OAUTH_TTL_S, purpose))

    def take_oauth_state(self, state: str) -> Optional[sqlite3.Row]:
        """What was remembered when the rider was sent to the provider. It can be taken once."""
        h = token_hash(state)
        with self._lock:
            row = self.db.execute("SELECT * FROM oauth_states WHERE state_hash = ?", (h,)).fetchone()
            self.db.execute("DELETE FROM oauth_states WHERE state_hash = ?", (h,))
        return row if row and row["expires_at"] > int(self.now()) else None

    def identity_user(self, provider: str, subject: str) -> Optional[sqlite3.Row]:
        with self._lock:
            return self.db.execute("SELECT u.* FROM identities i JOIN users u ON u.id = i.user_id "
                                   "WHERE i.provider = ? AND i.subject = ?", (provider, subject)).fetchone()

    def identities(self, user_id: int) -> list[sqlite3.Row]:
        with self._lock:
            return self.db.execute("SELECT provider, email, created_at FROM identities WHERE user_id = ? ORDER BY provider",
                                   (user_id,)).fetchall()

    def link_identity(self, user_id: int, provider: str, subject: str, email: str = "") -> bool:
        """Connect a provider account. False if it is already connected to someone else, or
        the user already has one from that provider."""
        with self._lock:
            if self.db.execute("SELECT 1 FROM identities WHERE (provider = ? AND subject = ?) OR (provider = ? AND user_id = ?)",
                               (provider, subject, provider, user_id)).fetchone():
                return False
            self.db.execute("INSERT INTO identities (user_id, provider, subject, email, created_at) VALUES (?, ?, ?, ?, ?)",
                            (user_id, provider, subject, email[:254], int(self.now())))
            return True

    def unlink_identity(self, user_id: int, provider: str) -> bool:
        with self._lock:
            return self.db.execute("DELETE FROM identities WHERE user_id = ? AND provider = ?", (user_id, provider)).rowcount > 0

    def provider_sign_up(self, email: str, display_name: str, provider: str, subject: str, verified: bool,
                         terms_version: str) -> tuple[str, Optional[sqlite3.Row], Optional[str]]:
        """A first sign-in through a provider. Returns ``(outcome, user, token)``:

        - ``("exists", None, None)``: a confirmed account already has the address. It is not
          touched, and the provider is not connected to it: its owner does that, logged in.
        - ``("ready", user, None)``: the provider vouches for the address, so the account is
          confirmed and can be logged in to straight away.
        - ``("confirm", user, token)``: the address still has to be confirmed by our own link.

        An earlier sign-up for the address that was never confirmed is replaced, as in ``sign_up``.
        """
        now = int(self.now())
        with self._lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                row = self.db.execute("SELECT id, email_verified_at FROM users WHERE email = ?", (email,)).fetchone()
                if row and row["email_verified_at"]:
                    self.db.execute("COMMIT")
                    return "exists", None, None
                if row:
                    uid = row["id"]
                    self._forget_unconfirmed(uid)
                    self.db.execute("UPDATE users SET display_name = ?, password_hash = '', created_at = ?, terms_version = ?, "
                                    "terms_accepted_at = ?, must_change_password = 0 WHERE id = ?",
                                    (display_name, now, terms_version, now, uid))
                else:
                    uid = self._insert_rider(email, display_name, "", now, terms_version)
                self.db.execute("INSERT INTO identities (user_id, provider, subject, email, created_at) VALUES (?, ?, ?, ?, ?)",
                                (uid, provider, subject, email, now))
                token = None
                if verified:
                    self.db.execute("UPDATE users SET email_verified_at = ? WHERE id = ?", (now, uid))
                else:
                    token = self._new_token(uid, "verify", VERIFY_TTL_S, now)
                user = self.db.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
                self.db.execute("COMMIT")
                return ("ready" if verified else "confirm"), user, token
            except BaseException:
                self.db.execute("ROLLBACK")
                raise

    def resend_verification(self, user_id: int) -> str:
        """A fresh confirmation link for an account that has not confirmed its address."""
        now = int(self.now())
        with self._lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                self.db.execute("DELETE FROM email_tokens WHERE user_id = ? AND purpose = 'verify'", (user_id,))
                token = self._new_token(user_id, "verify", VERIFY_TTL_S, now)
                self.db.execute("COMMIT")
            except BaseException:
                self.db.execute("ROLLBACK")
                raise
        return token

    def user(self, user_id: int) -> Optional[sqlite3.Row]:
        with self._lock:
            return self.db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()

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

    def drop_attempt(self, key: str) -> None:
        """Take back the newest attempt counted for the key."""
        with self._lock:
            self.db.execute("DELETE FROM attempts WHERE rowid = (SELECT rowid FROM attempts WHERE key_hash = ? "
                            "ORDER BY at DESC, rowid DESC LIMIT 1)", (token_hash(key),))

    def clear_attempts(self, key: str) -> None:
        with self._lock:
            self.db.execute("DELETE FROM attempts WHERE key_hash = ?", (token_hash(key),))

    def _archive(self, uid):
        row = self.db.execute("SELECT archive FROM rider_progress WHERE user_id=?", (uid,)).fetchone()
        return json.loads(row[0]) if row else None

    def progress(self, uid):
        with self._lock:
            return self._archive(uid)

    def erase_progress(self, session):
        # Revoke only progress access, including codes not exchanged yet.
        with self._lock, self.db:
            self.db.execute("BEGIN IMMEDIATE")
            row = self.db.execute("SELECT user_id FROM sessions WHERE token_hash=?", (token_hash(session),)).fetchone()
            if not row:
                return False
            self.db.execute("UPDATE app_tokens SET progress_allowed=0 WHERE user_id=?", (row[0],))
            self.db.execute("UPDATE app_codes SET progress_allowed=0 WHERE user_id=?", (row[0],))
            self.db.execute("DELETE FROM rider_progress WHERE user_id=?", (row[0],))
            return True

    def sync_progress(self, uid, app_id, raw, revision=""):
        """Merge outside the shared DB lock. Recheck ownership and the snapshot before writing."""
        from datetime import datetime, timezone
        from .. import progress_sync

        def granted():
            return self.db.execute(
                "SELECT 1 FROM app_tokens a JOIN users u ON a.user_id=u.id WHERE u.id=? AND a.id=? "
                "AND a.progress_allowed=1 AND a.revoked_at IS NULL AND a.expires_at>? "
                "AND u.disabled_at IS NULL AND u.must_change_password=0", (uid, app_id, self.now())).fetchone()

        def snapshot():
            row = self.db.execute("SELECT archive FROM rider_progress WHERE user_id=?", (uid,)).fetchone()
            return row[0] if row else None

        incoming = json.loads(raw)
        for _ in range(3):
            with self._lock:
                if not granted():
                    return None
                before = snapshot()
            if revision and not before:
                raise LookupError("missing baseline")
            matched = bool(revision and hashlib.sha256(before.encode()).hexdigest() == revision)
            today = datetime.fromtimestamp(self.now(), timezone.utc).date()
            data = progress_sync.merge(json.loads(before) if before else None, incoming, today)
            encoded = progress_sync.encode(data)
            if len(encoded) > progress_sync.LIMIT:
                raise OverflowError
            text = encoded.decode()
            with self._lock, self.db:
                self.db.execute("BEGIN IMMEDIATE")
                if not granted():
                    return None
                if snapshot() != before:
                    continue
                if before != text:
                    self.db.execute("INSERT OR REPLACE INTO rider_progress VALUES (?,?)", (uid, text))
            # A matching client already knows the old rides and everything it just sent.
            body = progress_sync.encode(dict(data, rides=[])) if matched else encoded
            return body, hashlib.sha256(encoded).hexdigest(), matched
        raise BlockingIOError("concurrent progress changes")

    def add_activity(self, uid, token, recording):
        """Serialise competing retries and recheck the grant after reading the request."""
        summary, head, body, digest = recording
        now = self.now()
        with self._lock, self.db:
            self.db.execute("BEGIN IMMEDIATE")
            if not self.db.execute(
                    "SELECT 1 FROM app_tokens a JOIN users u ON a.user_id=u.id WHERE u.id=? AND a.activity_hash=? "
                    "AND a.revoked_at IS NULL AND a.expires_at>? AND u.disabled_at IS NULL AND u.must_change_password=0",
                    (uid, token_hash(token), now)).fetchone():
                return 403, None
            previous = self.db.execute("SELECT id, digest FROM activities WHERE user_id=? AND local_id=? AND started_at>?",
                                       (uid, summary["id"], now - activities.WINDOW)).fetchone()
            if previous:
                if previous["digest"] != digest:
                    return 409, None
                return 200, previous["id"]
            self.db.execute("DELETE FROM activities WHERE user_id=? AND started_at<=?", (uid, now - activities.WINDOW))
            count, used = self.db.execute("SELECT count(*), COALESCE(sum(size_bytes),0) FROM activities WHERE user_id=?",
                                          (uid,)).fetchone()
            size = len(head) + len(body)  # Both use ASCII JSON escapes.
            if count >= activities.MAX_RIDES or used + size > activities.MAX_STORAGE:
                return 413, None
            aid = secrets.token_hex(16)
            self.db.execute("INSERT INTO activities (id,user_id,local_id,started_at,uploaded_at,route_id,summary,detail,"
                            "digest,size_bytes) VALUES (?,?,?,?,?,?,?,?,?,?)",
                            (aid, uid, summary["id"], summary["start"], now, summary.get("route_id"), head, body, digest, size))
            return 201, aid

    def ride_history(self, uid):
        """Read only summaries for the bounded 30-day history."""
        with self._lock:
            rows = self.db.execute("SELECT id, summary FROM activities WHERE user_id=? AND started_at>? "
                                   "ORDER BY started_at DESC, id DESC LIMIT ?",
                                   (uid, self.now() - activities.WINDOW, activities.MAX_RIDES)).fetchall()
        return [{"id": row["id"], "summary": json.loads(row["summary"])} for row in rows]

    def activity_inventory(self, uid):
        """One consistent snapshot of this rider's live recordings, without telemetry."""
        with self._lock:
            rows = self.db.execute("SELECT local_id, started_at FROM activities WHERE user_id=? AND started_at>?",
                                   (uid, self.now() - activities.WINDOW)).fetchall()
        return {row["local_id"]: row["started_at"] for row in rows}

    def activity_list(self, uid, offset):
        with self._lock:
            rows = self.db.execute("SELECT id, summary FROM activities WHERE user_id=? AND started_at>? "
                                   "ORDER BY started_at DESC, id DESC LIMIT ? OFFSET ?",
                                   (uid, self.now() - activities.WINDOW, activities.PAGE + 1, offset)).fetchall()
        return {"activities": [{"id": row["id"], "summary": json.loads(row["summary"])} for row in rows[:activities.PAGE]],
                "next_offset": offset + activities.PAGE if len(rows) > activities.PAGE else None}

    def activity(self, uid, aid, gps):
        with self._lock:
            row = self.db.execute("SELECT id, summary, detail FROM activities WHERE user_id=? AND id=? AND started_at>?",
                                  (uid, aid, self.now() - activities.WINDOW)).fetchone()
        return activities.document(row, gps) if row else None

    def delete_activity(self, session, aid):
        with self._lock:
            return self.db.execute("DELETE FROM activities WHERE id=? AND user_id="
                                   "(SELECT user_id FROM sessions WHERE token_hash=?) AND started_at>?",
                                   (aid, token_hash(session), self.now() - activities.WINDOW)).rowcount == 1

    def purge(self) -> int:
        """Forget sign-ups that were never confirmed, and links and logins that have ended."""
        now = int(self.now())
        with self._lock:
            n = self.db.execute("DELETE FROM users WHERE email_verified_at IS NULL AND created_at < ? "
                                "AND (invited_at IS NULL OR invited_at < ?)",
                                (now - UNVERIFIED_TTL_S, now - INVITE_TTL_S)).rowcount
            self.db.execute("DELETE FROM activities WHERE started_at<=?", (now - activities.WINDOW,))
            self.db.execute("DELETE FROM email_tokens WHERE expires_at < ? OR used_at IS NOT NULL", (now,))
            self.db.execute("DELETE FROM sessions WHERE expires_at < ? OR last_seen_at < ?", (now, now - SESSION_IDLE_S))
            self.db.execute("DELETE FROM attempts WHERE at < ?", (now - ATTEMPTS_KEEP_S,))
            self.db.execute("DELETE FROM events WHERE at < ?", (now - EVENTS_KEEP_S,))
            self.db.execute("DELETE FROM oauth_states WHERE expires_at < ?", (now,))
            self.db.execute("DELETE FROM app_tokens WHERE expires_at < ? OR revoked_at < ?", (now - APP_KEEP_S, now - APP_KEEP_S))
            self.db.execute("DELETE FROM app_codes WHERE expires_at < ? OR used = 1", (now,))
        return n

    # ---------------------------------------------------------------- apps --
    # simbici on the rider's computer acts for them with an app token (docs/accounts.md,
    # "Connecting simbici"). Logging out everywhere leaves apps connected; a new password disconnects them.
    def _revoke_apps(self, user_id: int, now: int) -> None:
        """Inside the caller's transaction: end every app token and pending code of the user."""
        self.db.execute("UPDATE app_tokens SET revoked_at = ? WHERE user_id = ? AND revoked_at IS NULL", (now, user_id))
        self.db.execute("DELETE FROM app_codes WHERE user_id = ?", (user_id,))

    def create_app_code(self, user_id: int, redirect_uri: str, label: str = "", sync=False,
                        allow_activities=False, gps=False, progress=False) -> str:
        """A one-time code for the app at ``redirect_uri`` to exchange for a token."""
        code = secrets.token_urlsafe(32)
        with self._lock:
            self.db.execute("INSERT INTO app_codes (code_hash, user_id, redirect_uri, label, expires_at, sync_allowed, "
                            "activities_allowed, gps_allowed, progress_allowed) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            (token_hash(code), user_id, redirect_uri, label[:120], int(self.now()) + APP_CODE_TTL_S,
                             int(sync), int(allow_activities), int(allow_activities and gps), int(allow_activities and progress)))
        return code

    def take_app_code(self, code: str, redirect_uri: str) -> Optional[int]:
        """Use up a code: the user id when it is live and was made for this redirect_uri.
        A code presented with the wrong redirect_uri is used up all the same."""
        row = self.take_app_code_row(code, redirect_uri)
        return row["user_id"] if row else None

    def take_app_code_row(self, code: str, redirect_uri: str) -> Optional[sqlite3.Row]:
        now, h = int(self.now()), token_hash(code)
        with self._lock:
            row = self.db.execute("SELECT * FROM app_codes WHERE code_hash = ? AND used = 0 AND expires_at > ?", (h, now)).fetchone()
            if row is None:
                return None
            if self.db.execute("UPDATE app_codes SET used = 1 WHERE code_hash = ? AND used = 0", (h,)).rowcount != 1:
                return None
        return row if row["redirect_uri"] == redirect_uri else None

    def create_app_token(self, user_id: int, app: str, label: str = "", sync_token=None,
                         activity_token=None, gps=False, progress=False, code_hash=None) -> Optional[str]:
        now, token = int(self.now()), secrets.token_urlsafe(32)
        with self._lock, self.db:
            self.db.execute("BEGIN IMMEDIATE")
            # Erasure may have revoked the grant since the code was consumed.
            if code_hash and progress and not self.db.execute(
                    "SELECT 1 FROM app_codes WHERE code_hash=? AND user_id=? AND progress_allowed=1",
                    (code_hash, user_id)).fetchone():
                return None
            self.db.execute("INSERT INTO app_tokens (user_id, token_hash, app, label, created_at, expires_at, sync_hash, "
                            "activity_hash, gps_allowed, progress_allowed) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            (user_id, token_hash(token), app[:40], label[:120], now, now + APP_TOKEN_TTL_S,
                             token_hash(sync_token) if sync_token else None,
                             token_hash(activity_token) if activity_token else None, int(bool(activity_token and gps)),
                             int(bool(activity_token and progress))))
        return token

    def app_token_user(self, token: str, touch: bool = True, sync=False, activity=False) -> Optional[sqlite3.Row]:
        """The user an app token acts for (with the token's id, scope, expires_at), or None when
        it is unknown, revoked or expired. ``touch`` records the use (at most every few minutes)."""
        now, h = int(self.now()), token_hash(token)
        column = "activity_hash" if activity else "sync_hash" if sync else "token_hash"
        with self._lock:
            row = self.db.execute(
                "SELECT u.*, a.progress_allowed, a.gps_allowed, a.id AS app_id, a.scope AS app_scope, a.expires_at AS app_expires_at, a.last_used_at AS app_used "
                "FROM app_tokens a JOIN users u ON u.id = a.user_id "
                f"WHERE a.{column} = ? AND a.revoked_at IS NULL AND a.expires_at > ? AND u.disabled_at IS NULL",
                (h, now)).fetchone()
            if row and touch and (row["app_used"] is None or now - row["app_used"] >= APP_TOUCH_S):
                self.db.execute("UPDATE app_tokens SET last_used_at = ? WHERE id = ?", (now, row["app_id"]))
        return row

    def sync_profile(self, token, uid, revision, changes):
        """Compare and apply in one transaction, including a fresh permission check."""
        from .profile import shared
        with self._lock, self.db:
            self.db.execute("BEGIN IMMEDIATE")
            user = self.db.execute("SELECT * FROM users WHERE id = ? AND profile_revision = ? "
                                   "AND disabled_at IS NULL AND must_change_password = 0", (uid, revision)).fetchone()
            if not user or not changes.keys() <= shared(user).keys():
                return None
            now = int(self.now())
            updated = self.db.execute("UPDATE app_tokens SET synced_at = ? WHERE sync_hash = ? AND user_id = ? "
                                      "AND revoked_at IS NULL AND expires_at > ?", (now, token_hash(token), uid, now))
            if not updated.rowcount:
                return None
            if changes:
                columns = ", ".join(f"{k} = ?" for k in changes)
                self.db.execute(f"UPDATE users SET {columns}, profile_revision = profile_revision + 1 WHERE id = ?",
                                (*changes.values(), uid))
            return self.db.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()

    def revoke_app_token(self, token: str) -> bool:
        with self._lock:
            return self.db.execute("UPDATE app_tokens SET revoked_at = ? WHERE token_hash = ? AND revoked_at IS NULL",
                                   (int(self.now()), token_hash(token))).rowcount == 1

    def revoke_app_token_id(self, user_id: int, app_id: int) -> bool:
        """End one of the account's apps (never anyone else's)."""
        with self._lock:
            return self.db.execute("UPDATE app_tokens SET revoked_at = ? WHERE id = ? AND user_id = ? AND revoked_at IS NULL",
                                   (int(self.now()), app_id, user_id)).rowcount == 1

    def app_tokens(self, user_id: int) -> list[sqlite3.Row]:
        """The account's connected apps (live tokens), newest first."""
        with self._lock:
            return self.db.execute("SELECT id, app, label, scope, created_at, last_used_at, expires_at, synced_at, sync_hash IS NOT NULL AS can_sync, "
                                   "activity_hash IS NOT NULL AS can_upload, gps_allowed, progress_allowed FROM app_tokens "
                                   "WHERE user_id = ? AND revoked_at IS NULL AND expires_at > ? ORDER BY created_at DESC, id DESC",
                                   (user_id, int(self.now()))).fetchall()

    # --------------------------------------------------------------- admin --
    # What SIMBICI_ACCOUNTS_ADMINS may do (app.Accounts.admin_*): find accounts, disable them,
    # end their logins and apps, turn their two-step login off.
    ADMIN_COLUMNS = ("id, email, display_name, created_at, email_verified_at, disabled_at, totp_enabled_at, "
                     "last_login_at, invited_at, admin_granted_at")
    LIST_FILTERS = {
        "unconfirmed": "email_verified_at IS NULL", "disabled": "disabled_at IS NOT NULL",
        "two_step_on": "totp_enabled_at IS NOT NULL", "two_step_off": "totp_enabled_at IS NULL",
    }
    LIST_SORTS = {"created": "created_at DESC, id DESC", "created_old": "created_at, id",
                  "last_login": "last_login_at IS NULL, last_login_at DESC, id DESC"}

    def list_users(self, q: str = "", only: str = "", sort: str = "created", page: int = 1, per_page: int = 50,
                   owners: tuple = ()) -> tuple[list[sqlite3.Row], int]:
        """A page of accounts and how many match in all. ``q`` searches as ``find_users``
        does; ``only`` is one of LIST_FILTERS or "admins" (``owners``: the administrators
        named in the settings, as acct-12 or an email, who have no role in the database)."""
        where, args = [], []
        q = " ".join(str(q or "").split())[:254]
        if q:
            m = re.fullmatch(r"(?:acct-)?([0-9]{1,18})", q, re.I)
            like = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            if m:
                where.append("id = ?")
                args.append(int(m.group(1)))
            elif "@" in q:
                where.append("email LIKE ? ESCAPE '\\'")
                args.append(like.lower() + "%")
            else:
                where.append("(display_name LIKE ? ESCAPE '\\' OR email LIKE ? ESCAPE '\\')")
                args += ["%" + like + "%", like.lower() + "%"]
        if only == "admins":
            ids = [int(o[5:]) for o in owners if o.startswith("acct-")]
            emails = [o for o in owners if not o.startswith("acct-")]
            where.append("(admin_granted_at IS NOT NULL OR id IN (%s) OR email IN (%s))"
                         % (",".join("?" * len(ids)) or "NULL", ",".join("?" * len(emails)) or "NULL"))
            args += ids + emails
        elif only in self.LIST_FILTERS:
            where.append(self.LIST_FILTERS[only])
        clause = (" WHERE " + " AND ".join(where)) if where else ""
        order = self.LIST_SORTS.get(sort, self.LIST_SORTS["created"])
        page = max(1, int(page))
        with self._lock:
            total = self.db.execute(f"SELECT COUNT(*) FROM users{clause}", args).fetchone()[0]
            rows = self.db.execute(f"SELECT {self.ADMIN_COLUMNS} FROM users{clause} ORDER BY {order} LIMIT ? OFFSET ?",
                                   (*args, per_page, (page - 1) * per_page)).fetchall()
        return rows, total

    def find_users(self, q: str, limit: int = 50) -> list[sqlite3.Row]:
        """Accounts by id (acct-12 or 12), by email (exact, or the start of one) or by name (any part)."""
        q = " ".join(str(q or "").split())[:254]
        if not q:
            return []
        cols = self.ADMIN_COLUMNS
        with self._lock:
            m = re.fullmatch(r"(?:acct-)?([0-9]{1,18})", q, re.I)
            if m:
                return self.db.execute(f"SELECT {cols} FROM users WHERE id = ?", (int(m.group(1)),)).fetchall()
            like = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            if "@" in q:
                return self.db.execute(f"SELECT {cols} FROM users WHERE email LIKE ? ESCAPE '\\' ORDER BY email LIMIT ?",
                                       (like.lower() + "%", limit)).fetchall()
            return self.db.execute(f"SELECT {cols} FROM users WHERE display_name LIKE ? ESCAPE '\\' "
                                   "OR email LIKE ? ESCAPE '\\' ORDER BY display_name, id LIMIT ?",
                                   ("%" + like + "%", like.lower() + "%", limit)).fetchall()

    def set_disabled(self, user_id: int, disabled: bool, reason: str = "") -> bool:
        """Disable an account (its logins end, its apps are disconnected, and it can't log in
        again) or enable it. Returns whether anything changed."""
        now = int(self.now())
        with self._lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                if disabled:
                    n = self.db.execute("UPDATE users SET disabled_at = ?, disabled_reason = ? WHERE id = ? AND disabled_at IS NULL",
                                        (now, reason[:200], user_id)).rowcount
                    if n:
                        self.db.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
                        self._revoke_apps(user_id, now)
                else:
                    n = self.db.execute("UPDATE users SET disabled_at = NULL, disabled_reason = '' WHERE id = ? "
                                        "AND disabled_at IS NOT NULL", (user_id,)).rowcount
                self.db.execute("COMMIT")
                return n == 1
            except BaseException:
                self.db.execute("ROLLBACK")
                raise

    def revoke_app_tokens(self, user_id: int) -> int:
        """End every app of the account. Returns how many were connected."""
        now = int(self.now())
        with self._lock:
            n = self.db.execute("SELECT COUNT(*) FROM app_tokens WHERE user_id = ? AND revoked_at IS NULL AND expires_at > ?",
                                (user_id, now)).fetchone()[0]
            self.db.execute("UPDATE app_tokens SET revoked_at = ? WHERE user_id = ? AND revoked_at IS NULL", (now, user_id))
            self.db.execute("DELETE FROM app_codes WHERE user_id = ?", (user_id,))
        return n

    def mark_confirmed(self, user_id: int) -> bool:
        """An administrator vouches for the address. Its pending links stop working."""
        now = int(self.now())
        with self._lock:
            n = self.db.execute("UPDATE users SET email_verified_at = ?, invited_at = NULL "
                                "WHERE id = ? AND email_verified_at IS NULL", (now, user_id)).rowcount
            if n:
                self.db.execute("DELETE FROM email_tokens WHERE user_id = ? AND purpose IN ('verify', 'invite')", (user_id,))
        return n == 1

    def delete_user(self, user_id: int) -> bool:
        """Delete an account, as its owner can (``delete_account``): everything about it goes with it
        (logins, apps, links, its security log)."""
        with self._lock:
            return self.db.execute("DELETE FROM users WHERE id = ?", (user_id,)).rowcount == 1

    def set_admin(self, user_id: int, on: bool, by: str = "") -> bool:
        """Give or take back the administrator role kept here. Returns whether anything changed."""
        with self._lock:
            if on:
                return self.db.execute("UPDATE users SET admin_granted_at = ?, admin_granted_by = ? "
                                       "WHERE id = ? AND admin_granted_at IS NULL", (int(self.now()), by[:40], user_id)).rowcount == 1
            return self.db.execute("UPDATE users SET admin_granted_at = NULL, admin_granted_by = '' "
                                   "WHERE id = ? AND admin_granted_at IS NOT NULL", (user_id,)).rowcount == 1

    def invite(self, email: str, display_name: str) -> tuple[str, Optional[int], Optional[str]]:
        """An account made by an administrator, or a new link for one that never confirmed its
        address. Returns ``(outcome, user id, token)``: ``("exists", id, None)`` when a
        confirmed account has the address, else ``("new" | "again", id, token)``. The link
        lets whoever holds the inbox choose the password (``accept_invite``)."""
        now = int(self.now())
        with self._lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                row = self.db.execute("SELECT id, email_verified_at FROM users WHERE email = ?", (email,)).fetchone()
                if row and row["email_verified_at"]:
                    self.db.execute("COMMIT")
                    return "exists", row["id"], None
                if row:
                    uid, outcome = row["id"], "again"
                else:
                    uid, outcome = self._insert_rider(email, display_name, "", now, ""), "new"
                    self.db.execute("UPDATE users SET terms_accepted_at = 0 WHERE id = ?", (uid,))
                self.db.execute("UPDATE users SET invited_at = ? WHERE id = ?", (now, uid))
                self.db.execute("DELETE FROM email_tokens WHERE user_id = ? AND purpose IN ('verify', 'invite')", (uid,))
                token = self._new_token(uid, "invite", INVITE_TTL_S, now)
                self.db.execute("COMMIT")
                return outcome, uid, token
            except BaseException:
                self.db.execute("ROLLBACK")
                raise

    def accept_invite(self, token: str, display_name: str, password_hash: str, terms_version: str) -> Optional[sqlite3.Row]:
        """Use an invitation link: the address is confirmed and gets this name and password.
        Whatever an earlier, never-confirmed sign-up attached (a provider, a second step) is
        dropped, as when an address signs up again. Works once; None if the link is unknown,
        used, expired, or the account has meanwhile confirmed its address another way."""
        now, h = int(self.now()), token_hash(token)
        with self._lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                row = self.db.execute("SELECT t.user_id FROM email_tokens t JOIN users u ON u.id = t.user_id "
                                      "WHERE t.token_hash = ? AND t.purpose = 'invite' AND t.used_at IS NULL "
                                      "AND t.expires_at > ? AND u.email_verified_at IS NULL", (h, now)).fetchone()
                if not row:
                    self.db.execute("COMMIT")
                    return None
                uid = row["user_id"]
                self._forget_unconfirmed(uid)
                self.db.execute("UPDATE users SET display_name = ?, password_hash = ?, password_changed_at = ?, "
                                "email_verified_at = ?, terms_version = ?, terms_accepted_at = ?, invited_at = NULL, "
                                "must_change_password = 0 WHERE id = ?",
                                (display_name, password_hash, now, now, terms_version, now, uid))
                user = self.db.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
                self.db.execute("COMMIT")
                return user
            except BaseException:
                self.db.execute("ROLLBACK")
                raise

    def admin_request_email(self, user_id: int, email: str) -> Optional[str]:
        """An administrator moves an account to a new address: the link goes there, and the
        address changes only when it is confirmed. None if another account has the address."""
        now = int(self.now())
        with self._lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                if self.db.execute("SELECT 1 FROM users WHERE email = ?", (email,)).fetchone():
                    self.db.execute("COMMIT")
                    return None
                self.db.execute("DELETE FROM email_tokens WHERE user_id = ? AND purpose = 'admin_email'", (user_id,))
                token = self._new_token(user_id, "admin_email", INVITE_TTL_S, now)
                self.db.execute("UPDATE email_tokens SET new_email = ? WHERE token_hash = ?", (email, token_hash(token)))
                self.db.execute("COMMIT")
                return token
            except BaseException:
                self.db.execute("ROLLBACK")
                raise

    def admin_email_pending(self, token: str) -> Optional[str]:
        """The new address a live administrator's link would set (it is not used up by asking)."""
        with self._lock:
            row = self.db.execute("SELECT new_email FROM email_tokens WHERE token_hash = ? AND purpose = 'admin_email' "
                                  "AND used_at IS NULL AND expires_at > ?", (token_hash(token), int(self.now()))).fetchone()
        return row["new_email"] if row else None

    def admin_change_email(self, token: str) -> Optional[tuple[sqlite3.Row, str]]:
        """Use the link: the account takes the new, now confirmed, address and every login of
        it ends. Returns ``(user, old address)``, or None."""
        now, h = int(self.now()), token_hash(token)
        with self._lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                row = self.db.execute(
                    "SELECT t.user_id, t.new_email, u.email FROM email_tokens t JOIN users u ON u.id = t.user_id "
                    "WHERE t.token_hash = ? AND t.purpose = 'admin_email' AND t.used_at IS NULL AND t.expires_at > ? "
                    "AND NOT EXISTS (SELECT 1 FROM users WHERE email = t.new_email)", (h, now)).fetchone()
                if not row:
                    self.db.execute("COMMIT")
                    return None
                uid = row["user_id"]
                self.db.execute("UPDATE users SET email = ?, email_verified_at = ?, invited_at = NULL WHERE id = ?",
                                (row["new_email"], now, uid))
                self.db.execute("DELETE FROM email_tokens WHERE user_id = ?", (uid,))
                self.db.execute("DELETE FROM sessions WHERE user_id = ?", (uid,))
                self.db.execute("DELETE FROM oauth_states WHERE user_id = ?", (uid,))
                user = self.db.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
                self.db.execute("COMMIT")
                return user, row["email"]
            except BaseException:
                self.db.execute("ROLLBACK")
                raise

    # ------------------------------------------------------------ settings --
    def settings(self, prefix: str) -> dict[str, str]:
        with self._lock:
            return {r["key"]: r["value"] for r in
                    self.db.execute("SELECT key, value FROM settings WHERE key LIKE ? ESCAPE '\\'",
                                    (prefix.replace("_", "\\_") + "%",))}

    def save_settings(self, values: dict[str, str], by: str = "") -> None:
        now = int(self.now())
        with self._lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                self.db.executemany("INSERT INTO settings (key, value, updated_at, updated_by) VALUES (?, ?, ?, ?) "
                                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at, "
                                    "updated_by = excluded.updated_by", [(k, v, now, by[:40]) for k, v in values.items()])
                self.db.execute("COMMIT")
            except BaseException:
                self.db.execute("ROLLBACK")
                raise

    def forget_settings(self, prefix: str) -> int:
        with self._lock:
            return self.db.execute("DELETE FROM settings WHERE key LIKE ? ESCAPE '\\'",
                                   (prefix.replace("_", "\\_") + "%",)).rowcount
