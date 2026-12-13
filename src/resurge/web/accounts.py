"""Accounts for the hosted web app: users, sessions, analysis ownership, the job queue, usage limits and an audit log.

Standard library only (no new dependencies in the security path):
* passwords: NFKC-normalised, scrypt (n=2**14, r=8, p=1, 64-byte key), random 16-byte salt, constant-time compare;
* brute force: failures are counted per (email, network), with growing lockouts (15, 30, then 60 minutes), so a
  stranger guessing at an account only locks themselves out; a much higher account-wide ceiling stops guessing spread
  over many networks. Locked and unknown accounts get the same answer. Both are stored in the database (survive
  restarts), on top of the per-IP and per-email limits in front of them;
* admins: an account is an admin only while its address matches ``RESURGE_OWNER_EMAIL`` *and* it was made an admin
  through owner setup; web sign-up can never create or claim an admin address;
* usage limits count an append-only record keyed by the hashed address and network, so deleting an account and
  signing up again does not reset them;
* sessions: 32-byte random tokens, only their SHA-256 stored; 14-day absolute and 3-day idle expiry; all sessions
  revoked on password change, account disable and "log out everywhere";
* one person, one account: plus-addressing (ana+1@) and Gmail dots count as the same email; throwaway email
  domains are refused;
* every security-relevant event lands in the ``audit`` table (no passwords, no tokens).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import threading
import time
import unicodedata
from collections import OrderedDict, deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SESSION_DAYS = 14
SESSION_IDLE_DAYS = 3
LOCK_AFTER = 5  # failed log-ins from one network before that network is locked out of the account
LOCK_BASE_MIN = 15  # first lockout; doubles with each further failure
LOCK_MAX_S = 3600  # capped at 1 hour
FAIL_RESET_S = 86400  # a failure counter starts again after a quiet day
ACCOUNT_LOCK_AFTER = 50  # failures from all networks within a day before the whole account pauses for an hour
LOCKED_MSG = "Too many attempts. Please wait a while and try again."
AUDIT_KEEP_DAYS = 90  # the security log is pruned after this
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,190}\.[A-Za-z]{2,24}$")
_SCRYPT = dict(n=2 ** 14, r=8, p=1, dklen=64)

DISPOSABLE_DOMAINS = frozenset({
    "mailinator.com", "guerrillamail.com", "guerrillamail.net", "sharklasers.com", "10minutemail.com",
    "10minutemail.net", "temp-mail.org", "tempmail.com", "tempmail.net", "yopmail.com", "yopmail.net", "trashmail.com",
    "getnada.com", "dispostable.com", "maildrop.cc", "mailnesia.com", "throwawaymail.com", "fakeinbox.com",
    "mintemail.com", "mohmal.com", "emailondeck.com", "tempr.email", "discard.email", "spamgourmet.com", "moakt.com",
})
COMMON_PASSWORDS = frozenset({
    "password12", "password123", "password1234", "1234567890", "12345678910", "qwertyuiop", "qwerty1234",
    "qwerty12345", "1q2w3e4r5t", "iloveyou12", "letmein123", "welcome123", "admin12345", "abc1234567", "passw0rd12",
    "football12", "baseball12", "sunshine12", "princess12", "dragon1234", "monkey1234", "trustno1!!", "superman12",
    "starwars12", "computer12", "whatever12", "changeme12", "resurge123", "competitor", "0987654321", "1111111111",
    "aaaaaaaaaa", "asdfghjkl1", "zxcvbnm123", "password!!", "p@ssw0rd12", "qazwsxedc1",
})

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY AUTOINCREMENT, email TEXT UNIQUE NOT NULL, pw_hash TEXT NOT NULL,
  created_at REAL NOT NULL, is_admin INTEGER NOT NULL DEFAULT 0, disabled INTEGER NOT NULL DEFAULT 0,
  signup_ip TEXT, email_canonical TEXT, last_login REAL, password_changed REAL);
CREATE UNIQUE INDEX IF NOT EXISTS idx_users_canonical ON users(email_canonical);
CREATE TABLE IF NOT EXISTS used_owner_tokens(digest TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS sessions(
  token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL, created_at REAL NOT NULL, expires_at REAL NOT NULL,
  last_seen REAL);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);
CREATE TABLE IF NOT EXISTS jobs(
  run_id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, target TEXT NOT NULL, brief TEXT NOT NULL,
  status TEXT NOT NULL, created_at REAL NOT NULL, started_at REAL, finished_at REAL, error TEXT, ip TEXT,
  owner_key TEXT, restarts INTEGER NOT NULL DEFAULT 0,
  share_token TEXT,  -- set while the owner shares the report by link
  choices TEXT);  -- for an unclear name: the businesses it could mean (JSON), for the person to pick
CREATE INDEX IF NOT EXISTS idx_jobs_user ON jobs(user_id, created_at);
CREATE INDEX IF NOT EXISTS idx_jobs_owner ON jobs(owner_key, created_at);
CREATE TABLE IF NOT EXISTS usage(
  user_id INTEGER NOT NULL, kind TEXT NOT NULL, ts REAL NOT NULL);
CREATE INDEX IF NOT EXISTS idx_usage ON usage(user_id, kind, ts);
CREATE TABLE IF NOT EXISTS audit(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, event TEXT NOT NULL, user_id INTEGER, email TEXT,
  ip TEXT, detail TEXT);
CREATE INDEX IF NOT EXISTS idx_audit_ts ON audit(ts);
CREATE INDEX IF NOT EXISTS idx_audit_user ON audit(user_id, ts);
CREATE TABLE IF NOT EXISTS login_failures(
  key TEXT PRIMARY KEY, fails INTEGER NOT NULL, locked_until REAL NOT NULL, last_fail REAL NOT NULL);
CREATE TABLE IF NOT EXISTS feedback(
  run_id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, rating INTEGER NOT NULL, reasons TEXT NOT NULL,
  comment TEXT NOT NULL DEFAULT '', created_at REAL NOT NULL, updated_at REAL NOT NULL);
CREATE INDEX IF NOT EXISTS idx_feedback_user ON feedback(user_id, updated_at);
"""
MAX_RESTARTS = 2  # times a run interrupted by a server restart is resumed before it is given up


