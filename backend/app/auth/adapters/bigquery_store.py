"""BigQuery implementation of UserRepository, OtpRepository, PersonaRepository and AuditLog (change move-app-store-to-bigquery).

Same facets as the SQLite store (`store.users`, `store.otp`, `store.personas`, `store.audit`), so the services do not change.
Reads come from memory, loaded at start and reloaded when a table changes (`refresh`). Writes go to BigQuery first (one DML
statement, never a streaming insert) and only then to memory; a failed write leaves memory untouched and raises `StoreError`.
A lock per table serialises this instance's writes, which keeps BigQuery's DML queue short. Password hashes live in the secure
dataset (`user_secrets`, `password_history`) and never in `users`. Audit events are written after the response, in the
background, retried once and logged locally if they still fail.
"""

from __future__ import annotations

import json
import logging
import queue
import threading
import uuid
from collections import defaultdict
from datetime import datetime, timezone

from ...store.bq import Backend, Conflict, Inc, Op, StoreError, eq
from ..models import AuditEvent, OtpChallenge, ResetToken, User
from ..ports import AlreadyUsed

log = logging.getLogger("store")
WATCHED = ("users", "user_secrets", "personas", "otp_challenges", "reset_tokens", "password_history")


def _ts(seconds: float | None) -> datetime | None:
    return None if seconds is None else datetime.fromtimestamp(seconds, tz=timezone.utc)


def _sec(value: datetime | None) -> float | None:
    return None if value is None else value.timestamp()


def _json(value) -> str | None:
    return None if value is None else json.dumps(value, sort_keys=True)


def _unjson(text):
    return None if text in (None, "") else json.loads(text)


