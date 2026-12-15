"""Email + password login (design D6, D10): generic errors, lockout, dummy hashing. The audience comes from the persona."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from ..models import Session, User
from ..ports import Clock, PasswordHasher, RateLimiter, UserRepository
from ..settings import AuthSettings
from .common import Auditor, InvalidCredentials, TooManyAttempts, normalise_email
from .session_service import SessionService

@dataclass
class LoginResult:
    user: User
    token: str
    session: Session


class LoginService:
    def __init__(self, users: UserRepository, hasher: PasswordHasher, limiter: RateLimiter,
                 sessions: SessionService, auditor: Auditor, clock: Clock, settings: AuthSettings,
                 audience_of: Callable[[str], str | None]):
        """`audience_of(persona_id)` returns the persona's audience, or None when the persona is missing/invalid."""
        self._users, self._hasher, self._limiter = users, hasher, limiter
        self._sessions, self._audit, self._clock, self._s = sessions, auditor, clock, settings
        self._audience_of = audience_of
        self._dummy_hash: str | None = None
        self._seen_clear: dict[str, float] = {}

    @staticmethod
    def id_key(identifier: str) -> str:
        return f"login:id:{identifier}"

    @staticmethod
    def ip_key(ip: str | None) -> str:
        return f"login:ip:{ip or 'unknown'}"

    def _dummy(self) -> str:
        if self._dummy_hash is None:
            self._dummy_hash = self._hasher.hash("dummy-password-for-timing-only")
        return self._dummy_hash

    def clear_lockout(self, email: str) -> None:
        """Forget failures and any lock for `email`, here and (through the store) in other server processes."""
        ident = normalise_email(email)
        self._limiter.reset(self.id_key(ident))
        now = self._clock.now()
        self._users.mark_lockout_cleared(ident, now)
        self._seen_clear[ident] = now

    def _apply_external_clear(self, ident: str) -> None:
        """A `clear-lockout` run from the CLI is a row in the store; honour it once."""
        cleared = self._users.lockout_cleared_at(ident)
        if cleared is not None and cleared > self._seen_clear.get(ident, 0.0):
            self._limiter.reset(self.id_key(ident))
            self._seen_clear[ident] = cleared

    def login(self, email: str, password: str, remember: bool, ip: str | None = None,
              user_agent: str | None = None, data_source: str | None = None) -> LoginResult:
        ident = normalise_email(email)
        id_key, ip_key = self.id_key(ident), self.ip_key(ip)
        self._apply_external_clear(ident)

        wait = max(self._limiter.retry_after(id_key), self._limiter.retry_after(ip_key))
        if wait:
            self._audit.record("login_blocked", "locked", identifier=ident, ip=ip, user_agent=user_agent)
            raise TooManyAttempts(retry_after=wait)

        user = self._users.get_by_email(ident)
        # Always run exactly one hash verification so timing does not reveal whether the account exists.
        target = user.password_hash if user and user.password_hash else self._dummy()
        password_ok = self._hasher.verify(target, password or "")
        good = bool(user and user.password_hash and password_ok and not user.disabled)

        reason = None
        if good:
            if self._audience_of(user.persona_id) is None:
                good, reason = False, "persona_unavailable"
        elif user is None:
            reason = "unknown_user"
        elif user.disabled:
            reason = "disabled"
        elif not user.password_hash:
            reason = "no_password"
        else:
            reason = "bad_password"

        if not good:
            self._record_failure(ident, ip, user_agent, user, reason)
            raise InvalidCredentials()

        self._limiter.reset(id_key)
        if self._hasher.needs_rehash(user.password_hash):
            user.password_hash = self._hasher.hash(password)
            self._users.update(user)
        token, session = self._sessions.create(user.id, remember, data_source)
        self._audit.record("login_success", user_id=user.id, ip=ip, user_agent=user_agent, remember=remember)
        return LoginResult(user, token, session)

    def _record_failure(self, ident: str, ip: str | None, ua: str | None, user: User | None, reason: str) -> None:
        s = self._s
        count = self._limiter.hit(self.id_key(ident), s.lockout_window_seconds)
        ip_count = self._limiter.hit(self.ip_key(ip), s.lockout_window_seconds)
        self._audit.record("login_failure", "fail", user_id=user.id if user else None, identifier=ident, ip=ip,
                           user_agent=ua, reason=reason)
        if count >= s.lockout_max_failures:
            self._limiter.lock(self.id_key(ident), s.lockout_seconds)
            self._audit.record("login_lockout", "locked", user_id=user.id if user else None, identifier=ident, ip=ip)
        if ip_count >= s.ip_max_failures:
            self._limiter.lock(self.ip_key(ip), s.lockout_seconds)
            self._audit.record("login_ip_lockout", "locked", ip=ip)
