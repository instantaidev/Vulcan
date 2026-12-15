"""SQLite implementation of UserRepository, OtpRepository, PersonaRepository and AuditLog.

One file, one shared connection guarded by a lock (20 users; WAL mode for a file database). The repositories
are facets of the store (`store.users`, `store.otp`, `store.personas`, `store.audit`) because
the ports share method names. Parameterised queries only. The schema is versioned with PRAGMA user_version and created on first use.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path

from ..models import AuditEvent, OtpChallenge, ResetToken, User

SCHEMA_VERSION = 5

# Migrations after the first schema, applied in order. Index i upgrades version i+1 to i+2.
_MIGRATIONS = [
    "ALTER TABLE sessions ADD COLUMN data_source TEXT",
    "ALTER TABLE users ADD COLUMN designation TEXT; ALTER TABLE users ADD COLUMN prefs TEXT",
    "ALTER TABLE users ADD COLUMN source TEXT; ALTER TABLE users ADD COLUMN directory_departments TEXT; "
    "ALTER TABLE users ADD COLUMN password_issued_by TEXT",
    "ALTER TABLE users ADD COLUMN session_version INTEGER NOT NULL DEFAULT 0",  # sessions are signed cookies now
]

_SCHEMA = """
CREATE TABLE users (
    id TEXT PRIMARY KEY, email TEXT NOT NULL UNIQUE, display_name TEXT NOT NULL, persona_id TEXT NOT NULL,
    password_hash TEXT, scope TEXT, is_admin INTEGER NOT NULL DEFAULT 0, disabled INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);
