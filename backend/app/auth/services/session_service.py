"""Sessions are signed cookies (change move-app-store-to-bigquery, D4): nothing is stored per session.

The cookie carries the user, the user's `session_version` at sign-in, when it was last used and when it must end. `resolve`
checks the signature, the idle and absolute limits, that the user exists and is enabled, and that the version still matches.
Raising a user's `session_version` (a password change, "log out everywhere", disabling) ends every session of theirs at once.
A cookie not renewed for `session_touch_seconds` is re-issued with a new `last`, which slides the idle limit without a write.
"""

from __future__ import annotations

from ..adapters import session_cookie
from ..models import Session
from ..ports import Clock, UserRepository
from ..settings import AuthSettings, SettingsError
from .common import AuthError, new_id


class SessionInvalid(AuthError):
    status = 401
    code = "unauthenticated"
    message = "Please sign in."


class SessionExpired(SessionInvalid):
    code = "session_expired"
    message = "Your session expired. Please sign in again."


class SessionService:
    def __init__(self, users: UserRepository, clock: Clock, settings: AuthSettings):
        self._users, self._clock, self._s = users, clock, settings
        secret = (settings.session_secret or settings.secret or "").encode("utf-8")
        if len(secret) < 32:
            raise SettingsError("SESSION_SECRET (or AUTH_SECRET) is missing or shorter than 32 bytes: sessions cannot be signed.")
        self._key = secret

    def _lifetimes(self, remember: bool) -> tuple[int, int]:
        s = self._s
        return (s.remember_idle_seconds, s.remember_absolute_seconds) if remember else \
            (s.session_idle_seconds, s.session_absolute_seconds)

    def cookie_max_age(self, remember: bool) -> int | None:
        """Remember-me sessions use a persistent cookie; normal ones a browser-session cookie."""
        return self._s.remember_absolute_seconds if remember else None

    def _issue(self, payload: dict) -> str:
        return session_cookie.encode(payload, self._key)

    def create(self, user_id: str, remember: bool = False, data_source: str | None = None) -> tuple[str, Session]:
        user = self._users.get(user_id)
        now = self._clock.now()
        _, absolute = self._lifetimes(remember)
        payload = {"sid": new_id(), "uid": user_id, "sv": user.session_version if user else 0, "iat": now, "last": now,
                   "abs": now + absolute, "rem": remember, "ds": data_source}
        return self._issue(payload), self._session(payload)

    def _session(self, p: dict) -> Session:
        idle, _ = self._lifetimes(bool(p.get("rem")))
        return Session(id=p["sid"], token_hash="", user_id=p["uid"], created_at=p["iat"], last_seen=p["last"],
                       idle_expires_at=min(p["last"] + idle, p["abs"]), absolute_expires_at=p["abs"],
                       remember=bool(p.get("rem")), data_source=p.get("ds"))

    def peek(self, token: str | None) -> Session | None:
        """The session a cookie describes if its signature is valid and it has not run out; no user check. For callers that
        only need to read it (the data source, the logout audit)."""
        p = session_cookie.decode(token, self._key)
        if not p or not {"sid", "uid", "iat", "last", "abs"} <= set(p):
            return None
        s = self._session(p)
        now = self._clock.now()
        return None if now >= s.absolute_expires_at or now >= s.idle_expires_at else s

    def resolve(self, token: str | None) -> Session:
        """The live session for a cookie value; SessionInvalid / SessionExpired otherwise. `renewed_token` is set when the
        caller should send the cookie again."""
        if not token:
            raise SessionInvalid()
        p = session_cookie.decode(token, self._key)
        if not p or not {"sid", "uid", "iat", "last", "abs"} <= set(p):
            raise SessionInvalid()
        session = self._session(p)
        now = self._clock.now()
        if now >= session.absolute_expires_at or now >= session.idle_expires_at:
            raise SessionExpired()
        user = self._users.get(p["uid"])
        if user is None or user.disabled or user.session_version != p.get("sv", 0):
            raise SessionInvalid()
        if now - session.last_seen >= self._s.session_touch_seconds:
            idle, _ = self._lifetimes(session.remember)
            p["last"] = now
            session.last_seen = now
            session.idle_expires_at = min(now + idle, session.absolute_expires_at)
            session.renewed_token = self._issue(p)
        return session

    def revoke(self, token: str | None) -> None:
        """Logging out clears the cookie (the router does that); there is nothing stored to delete."""

    def revoke_all_for_user(self, user_id: str) -> int:
        """End every session of the user: raise their session_version."""
        self._users.bump_session_version(user_id)
        return 1