class AccountError(ValueError):
    """A user-facing problem (bad email, wrong password, limit reached); the message is safe to show."""


def _norm_pw(password: str) -> bytes:
    return unicodedata.normalize("NFKC", password or "").encode("utf-8")


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    key = hashlib.scrypt(_norm_pw(password), salt=salt, **_SCRYPT)
    return f"scrypt${salt.hex()}${key.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, salt_hex, key_hex = stored.split("$")
        if algo != "scrypt":
            return False
        key = hashlib.scrypt(_norm_pw(password), salt=bytes.fromhex(salt_hex), **_SCRYPT)
        return hmac.compare_digest(key.hex(), key_hex)
    except (ValueError, TypeError):
        return False


_DUMMY_HASH = hash_password("timing-equaliser")


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def normalise_email(email: str) -> str:
    return unicodedata.normalize("NFKC", email or "").strip().lower()


def canonical_email(email: str) -> str:
    """The identity behind an address: ana+test@x.com == ana@x.com; Gmail ignores dots and googlemail == gmail."""
    email = normalise_email(email)
    if "@" not in email:
        return email
    local, domain = email.rsplit("@", 1)
    local = local.split("+", 1)[0]
    if domain in ("gmail.com", "googlemail.com"):
        local, domain = local.replace(".", ""), "gmail.com"
    return f"{local}@{domain}"


def owner_key(email: str) -> str:
    """A stable, non-reversible key for one person's usage (survives account deletion, reveals no address)."""
    return hashlib.sha256(("resurge-usage|" + canonical_email(email)).encode()).hexdigest()


def blocked_email_domain(email: str) -> bool:
    extra = {d.strip().lower() for d in os.getenv("RESURGE_BLOCKED_EMAIL_DOMAINS", "").split(",") if d.strip()}
    domain = normalise_email(email).rsplit("@", 1)[-1]
    return any(domain == d or domain.endswith("." + d) for d in DISPOSABLE_DOMAINS | extra)


def check_password_strength(password: str, email: str = "") -> None:
    pw = unicodedata.normalize("NFKC", password or "")
    if len(pw) < 10:
        raise AccountError("Use at least 10 characters for your password.")
    if len(pw) > 200:
        raise AccountError("That password is too long.")
    low = pw.lower()
    if low in COMMON_PASSWORDS or len(set(low)) <= 2:
        raise AccountError("That password is too easy to guess. Choose another.")
    local = normalise_email(email).split("@", 1)[0]
    if len(local) >= 4 and local in low:
        raise AccountError("Don't use your email name in your password.")


@dataclass
class User:
    id: int
    email: str
    is_admin: bool
    signed_in_at: float = 0.0  # when this session's password log-in happened (0 when not read from a session)