class BigQueryAuthStore:
    def __init__(self, backend: Backend, *, background_audit: bool = True):
        self.b = backend
        self._lock = threading.RLock()  # memory
        self._table_locks: dict[str, threading.RLock] = defaultdict(threading.RLock)  # one writer per table
        self._seen: dict[str, object] = {}
        self._users: dict[str, User] = {}
        self._history: dict[str, list[tuple[float, str]]] = {}
        self._challenges: dict[str, OtpChallenge] = {}
        self._tokens: dict[str, ResetToken] = {}
        self._personas: dict[str, dict] = {}
        self._lockouts: dict[str, float] = {}
        self.users, self.otp, self.personas, self.audit = _Users(self), _Otp(self), _Personas(self), _Audit(self, background_audit)
        self.load()

    # ---- loading
    def load(self) -> None:
        """Read every loaded table from BigQuery. Raises StoreError when it cannot (the server then refuses sign-in)."""
        self.refresh(force=True)

    def refresh(self, force: bool = False) -> list[str]:
        """Reload the tables whose last-modified time moved (a free metadata check). Returns the tables reloaded."""
        changed = []
        for table in (*WATCHED, "lockout_clears"):
            stamp = self.b.modified(table)
            if force or stamp != self._seen.get(table):
                changed.append(table)
                self._seen[table] = stamp
        if not changed:
            return []
        loaders = {"users": self._load_users, "user_secrets": self._load_users, "personas": self._load_personas,
                   "otp_challenges": self._load_otp, "reset_tokens": self._load_otp, "password_history": self._load_history,
                   "lockout_clears": self._load_lockouts}
        done = set()
        for table in changed:
            loader = loaders[table]
            if loader not in done:
                done.add(loader)
                loader()
        return changed

    def _load_users(self) -> None:
        users = self.b.rows("users")
        secrets = {r["user_id"]: r for r in self.b.rows("user_secrets")}
        out = {}
        for r in users:
            sec = secrets.get(r["id"]) or {}
            out[r["id"]] = User(
                id=r["id"], email=r["email"], display_name=r["display_name"], persona_id=r["persona_id"],
                password_hash=sec.get("password_hash"), scope=_unjson(r["scope"]), is_admin=bool(r["is_admin"]),
                disabled=bool(r["disabled"]), created_at=_sec(r["created_at"]) or 0.0, designation=r["designation"],
                prefs=_unjson(r["prefs"]), source=r["source"], directory_departments=_unjson(r["directory_departments"]),
                password_issued_by=r["password_issued_by"], session_version=int(sec.get("session_version") or 0))
        with self._lock:
            self._users = out

    def _load_history(self) -> None:
        out: dict[str, list] = defaultdict(list)
        for r in self.b.rows("password_history"):
            out[r["user_id"]].append((_sec(r["created_at"]) or 0.0, r["password_hash"]))
        with self._lock:
            self._history = {k: sorted(v, key=lambda x: x[0], reverse=True) for k, v in out.items()}

    def _load_personas(self) -> None:
        out = {}
        for r in self.b.rows("personas", order="id"):
            try:
                out[r["id"]] = json.loads(r["body"])
            except ValueError:
                log.warning("Persona %s has an unreadable body and is skipped.", r["id"])
        with self._lock:
            self._personas = out

    def _load_otp(self) -> None:
        ch = {r["id"]: OtpChallenge(id=r["id"], user_id=r["user_id"], code_hmac=r["code_hmac"], created_at=_sec(r["created_at"]) or 0.0,
                                    expires_at=_sec(r["expires_at"]) or 0.0, attempts=int(r["attempts"] or 0), consumed=bool(r["consumed"]),
                                    cancelled=bool(r["cancelled"])) for r in self.b.rows("otp_challenges")}
        tk = {r["token_hash"]: ResetToken(id=r["id"], token_hash=r["token_hash"], user_id=r["user_id"], challenge_id=r["challenge_id"],
                                           created_at=_sec(r["created_at"]) or 0.0, expires_at=_sec(r["expires_at"]) or 0.0,
                                           used=bool(r["used"])) for r in self.b.rows("reset_tokens")}
        with self._lock:
            self._challenges, self._tokens = ch, tk

    def _load_lockouts(self) -> None:
        with self._lock:
            self._lockouts = {r["email"]: _sec(r["at"]) for r in self.b.rows("lockout_clears")}

    # ---- helpers
    def _user_row(self, u: User) -> dict:
        return {"id": u.id, "email": u.email, "display_name": u.display_name, "persona_id": u.persona_id,
                "scope": _json(u.scope) if u.scope else None, "is_admin": u.is_admin, "disabled": u.disabled,
                "created_at": _ts(u.created_at), "designation": u.designation, "prefs": _json(u.prefs) if u.prefs else None,
                "source": u.source, "directory_departments": _json(u.directory_departments) if u.directory_departments is not None else None,
                "password_issued_by": u.password_issued_by}

    @staticmethod
    def _copy(u: User | None) -> User | None:
        if u is None:
            return None
        return User(**{**u.__dict__, "scope": json.loads(json.dumps(u.scope)) if u.scope else None,
                       "prefs": dict(u.prefs) if u.prefs else None,
                       "directory_departments": list(u.directory_departments) if u.directory_departments is not None else None})

    def dump_text(self) -> str:
        """Every table as text. Used by security tests to prove secrets are not stored in the app dataset."""
        from ...store.bq import TABLES
        out = []
        for name, t in TABLES.items():
            if t.dataset == "app":
                out += [f"{name}: {tuple(r.values())}" for r in self.b.rows(name)]
        return "\n".join(out)

    def close(self) -> None:
        self.audit.flush()