CREATE INDEX idx_users_email ON users(email);
CREATE TABLE password_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT NOT NULL, password_hash TEXT NOT NULL, created_at REAL NOT NULL
);
CREATE INDEX idx_password_history_user ON password_history(user_id);
CREATE TABLE sessions (
    id TEXT PRIMARY KEY, token_hash TEXT NOT NULL UNIQUE, user_id TEXT NOT NULL, created_at REAL NOT NULL,
    last_seen REAL NOT NULL, idle_expires_at REAL NOT NULL, absolute_expires_at REAL NOT NULL,
    remember INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX idx_sessions_token ON sessions(token_hash);
CREATE INDEX idx_sessions_user ON sessions(user_id);
CREATE TABLE otp_challenges (
    id TEXT PRIMARY KEY, user_id TEXT NOT NULL, code_hmac TEXT NOT NULL, created_at REAL NOT NULL,
    expires_at REAL NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, consumed INTEGER NOT NULL DEFAULT 0,
    cancelled INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX idx_otp_user ON otp_challenges(user_id);
CREATE TABLE reset_tokens (
    id TEXT PRIMARY KEY, token_hash TEXT NOT NULL UNIQUE, user_id TEXT NOT NULL, challenge_id TEXT NOT NULL,
    created_at REAL NOT NULL, expires_at REAL NOT NULL, used INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX idx_reset_user ON reset_tokens(user_id);
CREATE TABLE lockout_clears (email TEXT PRIMARY KEY, at REAL NOT NULL);
CREATE TABLE personas (id TEXT PRIMARY KEY, data TEXT NOT NULL);
CREATE TABLE auth_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL, event TEXT NOT NULL, outcome TEXT NOT NULL,
    user_id TEXT, identifier_hash TEXT, ip TEXT, user_agent TEXT, detail TEXT NOT NULL DEFAULT '{}'
);
"""


class SqliteStore:
    def __init__(self, path: str = ":memory:"):
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        if path != ":memory:":
            self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA foreign_keys=ON")
        self._migrate()
        self.users = _Users(self)
        self.otp = _Otp(self)
        self.personas = _Personas(self)
        self.audit = _Audit(self)

    def _migrate(self) -> None:
        with self._lock:
            version = self._db.execute("PRAGMA user_version").fetchone()[0]
            if version > SCHEMA_VERSION:
                raise RuntimeError(f"Database schema {version} is newer than this code ({SCHEMA_VERSION}).")
            if version == 0:
                self._db.executescript(_SCHEMA)
                version = 1
            for target in range(version + 1, SCHEMA_VERSION + 1):
                self._db.executescript(_MIGRATIONS[target - 2])
            self._db.execute(f"PRAGMA user_version={SCHEMA_VERSION}")

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def _run(self, sql: str, args: tuple = ()) -> sqlite3.Cursor:
        with self._lock:
            return self._db.execute(sql, args)

    def _one(self, sql: str, args: tuple = ()) -> sqlite3.Row | None:
        with self._lock:
            return self._db.execute(sql, args).fetchone()

    def _all(self, sql: str, args: tuple = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._db.execute(sql, args).fetchall()

    # ---- users ----------------------------------------------------------------------------------
    @staticmethod
    def _user(r: sqlite3.Row | None) -> User | None:
        if r is None:
            return None
        return User(id=r["id"], email=r["email"], display_name=r["display_name"], persona_id=r["persona_id"],
                    password_hash=r["password_hash"], scope=json.loads(r["scope"]) if r["scope"] else None,
                    is_admin=bool(r["is_admin"]), disabled=bool(r["disabled"]), created_at=r["created_at"],
                    designation=r["designation"], prefs=json.loads(r["prefs"]) if r["prefs"] else None,
                    source=r["source"],
                    directory_departments=json.loads(r["directory_departments"]) if r["directory_departments"] is not None else None,
                    password_issued_by=r["password_issued_by"], session_version=r["session_version"] or 0)

    def add_user(self, user: User) -> None:
        self._run("INSERT INTO users (id,email,display_name,persona_id,password_hash,scope,is_admin,disabled,created_at,"
                  "source,directory_departments,password_issued_by) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                  (user.id, user.email, user.display_name, user.persona_id, user.password_hash,
                   json.dumps(user.scope) if user.scope else None, int(user.is_admin), int(user.disabled),
                   user.created_at, user.source,
                   json.dumps(user.directory_departments) if user.directory_departments is not None else None,
                   user.password_issued_by))

    def get_user(self, user_id: str) -> User | None:
        return self._user(self._one("SELECT * FROM users WHERE id=?", (user_id,)))

    def get_user_by_email(self, email: str) -> User | None:
        return self._user(self._one("SELECT * FROM users WHERE email=?", (email,)))

    def list_users(self) -> list[User]:
        return [self._user(r) for r in self._all("SELECT * FROM users ORDER BY email")]

    def update_user(self, user: User) -> None:
        self._run("UPDATE users SET email=?,display_name=?,persona_id=?,password_hash=?,scope=?,is_admin=?,disabled=?,"
                  "designation=?,prefs=?,source=?,directory_departments=?,password_issued_by=? WHERE id=?",
                  (user.email, user.display_name, user.persona_id, user.password_hash,
                   json.dumps(user.scope) if user.scope else None, int(user.is_admin), int(user.disabled),
                   user.designation, json.dumps(user.prefs) if user.prefs else None, user.source,
                   json.dumps(user.directory_departments) if user.directory_departments is not None else None,
                   user.password_issued_by, user.id))

    def password_history(self, user_id: str, limit: int) -> list[str]:
        rows = self._all("SELECT password_hash FROM password_history WHERE user_id=? ORDER BY id DESC LIMIT ?",
                         (user_id, limit))
        return [r["password_hash"] for r in rows]

    def add_password_history(self, user_id: str, password_hash: str, at: float) -> None:
        self._run("INSERT INTO password_history (user_id,password_hash,created_at) VALUES (?,?,?)",
                  (user_id, password_hash, at))

    def bump_session_version(self, user_id: str) -> int:
        self._run("UPDATE users SET session_version = session_version + 1 WHERE id=?", (user_id,))
        r = self._one("SELECT session_version FROM users WHERE id=?", (user_id,))
        return r["session_version"] if r else 0

    def mark_lockout_cleared(self, email: str, at: float) -> None:
        self._run("INSERT INTO lockout_clears (email,at) VALUES (?,?) ON CONFLICT(email) DO UPDATE SET at=excluded.at",
                  (email, at))

    def lockout_cleared_at(self, email: str) -> float | None:
        r = self._one("SELECT at FROM lockout_clears WHERE email=?", (email,))
        return r["at"] if r else None

    # ---- otp ------------------------------------------------------------------------------------
    @staticmethod
    def _challenge(r: sqlite3.Row | None) -> OtpChallenge | None:
        if r is None:
            return None
        return OtpChallenge(id=r["id"], user_id=r["user_id"], code_hmac=r["code_hmac"], created_at=r["created_at"],
                            expires_at=r["expires_at"], attempts=r["attempts"], consumed=bool(r["consumed"]),
                            cancelled=bool(r["cancelled"]))

    def add_challenge(self, c: OtpChallenge) -> None:
        self._run("INSERT INTO otp_challenges (id,user_id,code_hmac,created_at,expires_at,attempts,consumed,cancelled)"
                  " VALUES (?,?,?,?,?,?,?,?)",
                  (c.id, c.user_id, c.code_hmac, c.created_at, c.expires_at, c.attempts, int(c.consumed),
                   int(c.cancelled)))

    def active_challenge_for_user(self, user_id: str) -> OtpChallenge | None:
        return self._challenge(self._one(
            "SELECT * FROM otp_challenges WHERE user_id=? AND consumed=0 AND cancelled=0"
            " ORDER BY created_at DESC, rowid DESC LIMIT 1", (user_id,)))

    def update_challenge(self, c: OtpChallenge) -> None:
        self._run("UPDATE otp_challenges SET attempts=?, consumed=?, cancelled=? WHERE id=?",
                  (c.attempts, int(c.consumed), int(c.cancelled), c.id))

    def cancel_challenges_for_user(self, user_id: str) -> None:
        self._run("UPDATE otp_challenges SET cancelled=1 WHERE user_id=? AND consumed=0", (user_id,))

    def add_reset_token(self, t: ResetToken) -> None:
        self._run("INSERT INTO reset_tokens (id,token_hash,user_id,challenge_id,created_at,expires_at,used)"
                  " VALUES (?,?,?,?,?,?,?)",
                  (t.id, t.token_hash, t.user_id, t.challenge_id, t.created_at, t.expires_at, int(t.used)))

    def get_reset_token_by_hash(self, token_hash: str) -> ResetToken | None:
        r = self._one("SELECT * FROM reset_tokens WHERE token_hash=?", (token_hash,))
        if r is None:
            return None
        return ResetToken(id=r["id"], token_hash=r["token_hash"], user_id=r["user_id"], challenge_id=r["challenge_id"],
                          created_at=r["created_at"], expires_at=r["expires_at"], used=bool(r["used"]))

    def update_reset_token(self, t: ResetToken) -> None:
        self._run("UPDATE reset_tokens SET used=? WHERE id=?", (int(t.used), t.id))

    def delete_reset_tokens_for_user(self, user_id: str) -> None:
        self._run("DELETE FROM reset_tokens WHERE user_id=?", (user_id,))

    # ---- personas -------------------------------------------------------------------------------
    def list_personas(self) -> list[dict]:
        return [json.loads(r["data"]) for r in self._all("SELECT data FROM personas ORDER BY rowid")]

    def get_persona(self, persona_id: str) -> dict | None:
        r = self._one("SELECT data FROM personas WHERE id=?", (persona_id,))
        return json.loads(r["data"]) if r else None

    def save_persona(self, persona: dict) -> None:
        self._run("INSERT INTO personas (id,data) VALUES (?,?) ON CONFLICT(id) DO UPDATE SET data=excluded.data",
                  (persona["id"], json.dumps(persona, sort_keys=True)))

    def count_personas(self) -> int:
        return self._one("SELECT COUNT(*) AS n FROM personas")["n"]

    # ---- audit ----------------------------------------------------------------------------------
    def write_event(self, e: AuditEvent) -> None:
        self._run("INSERT INTO auth_events (at,event,outcome,user_id,identifier_hash,ip,user_agent,detail)"
                  " VALUES (?,?,?,?,?,?,?,?)",
                  (e.at, e.event, e.outcome, e.user_id, e.identifier_hash, e.ip, e.user_agent,
                   json.dumps(e.detail, sort_keys=True)))

    def list_events(self, limit: int = 100) -> list[AuditEvent]:
        return [AuditEvent(event=r["event"], outcome=r["outcome"], user_id=r["user_id"],
                           identifier_hash=r["identifier_hash"], ip=r["ip"], user_agent=r["user_agent"],
                           detail=json.loads(r["detail"]), at=r["at"])
                for r in self._all("SELECT * FROM auth_events ORDER BY id DESC LIMIT ?", (limit,))]

    def dump_text(self) -> str:
        """Every table as text. Used by security tests to prove secrets are not stored."""
        out = []
        with self._lock:
            for (name,) in self._db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
                for row in self._db.execute(f"SELECT * FROM {name}").fetchall():  # noqa: S608 (internal names)
                    out.append(f"{name}: {tuple(row)}")
        return "\n".join(out)


class _Users:
    """UserRepository"""

    def __init__(self, s: SqliteStore):
        self._s = s

    def add(self, user: User) -> None: self._s.add_user(user)
    def get(self, user_id: str) -> User | None: return self._s.get_user(user_id)
    def get_by_email(self, email: str) -> User | None: return self._s.get_user_by_email(email)
    def list(self) -> list[User]: return self._s.list_users()
    def update(self, user: User) -> None: self._s.update_user(user)
    def password_history(self, user_id: str, limit: int) -> list[str]: return self._s.password_history(user_id, limit)

    def add_password_history(self, user_id: str, password_hash: str, at: float) -> None:
        self._s.add_password_history(user_id, password_hash, at)

    def bump_session_version(self, user_id: str) -> int: return self._s.bump_session_version(user_id)
    def mark_lockout_cleared(self, email: str, at: float) -> None: self._s.mark_lockout_cleared(email, at)
    def lockout_cleared_at(self, email: str) -> float | None: return self._s.lockout_cleared_at(email)


class _Otp:
    """OtpRepository"""

    def __init__(self, s: SqliteStore):
        self._s = s

    def add_challenge(self, c: OtpChallenge) -> None: self._s.add_challenge(c)
    def active_challenge_for_user(self, user_id: str) -> OtpChallenge | None: return self._s.active_challenge_for_user(user_id)
    def update_challenge(self, c: OtpChallenge) -> None: self._s.update_challenge(c)
    def cancel_challenges_for_user(self, user_id: str) -> None: self._s.cancel_challenges_for_user(user_id)
    def add_reset_token(self, t: ResetToken) -> None: self._s.add_reset_token(t)
    def get_reset_token_by_hash(self, token_hash: str) -> ResetToken | None: return self._s.get_reset_token_by_hash(token_hash)
    def update_reset_token(self, t: ResetToken) -> None: self._s.update_reset_token(t)
    def delete_reset_tokens_for_user(self, user_id: str) -> None: self._s.delete_reset_tokens_for_user(user_id)


class _Personas:
    """PersonaRepository"""

    def __init__(self, s: SqliteStore):
        self._s = s

    def list(self) -> list[dict]: return self._s.list_personas()
    def get(self, persona_id: str) -> dict | None: return self._s.get_persona(persona_id)
    def save(self, persona: dict) -> None: self._s.save_persona(persona)
    def count(self) -> int: return self._s.count_personas()


class _Audit:
    """AuditLog"""

    def __init__(self, s: SqliteStore):
        self._s = s

    def write(self, event: AuditEvent) -> None: self._s.write_event(event)
    def list(self, limit: int = 100) -> list[AuditEvent]: return self._s.list_events(limit)