class Accounts:
    def __init__(self, path: Path | str, owner_email: str = "") -> None:
        self.path = str(path)
        self.owner_email = normalise_email(owner_email)
        if self.owner_email and not EMAIL_RE.fullmatch(self.owner_email):
            raise ValueError("RESURGE_OWNER_EMAIL must contain a single email address.")
        self._lock = threading.Lock()
        self._db = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        with self._db:
            self._db.executescript("BEGIN IMMEDIATE;\n" + SCHEMA)
            columns = {row["name"] for row in self._db.execute("PRAGMA table_info(jobs)")}
            for column in ("share_token", "choices"):
                if column not in columns:
                    self._db.execute(f"ALTER TABLE jobs ADD COLUMN {column} TEXT")
            self._db.execute("CREATE INDEX IF NOT EXISTS idx_jobs_share ON jobs(share_token)")

    def _exec(self, sql: str, params: tuple = ()) -> sqlite3.Cursor:
        with self._lock:
            return self._db.execute(sql, params)

    def _one(self, sql: str, params: tuple = ()) -> sqlite3.Row | None:
        with self._lock:
            return self._db.execute(sql, params).fetchone()

    def _all(self, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._db.execute(sql, params).fetchall()

    def is_admin_address(self, email: str) -> bool:
        return bool(self.owner_email) and canonical_email(email) == canonical_email(self.owner_email)

    def _user(self, row: sqlite3.Row) -> User:
        # both: provisioned by the owner, and still listed in the config (removing it demotes at once)
        return User(id=row["id"], email=row["email"],
                    is_admin=bool(row["is_admin"]) and row["email"] == self.owner_email)

    # ------------------------------------------------------------------ audit
    def audit(self, event: str, *, user_id: int | None = None, email: str = "", ip: str = "", detail: str = "") -> None:
        self._exec("INSERT INTO audit(ts,event,user_id,email,ip,detail) VALUES(?,?,?,?,?,?)",
                   (time.time(), event, user_id, normalise_email(email)[:254], ip[:64], detail[:300]))

    def count_events(self, user_id: int, events: tuple[str, ...], since: float) -> int:
        marks = ",".join("?" for _ in events)
        return int(self._one(f"SELECT COUNT(*) AS n FROM audit WHERE user_id=? AND ts>? AND event IN ({marks})",
                             (user_id, since, *events))["n"])

    def recent_audit(self, limit: int = 50) -> list[dict]:
        return [dict(r) for r in self._all("SELECT * FROM audit ORDER BY id DESC LIMIT ?", (limit,))]

    def audit_counts(self, since: float) -> dict[str, int]:
        return {r["event"]: int(r["n"]) for r in self._all("SELECT event, COUNT(*) AS n FROM audit WHERE ts>? "
                                                            "GROUP BY event", (since,))}

    # ------------------------------------------------------------------ users
    def create_user(self, email: str, password: str, ip: str = "") -> User:
        email = normalise_email(email)
        if not EMAIL_RE.match(email):
            raise AccountError("Enter a valid email address.")
        if blocked_email_domain(email):
            raise AccountError("Please use a permanent email address.")
        check_password_strength(password, email)
        if self.is_admin_address(email):  # reserved for owner setup
            hash_password(password)  # the same work as for a taken address, so timing can't single out the admin's
            self.audit("signup_reserved", email=email, ip=ip)
            raise AccountError("We couldn't create an account with that email. If you already have one, log in.")
        is_admin = 0
        try:
            cur = self._exec("INSERT INTO users(email,email_canonical,pw_hash,created_at,is_admin,signup_ip,password_changed) "
                             "VALUES(?,?,?,?,?,?,?)", (email, canonical_email(email), hash_password(password),
                                                       time.time(), is_admin, ip, time.time()))
        except sqlite3.IntegrityError as e:  # same email, or the same person behind a +alias / dotted Gmail
            self.audit("signup_duplicate", email=email, ip=ip)
            raise AccountError("We couldn't create an account with that email. If you already have one, log in.") from e
        self.audit("signup", user_id=int(cur.lastrowid), email=email, ip=ip)
        return User(id=int(cur.lastrowid), email=email, is_admin=bool(is_admin))

    @staticmethod
    def _fail_key(email: str, ip: str) -> str:
        return hashlib.sha256(f"{canonical_email(email)}|{ip}".encode()).hexdigest()

    @staticmethod
    def _account_key(email: str) -> str:
        # one counter per address across all networks, kept for unknown addresses too, so its lock never tells a real
        # account from an unknown one
        return hashlib.sha256(f"account|{canonical_email(email)}".encode()).hexdigest()

    def _count_failure(self, key: str, now: float) -> int:
        """Add one failure to ``key`` and return the new count, in a single statement so parallel failures all count.
        A count whose last failure is older than a quiet day starts again."""
        rows = self._all("INSERT INTO login_failures(key,fails,locked_until,last_fail) VALUES(?,1,0,?) ON CONFLICT(key) "
                         "DO UPDATE SET fails=CASE WHEN login_failures.last_fail>? THEN login_failures.fails+1 ELSE 1 END,"
                         " last_fail=excluded.last_fail RETURNING fails", (key, now, now - FAIL_RESET_S))
        return int(rows[0]["fails"])

    def _lock_key(self, key: str, until: float, *, reset: bool = False) -> None:
        self._exec("UPDATE login_failures SET locked_until=?" + (", fails=0" if reset else "") + " WHERE key=?",
                   (until, key))

    def authenticate(self, email: str, password: str, ip: str = "") -> User:
        """Check a log-in. Every refusal reads the same whether or not the account exists."""
        email = normalise_email(email)
        now = time.time()
        key, account = self._fail_key(email, ip), self._account_key(email)
        locks = self._all("SELECT locked_until FROM login_failures WHERE key IN (?,?)", (key, account))
        row = self._one("SELECT * FROM users WHERE email=?", (email,))
        if any(r["locked_until"] > now for r in locks):
            verify_password(password, _DUMMY_HASH)  # same work either way
            self.audit("login_locked", user_id=row["id"] if row else None, email=email, ip=ip)
            raise AccountError(LOCKED_MSG)
        if not row or not verify_password(password, row["pw_hash"]):
            if not row:
                verify_password(password, _DUMMY_HASH)  # same work whether or not the account exists
            fails = self._count_failure(key, now)  # this network
            if fails >= LOCK_AFTER:
                self._lock_key(key, now + min(LOCK_MAX_S, LOCK_BASE_MIN * 60 * 2 ** (fails - LOCK_AFTER)))
            total = self._count_failure(account, now)  # all networks: a ceiling against spread-out guessing
            locked = now + LOCK_MAX_S if total >= ACCOUNT_LOCK_AFTER else 0.0
            if locked:
                self._lock_key(account, locked, reset=True)
                self.audit("lockout", user_id=row["id"] if row else None, email=email, ip=ip,
                           detail=f"{total} failures today")
            self.audit("login_failed", user_id=row["id"] if row else None, email=email, ip=ip,
                       detail="" if row else "unknown account")
            raise AccountError("Wrong email or password.")
        if row["disabled"]:
            self.audit("login_disabled", user_id=row["id"], email=email, ip=ip)
            raise AccountError("This account is disabled.")
        self._exec("DELETE FROM login_failures WHERE key IN (?,?)", (key, account))
        self._exec("UPDATE users SET last_login=? WHERE id=?", (now, row["id"]))
        self.audit("login", user_id=row["id"], email=email, ip=ip)
        return self._user(row)

    def set_owner_password(self, password: str, *, setup_digest: str | None = None, ip: str = "") -> User:
        """Set the configured owner's password and consume its setup token atomically."""
        email = self.owner_email
        if not email:
            raise AccountError("Configure RESURGE_OWNER_EMAIL first.")
        check_password_strength(password, email)
        pw_hash = hash_password(password)
        now = time.time()
        with self._lock:
            db = self._db
            db.execute("BEGIN IMMEDIATE")
            try:
                if setup_digest is not None:
                    used = db.execute("INSERT OR IGNORE INTO used_owner_tokens(digest) VALUES(?)", (setup_digest,))
                    if not used.rowcount:
                        raise AccountError("This setup token has already been used.")
                row = db.execute("SELECT id FROM users WHERE email_canonical=?", (canonical_email(email),)).fetchone()
                if row:
                    uid = int(row["id"])
                    db.execute("UPDATE users SET email=?, pw_hash=?, is_admin=1, disabled=0, password_changed=? "
                               "WHERE id=?", (email, pw_hash, now, uid))
                    db.execute("DELETE FROM sessions WHERE user_id=?", (uid,))
                    db.execute("DELETE FROM login_failures WHERE key IN (?,?)",
                               (self._account_key(email), self._fail_key(email, ip)))
                else:
                    cur = db.execute("INSERT INTO users(email,email_canonical,pw_hash,created_at,is_admin,signup_ip,"
                                     "password_changed) VALUES(?,?,?,?,1,?,?)",
                                     (email, canonical_email(email), pw_hash, now, ip, now))
                    uid = int(cur.lastrowid)
                db.execute("INSERT INTO audit(ts,event,user_id,email,ip) VALUES(?,'admin_set',?,?,?)",
                           (now, uid, email, ip))
                db.execute("COMMIT")
            except BaseException:
                db.execute("ROLLBACK")
                raise
        return User(id=uid, email=email, is_admin=True)

    def get_user(self, user_id: int) -> User | None:
        row = self._one("SELECT * FROM users WHERE id=? AND disabled=0", (user_id,))
        return self._user(row) if row else None

    def list_users(self, limit: int = 200) -> list[dict]:
        users = [dict(r) for r in self._all("SELECT id,email,created_at,is_admin,disabled,last_login,signup_ip FROM users "
                                            "ORDER BY created_at DESC LIMIT ?", (limit,))]
        now = time.time()
        for u in users:  # failures and lock come from the account-wide counter the log-in check itself uses
            u["is_admin"] = bool(u["is_admin"]) and u["email"] == self.owner_email
            rec = self._one("SELECT fails, locked_until, last_fail FROM login_failures WHERE key=?",
                            (self._account_key(u["email"]),))
            u["failed_logins"] = int(rec["fails"]) if rec and rec["last_fail"] > now - FAIL_RESET_S else 0
            u["locked_until"] = float(rec["locked_until"]) if rec else 0.0
        return users

    def count_users(self) -> int:
        return int(self._one("SELECT COUNT(*) AS n FROM users")["n"])

    def signups_from_ip(self, ip: str, since: float) -> int:
        return int(self._one("SELECT COUNT(*) AS n FROM audit WHERE event='signup' AND ip=? AND ts>?", (ip, since))["n"])

    def change_password(self, user_id: int, current: str, new: str, ip: str = "") -> None:
        row = self._one("SELECT * FROM users WHERE id=?", (user_id,))
        if not row or not verify_password(current, row["pw_hash"]):
            self.audit("password_change_failed", user_id=user_id, ip=ip)
            raise AccountError("Your current password is not correct.")
        if current == new:
            raise AccountError("Choose a password you have not used here before.")
        check_password_strength(new, row["email"])
        self._exec("UPDATE users SET pw_hash=?, password_changed=? WHERE id=?", (hash_password(new), time.time(), user_id))
        self.revoke_sessions(user_id)
        self.audit("password_changed", user_id=user_id, email=row["email"], ip=ip)

    def set_disabled(self, user_id: int, disabled: bool, by: str = "", ip: str = "") -> None:
        row = self._one("SELECT email FROM users WHERE id=?", (user_id,))
        self._exec("UPDATE users SET disabled=? WHERE id=?", (1 if disabled else 0, user_id))
        if disabled:
            self.revoke_sessions(user_id)
        # admin action: who did it (email, ip) and to whom (user id and address)
        self.audit("admin_disabled_user" if disabled else "admin_enabled_user", user_id=user_id, email=by, ip=ip,
                   detail=f"account {row['email'] if row else user_id}")

    def delete_user(self, user_id: int, password: str, ip: str = "") -> list[str]:
        """Delete the account and its records; returns the run ids whose report files should be removed."""
        row = self._one("SELECT * FROM users WHERE id=?", (user_id,))
        if not row or not verify_password(password, row["pw_hash"]):
            raise AccountError("Your password is not correct.")
        runs = [r["run_id"] for r in self._all("SELECT run_id FROM jobs WHERE user_id=?", (user_id,))]
        # the jobs stay as anonymous usage records (no owner, no company, no brief), so the daily limits still count
        # them; queued and running ones are cancelled
        self._exec("UPDATE jobs SET user_id=0, target='', brief='{}', error=NULL, share_token=NULL, choices=NULL, status=CASE WHEN status IN "
                   "('done','failed') THEN status ELSE 'cancelled' END WHERE user_id=?", (user_id,))
        self._exec("UPDATE usage SET user_id=? WHERE user_id=?", (-user_id, user_id))
        for sql in ("DELETE FROM sessions WHERE user_id=?", "DELETE FROM feedback WHERE user_id=?",
                    "DELETE FROM users WHERE id=?"):
            self._exec(sql, (user_id,))
        self.audit("account_deleted", user_id=user_id, ip=ip, detail=f"{len(runs)} analyses removed")
        return runs

    def delete_job(self, user_id: int, run_id: str, ip: str = "") -> str | None:
        """Delete one of the user's analyses; returns its status before deletion, or None if it isn't theirs. Like
        account deletion, the row stays as an anonymous usage record (no owner, company or brief), so the daily
        limits, which count by email and network, still count it; a queued or running one is cancelled."""
        row = self._one("SELECT status FROM jobs WHERE run_id=? AND user_id=? AND status!='checking'", (run_id, user_id))
        if not row:
            return None
        self._exec("UPDATE jobs SET user_id=0, target='', brief='{}', error=NULL, share_token=NULL, choices=NULL, status=CASE WHEN status IN "
                   "('done','failed') THEN status ELSE 'cancelled' END WHERE run_id=?", (run_id,))
        self._exec("DELETE FROM feedback WHERE run_id=?", (run_id,))
        self.audit("analysis_deleted", user_id=user_id, ip=ip, detail=run_id)
        return row["status"]

    def stop_job(self, user_id: int, run_id: str, ip: str = "") -> str | None:
        """Stop a queued or running analysis and keep nothing of it; returns its status, or None if it isn't theirs or
        has already finished. A queued one never used anything, so its row goes and it does not count toward the daily
        limits. A running one has used the free quota, so it stays counted, but only as a bare row under a new random
        id: no owner, company, brief or id with the company's name in it. The line that recorded its start goes too."""
        row = self._one("SELECT status FROM jobs WHERE run_id=? AND user_id=? AND status IN ('queued','running')",
                        (run_id, user_id))
        if not row:
            return None
        if row["status"] == "queued":
            self._exec("DELETE FROM jobs WHERE run_id=?", (run_id,))
        else:
            self._exec("UPDATE jobs SET run_id=?, user_id=0, target='', brief='{}', error=NULL, share_token=NULL, "
                       "status='cancelled' WHERE run_id=?", ("stopped-" + secrets.token_hex(8), run_id))
        self._exec("DELETE FROM feedback WHERE run_id=?", (run_id,))
        self._exec("DELETE FROM audit WHERE event='analysis_started' AND user_id=? AND detail LIKE ? ESCAPE '\\'",
                   (user_id, run_id.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + " %"))
        self.audit("analysis_stopped", user_id=user_id, ip=ip)
        return row["status"]

    # --------------------------------------------------------------- sessions
    def create_session(self, user_id: int, password_checked_at: float | None = None) -> str:
        """A new session for an enabled account. For a log-in, ``password_checked_at`` is when the password check
        began: if the password changed after that, no session is made, so a log-in with the old password that races a
        password change can't outlive it."""
        token = secrets.token_urlsafe(32)
        now = time.time()
        cur = self._exec("INSERT INTO sessions(token_hash,user_id,created_at,expires_at,last_seen) SELECT ?,?,?,?,? "
                         "WHERE EXISTS (SELECT 1 FROM users WHERE id=? AND disabled=0 AND COALESCE(password_changed,0)<=?)",
                         (_token_hash(token), user_id, now, now + SESSION_DAYS * 86400, now, user_id,
                          now if password_checked_at is None else password_checked_at))
        if cur.rowcount != 1:
            raise AccountError("Your password was just changed. Please log in again.")
        return token

    def session_user(self, token: str | None) -> User | None:
        if not token or len(token) > 100:
            return None
        th = _token_hash(token)
        row = self._one("SELECT user_id, created_at, expires_at, last_seen FROM sessions WHERE token_hash=?", (th,))
        now = time.time()
        if not row or row["expires_at"] < now or (row["last_seen"] or 0) < now - SESSION_IDLE_DAYS * 86400:
            if row:
                self._exec("DELETE FROM sessions WHERE token_hash=?", (th,))
            return None
        if now - (row["last_seen"] or 0) > 300:  # refresh the idle clock at most every 5 minutes
            self._exec("UPDATE sessions SET last_seen=? WHERE token_hash=?", (now, th))
        user = self.get_user(row["user_id"])
        if user:
            user.signed_in_at = row["created_at"]
        return user

    def end_session(self, token: str | None) -> None:
        if token:
            self._exec("DELETE FROM sessions WHERE token_hash=?", (_token_hash(token),))

    def revoke_sessions(self, user_id: int, keep_token: str | None = None) -> None:
        if keep_token:
            self._exec("DELETE FROM sessions WHERE user_id=? AND token_hash!=?", (user_id, _token_hash(keep_token)))
        else:
            self._exec("DELETE FROM sessions WHERE user_id=?", (user_id,))

    def purge_expired_sessions(self) -> None:
        now = time.time()
        self._exec("DELETE FROM sessions WHERE expires_at<? OR last_seen<?", (now, now - SESSION_IDLE_DAYS * 86400))
        # the security log is kept for a limited time (privacy page); failure counters reset after a quiet day
        self._exec("DELETE FROM audit WHERE ts<?", (now - AUDIT_KEEP_DAYS * 86400,))
        self._exec("DELETE FROM login_failures WHERE last_fail<? AND locked_until<?", (now - FAIL_RESET_S, now))

    # ------------------------------------------------------------------- jobs
    def add_job(self, run_id: str, user_id: int, target: str, brief: dict, ip: str = "", status: str = "queued",
                owner: str | None = None) -> None:
        if owner is None:
            row = self._one("SELECT email FROM users WHERE id=?", (user_id,))
            owner = owner_key(row["email"]) if row else ""
        self._exec("INSERT INTO jobs(run_id,user_id,target,brief,status,created_at,ip,owner_key) VALUES(?,?,?,?,?,?,?,?)",
                   (run_id, user_id, target, json.dumps(brief), status, time.time(), ip, owner))

    def reserve_job(self, run_id: str, user: User, target: str, brief: dict, ip: str, *, per_user: int, per_ip: int,
                    total: int, max_queue: int) -> str | dict | None:
        """Check every limit and record the job as ``checking`` in one step, so parallel requests cannot all pass the
        checks before any of them is counted. Returns ``None`` (reserved), a limit name, or the duplicate job."""
        since, owner = start_of_day(), owner_key(user.email)
        with self._lock:
            def n(sql: str, params: tuple) -> int:
                return int(self._db.execute(sql, params).fetchone()[0])

            dup = self._db.execute("SELECT * FROM jobs WHERE user_id=? AND lower(target)=lower(?) AND status IN "
                                   "('checking','queued','running') AND created_at>? ORDER BY created_at DESC LIMIT 1",
                                   (user.id, target, time.time() - 600)).fetchone()
            if dup:
                return dict(dup)
            if not user.is_admin:
                # an unclear name only used a few searches and needs the person's answer: it doesn't count
                if n("SELECT COUNT(*) FROM jobs WHERE created_at>? AND status!='unclear'", (since,)) >= total:
                    return "total"
                if n("SELECT COUNT(*) FROM jobs WHERE created_at>? AND owner_key=? AND status!='unclear'", (since, owner)) >= per_user:
                    return "user"
                if n("SELECT COUNT(*) FROM jobs WHERE created_at>? AND ip=? AND status!='unclear'", (since, ip)) >= per_ip:
                    return "ip"
                if n("SELECT COUNT(*) FROM jobs WHERE status IN ('checking','queued')", ()) >= max_queue:
                    return "queue"
            self._db.execute("INSERT INTO jobs(run_id,user_id,target,brief,status,created_at,ip,owner_key) "
                             "VALUES(?,?,?,?,?,?,?,?)",
                             (run_id, user.id, target, json.dumps(brief), "checking", time.time(), ip, owner))
        return None

    def confirm_job(self, run_id: str) -> bool:
        """Move a reservation that passed the checks into the queue; False if it is gone (account deleted)."""
        return self._exec("UPDATE jobs SET status='queued' WHERE run_id=? AND status='checking'", (run_id,)).rowcount == 1

    def forget_unclear(self, run_id: str) -> None:
        """Remove an analysis whose name was unclear once the person has picked the business they meant."""
        self._exec("DELETE FROM jobs WHERE run_id=? AND status='unclear'", (run_id,))

    def drop_job(self, run_id: str) -> None:
        """Forget a reservation the guardrails refused (it never ran, so it does not count)."""
        self._exec("DELETE FROM jobs WHERE run_id=? AND status='checking'", (run_id,))

    def _job_columns(self) -> set[str]:
        if not getattr(self, "_job_cols", None):
            self._job_cols = {r["name"] for r in self._db.execute("PRAGMA table_info(jobs)")}
        return self._job_cols

    def set_job(self, run_id: str, **fields: Any) -> None:
        bad = set(fields) - self._job_columns()
        if bad:  # column names go into the SQL text, so only real columns may pass
            raise ValueError(f"unknown job fields: {sorted(bad)}")
        cols = ", ".join(f"{k}=?" for k in fields)
        self._exec(f"UPDATE jobs SET {cols} WHERE run_id=?", (*fields.values(), run_id))

    def job(self, run_id: str) -> dict | None:
        row = self._one("SELECT * FROM jobs WHERE run_id=?", (run_id,))
        return dict(row) if row else None

    def jobs_for(self, user_id: int, limit: int = 50) -> list[dict]:
        return [dict(r) for r in self._all("SELECT * FROM jobs WHERE user_id=? AND status!='checking' "
                                           "ORDER BY created_at DESC LIMIT ?", (user_id, limit))]

    def finished_run_ids(self) -> list[str]:
        return [row["run_id"] for row in self._all(
            "SELECT run_id FROM jobs WHERE user_id!=0 AND status='done' ORDER BY finished_at DESC"
        )]

    def all_jobs(self, limit: int = 100) -> list[dict]:
        return [dict(r) for r in self._all("SELECT * FROM jobs WHERE user_id!=0 ORDER BY created_at DESC LIMIT ?",
                                           (limit,))]

    # --------------------------------------------------------------- feedback
    def set_feedback(self, run_id: str, user_id: int, rating: int, reasons: list[str], comment: str) -> None:
        """One rating per report; rating again replaces it."""
        now = time.time()
        self._exec("INSERT INTO feedback(run_id,user_id,rating,reasons,comment,created_at,updated_at) "
                   "VALUES(?,?,?,?,?,?,?) ON CONFLICT(run_id) DO UPDATE SET rating=excluded.rating, "
                   "reasons=excluded.reasons, comment=excluded.comment, updated_at=excluded.updated_at",
                   (run_id, user_id, rating, json.dumps(reasons), comment, now, now))

    @staticmethod
    def _feedback(row: sqlite3.Row) -> dict:
        out = dict(row)
        out["reasons"] = json.loads(out.get("reasons") or "[]")
        return out

    def feedback_for(self, run_id: str) -> dict | None:
        row = self._one("SELECT * FROM feedback WHERE run_id=?", (run_id,))
        return self._feedback(row) if row else None

    def feedback_history(self, user_id: int, limit: int = 8) -> list[dict]:
        """The person's latest ratings with the company each report was about (newest first)."""
        rows = self._all("SELECT f.*, j.target FROM feedback f JOIN jobs j ON j.run_id=f.run_id "
                         "WHERE f.user_id=? ORDER BY f.updated_at DESC LIMIT ?", (user_id, limit))
        return [self._feedback(r) for r in rows]

    def all_feedback(self) -> list[dict]:
        rows = self._all("SELECT f.*, j.target, u.email FROM feedback f LEFT JOIN jobs j ON j.run_id=f.run_id "
                         "LEFT JOIN users u ON u.id=f.user_id ORDER BY f.updated_at DESC")
        return [self._feedback(r) for r in rows]

    def stats_jobs(self) -> list[dict]:
        """Every job ever recorded, for the admin usage charts (no IP addresses)."""
        return [dict(r) for r in self._all("SELECT run_id, user_id, target, brief, status, created_at, started_at, "
                                           "finished_at, error FROM jobs ORDER BY created_at")]

    def running_jobs(self) -> list[dict]:
        return [dict(r) for r in self._all("SELECT * FROM jobs WHERE status='running' ORDER BY started_at")]

    def queued_jobs(self) -> list[dict]:
        return [dict(r) for r in self._all("SELECT * FROM jobs WHERE status='queued' ORDER BY created_at")]

    def queue_position(self, run_id: str) -> int:
        job = self.job(run_id)
        if not job or job["status"] != "queued":
            return 0
        return int(self._one("SELECT COUNT(*) AS n FROM jobs WHERE status='queued' AND created_at<=?",
                             (job["created_at"],))["n"])

    def recover_after_restart(self) -> list[dict]:
        """Jobs that were running when the server stopped go back in the queue and resume from their last finished
        step (pipeline.graph). One interrupted more than MAX_RESTARTS times (it may be what crashes the server) fails.
        Queued jobs stay queued, in their original order."""
        self._exec("UPDATE jobs SET status='failed', error='Interrupted by a server restart. Please start it again.', "
                   "finished_at=? WHERE status='running' AND restarts>=?", (time.time(), MAX_RESTARTS))
        self._exec("UPDATE jobs SET status='queued', restarts=restarts+1 WHERE status='running'")
        self._exec("DELETE FROM jobs WHERE status='checking'")  # never got past the request checks
        return self.queued_jobs()

    def jobs_since(self, since: float, user_id: int | None = None, ip: str | None = None,
                   email: str | None = None) -> int:
        sql, params = "SELECT COUNT(*) AS n FROM jobs WHERE created_at>? AND status!='unclear'", [since]
        if email is not None:
            sql += " AND owner_key=?"
            params.append(owner_key(email))
        if user_id is not None:
            sql += " AND user_id=?"
            params.append(user_id)
        if ip is not None:
            sql += " AND ip=?"
            params.append(ip)
        return int(self._one(sql, tuple(params))["n"])

    # ------------------------------------------------------------------ usage
    def set_share(self, user_id: int, run_id: str, on: bool, ip: str = "") -> str | None:
        """Turn the share link of the person's own finished report on or off. Returns the link's token ("" when
        off), or None when it is not theirs or not finished. Turning it on again later gives a new link, so an
        old one stays dead."""
        row = self._one("SELECT share_token FROM jobs WHERE run_id=? AND user_id=? AND status='done'", (run_id, user_id))
        if not row:
            return None
        token = (row["share_token"] or secrets.token_urlsafe(24)) if on else None
        self._exec("UPDATE jobs SET share_token=? WHERE run_id=?", (token, run_id))
        if bool(token) != bool(row["share_token"]):
            self.audit("share_on" if on else "share_off", user_id=user_id, ip=ip, detail=run_id)
        return token or ""

    def shared_job(self, token: str) -> dict | None:
        """The finished report a share link points to. A deleted report or account has no token left."""
        if not token:
            return None
        row = self._one("SELECT * FROM jobs WHERE share_token=? AND status='done' AND user_id!=0", (token,))
        return dict(row) if row else None

    def previous_run(self, user_id: int, target: str, before_run: str) -> str:
        """The person's latest finished report on the same company, other than ``before_run`` ("" if none)."""
        row = self._one("SELECT run_id FROM jobs WHERE user_id=? AND lower(target)=lower(?) AND status='done' "
                        "AND run_id!=? ORDER BY created_at DESC LIMIT 1", (user_id, target, before_run))
        return row["run_id"] if row else ""

    def record_usage(self, user_id: int, kind: str) -> None:
        self._exec("INSERT INTO usage(user_id,kind,ts) VALUES(?,?,?)", (user_id, kind, time.time()))

    def usage_since(self, user_id: int, kind: str, since: float) -> int:
        return int(self._one("SELECT COUNT(*) AS n FROM usage WHERE user_id=? AND kind=? AND ts>?",
                             (user_id, kind, since))["n"])


class RateLimiter:
    """In-memory sliding-window limiter for log-in and sign-up attempts (per IP and per email)."""

    MAX_KEYS = 50_000

    def __init__(self) -> None:
        self._hits: OrderedDict[str, deque[float]] = OrderedDict()
        self._lock = threading.Lock()

    def hit(self, key: str, limit: int, window_s: float) -> bool:
        """Record an attempt; False when the key is over its limit. Memory is bounded by dropping the least recently
        used keys (constant time per call, even under a flood of distinct keys)."""
        now = time.time()
        with self._lock:
            q = self._hits.get(key)
            if q is None:
                q = self._hits[key] = deque()
            else:
                self._hits.move_to_end(key)
            while q and q[0] < now - window_s:
                q.popleft()
            if len(q) >= limit:
                return False
            q.append(now)
            while len(self._hits) > self.MAX_KEYS:
                self._hits.popitem(last=False)
            return True


class TokenBucket:
    """Per-key token bucket for the general request limit: ``burst`` requests at once, then ``rate`` per second.
    Unlike RateLimiter it keeps two numbers per key whatever the limit, so a flood costs no memory per request."""

    MAX_KEYS = 50_000

    def __init__(self, burst: int, rate: float) -> None:
        self.burst, self.rate = float(burst), float(rate)
        self._state: OrderedDict[str, tuple[float, float]] = OrderedDict()
        self._lock = threading.Lock()

    def take(self, key: str) -> float:
        """Spend one token. Returns 0 when allowed, else the seconds until the next token."""
        now = time.monotonic()
        with self._lock:
            tokens, last = self._state.pop(key, (self.burst, now))
            tokens = min(self.burst, tokens + (now - last) * self.rate)
            allowed = tokens >= 1
            self._state[key] = (tokens - 1 if allowed else tokens, now)
            while len(self._state) > self.MAX_KEYS:
                self._state.popitem(last=False)
        return 0.0 if allowed else (1 - tokens) / self.rate


def start_of_day(now: float | None = None) -> float:
    """Midnight UTC today (daily limits reset at 00:00 UTC)."""
    now = time.time() if now is None else now
    return now - (now % 86400)


__all__ = ["AccountError", "Accounts", "RateLimiter", "User", "blocked_email_domain", "canonical_email",
           "check_password_strength", "hash_password", "normalise_email", "owner_key", "start_of_day",
           "verify_password"]