class _Users:
    def __init__(self, s: BigQueryAuthStore):
        self._s = s

    def add(self, user: User) -> None:
        s = self._s
        with s._table_locks["users"]:
            if any(u.email == user.email for u in s._users.values()):
                raise StoreError("A user with this email already exists.")
            s.b.transaction([Op("insert", "users", row=s._user_row(user)),
                             Op("insert", "user_secrets", row={"user_id": user.id, "password_hash": user.password_hash,
                                                               "session_version": user.session_version, "updated_at": _ts(user.created_at)})])
            with s._lock:
                s._users[user.id] = s._copy(user)

    def get(self, user_id: str) -> User | None:
        with self._s._lock:
            return self._s._copy(self._s._users.get(user_id))

    def get_by_email(self, email: str) -> User | None:
        with self._s._lock:
            return self._s._copy(next((u for u in self._s._users.values() if u.email == email), None))

    def list(self) -> list[User]:
        with self._s._lock:
            return [self._s._copy(u) for u in sorted(self._s._users.values(), key=lambda u: u.email)]

    def update(self, user: User) -> None:
        s = self._s
        with s._table_locks["users"]:
            current = s._users.get(user.id)
            ops = [Op("update", "users", values={k: v for k, v in s._user_row(user).items() if k != "id"}, where=eq(id=user.id))]
            if current is not None and current.password_hash != user.password_hash:
                ops.append(Op("update", "user_secrets", values={"password_hash": user.password_hash, "updated_at": datetime.now(timezone.utc)},
                              where=eq(user_id=user.id), must_change=True))
            s.b.transaction(ops)
            with s._lock:
                keep = s._users[user.id].session_version if user.id in s._users else 0
                updated = s._copy(user)
                updated.session_version = keep  # an ordinary update never moves the version
                s._users[user.id] = updated

    def password_history(self, user_id: str, limit: int) -> list[str]:
        with self._s._lock:
            return [h for _, h in self._s._history.get(user_id, [])][:limit]

    def add_password_history(self, user_id: str, password_hash: str, at: float) -> None:
        s = self._s
        with s._table_locks["password_history"]:
            s.b.insert("password_history", {"id": uuid.uuid4().hex, "user_id": user_id, "password_hash": password_hash, "created_at": _ts(at)})
            with s._lock:
                s._history.setdefault(user_id, []).insert(0, (at, password_hash))

    def bump_session_version(self, user_id: str) -> int:
        s = self._s
        with s._table_locks["user_secrets"]:
            changed = s.b.update("user_secrets", eq(user_id=user_id), {"session_version": Inc(1), "updated_at": datetime.now(timezone.utc)})
            if not changed:
                s.b.upsert("user_secrets", {"user_id": user_id, "session_version": 1, "updated_at": datetime.now(timezone.utc)})
            with s._lock:
                if user_id in s._users:
                    s._users[user_id].session_version += 1
                    return s._users[user_id].session_version
            return 1

    def mark_lockout_cleared(self, email: str, at: float) -> None:
        s = self._s
        with s._table_locks["lockout_clears"]:
            s.b.upsert("lockout_clears", {"email": email, "at": _ts(at)})
            with s._lock:
                s._lockouts[email] = at

    def lockout_cleared_at(self, email: str) -> float | None:
        s = self._s
        stamp = s.b.modified("lockout_clears")  # a free metadata check: the CLI runs in another process
        if stamp != s._seen.get("lockout_clears"):
            s._seen["lockout_clears"] = stamp
            s._load_lockouts()
        with s._lock:
            return s._lockouts.get(email)


class _Otp:
    def __init__(self, s: BigQueryAuthStore):
        self._s = s

    def add_challenge(self, c: OtpChallenge) -> None:
        s = self._s
        with s._table_locks["otp_challenges"]:
            s.b.insert("otp_challenges", {"id": c.id, "user_id": c.user_id, "code_hmac": c.code_hmac, "created_at": _ts(c.created_at),
                                          "expires_at": _ts(c.expires_at), "attempts": c.attempts, "consumed": c.consumed,
                                          "cancelled": c.cancelled})
            with s._lock:
                s._challenges[c.id] = OtpChallenge(**c.__dict__)

    def active_challenge_for_user(self, user_id: str) -> OtpChallenge | None:
        with self._s._lock:
            live = [c for c in self._s._challenges.values() if c.user_id == user_id and not c.consumed and not c.cancelled]
            best = max(live, key=lambda c: c.created_at, default=None)
            return OtpChallenge(**best.__dict__) if best else None

    def update_challenge(self, c: OtpChallenge) -> None:
        """One conditional UPDATE: a code that was consumed meanwhile cannot be consumed (or counted) again."""
        s = self._s
        with s._table_locks["otp_challenges"]:
            try:
                s.b.transaction([Op("update", "otp_challenges", values={"attempts": c.attempts, "consumed": c.consumed, "cancelled": c.cancelled},
                                    where=eq(id=c.id, consumed=False), must_change=True)])
            except Conflict:
                with s._lock:
                    if c.id in s._challenges:
                        s._challenges[c.id].consumed = True
                raise AlreadyUsed() from None
            with s._lock:
                s._challenges[c.id] = OtpChallenge(**c.__dict__)

    def cancel_challenges_for_user(self, user_id: str) -> None:
        s = self._s
        with s._table_locks["otp_challenges"]:
            s.b.update("otp_challenges", eq(user_id=user_id, consumed=False), {"cancelled": True})
            with s._lock:
                for c in s._challenges.values():
                    if c.user_id == user_id and not c.consumed:
                        c.cancelled = True

    def add_reset_token(self, t: ResetToken) -> None:
        s = self._s
        with s._table_locks["reset_tokens"]:
            s.b.insert("reset_tokens", {"id": t.id, "token_hash": t.token_hash, "user_id": t.user_id, "challenge_id": t.challenge_id,
                                        "created_at": _ts(t.created_at), "expires_at": _ts(t.expires_at), "used": t.used})
            with s._lock:
                s._tokens[t.token_hash] = ResetToken(**t.__dict__)

    def get_reset_token_by_hash(self, token_hash: str) -> ResetToken | None:
        with self._s._lock:
            t = self._s._tokens.get(token_hash)
            return ResetToken(**t.__dict__) if t else None

    def update_reset_token(self, t: ResetToken) -> None:
        s = self._s
        with s._table_locks["reset_tokens"]:
            try:
                s.b.transaction([Op("update", "reset_tokens", values={"used": t.used}, where=eq(id=t.id, used=False), must_change=True)])
            except Conflict:
                raise AlreadyUsed() from None
            with s._lock:
                s._tokens[t.token_hash] = ResetToken(**t.__dict__)

    def delete_reset_tokens_for_user(self, user_id: str) -> None:
        s = self._s
        with s._table_locks["reset_tokens"]:
            s.b.delete("reset_tokens", eq(user_id=user_id))
            with s._lock:
                s._tokens = {h: t for h, t in s._tokens.items() if t.user_id != user_id}


class _Personas:
    def __init__(self, s: BigQueryAuthStore):
        self._s = s

    def list(self) -> list[dict]:
        with self._s._lock:
            return [json.loads(json.dumps(p)) for _, p in sorted(self._s._personas.items())]

    def get(self, persona_id: str) -> dict | None:
        with self._s._lock:
            p = self._s._personas.get(persona_id)
            return json.loads(json.dumps(p)) if p else None

    def save(self, persona: dict) -> None:
        s = self._s
        with s._table_locks["personas"]:
            s.b.upsert("personas", {"id": persona["id"], "audience": persona.get("audience"),
                                    "body": json.dumps(persona, sort_keys=True), "updated_at": datetime.now(timezone.utc)})
            with s._lock:
                s._personas[persona["id"]] = json.loads(json.dumps(persona))

    def count(self) -> int:
        with self._s._lock:
            return len(self._s._personas)


class _Audit:
    """Writes go to a background thread: a login never waits for BigQuery. One retry, then a local log line."""

    def __init__(self, s: BigQueryAuthStore, background: bool):
        self._s, self._q = s, queue.Queue()
        self._background = background
        if background:
            threading.Thread(target=self._run, name="audit-writer", daemon=True).start()

    def _row(self, e: AuditEvent) -> dict:
        return {"id": uuid.uuid4().hex, "at": _ts(e.at), "event": e.event, "outcome": e.outcome, "user_id": e.user_id,
                "identifier_hash": e.identifier_hash, "ip": e.ip, "user_agent": e.user_agent, "detail": json.dumps(e.detail, sort_keys=True)}

    def _store(self, row: dict) -> None:
        for attempt in (1, 2):
            try:
                self._s.b.insert("auth_events", row)
                return
            except Exception as exc:  # noqa: BLE001
                if attempt == 2:
                    log.error("Audit event %s could not be written to BigQuery: %s | %s", row["event"], type(exc).__name__, row["detail"])

    def _run(self) -> None:
        while True:
            row = self._q.get()
            try:
                self._store(row)
            finally:
                self._q.task_done()

    def write(self, event: AuditEvent) -> None:
        row = self._row(event)
        if self._background:
            self._q.put(row)
        else:
            self._store(row)

    def flush(self) -> None:
        if self._background:
            self._q.join()

    def list(self, limit: int = 100) -> list[AuditEvent]:
        self.flush()
        rows = self._s.b.rows("auth_events", order="at desc", limit=limit)
        return [AuditEvent(event=r["event"], outcome=r["outcome"], user_id=r["user_id"], identifier_hash=r["identifier_hash"], ip=r["ip"],
                           user_agent=r["user_agent"], detail=json.loads(r["detail"] or "{}"), at=_sec(r["at"]) or 0.0) for r in rows]
