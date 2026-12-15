"""Password reset with a one-time code (design D7). Depends only on ports.

Account-existence rule: `forgot`, `resend` and `verify` answer the same way (and take about as long) whether or
not the account exists. Limits are keyed on the normalised email, not on the account, so they cannot reveal it.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
import time
from typing import Callable

from ..models import OtpChallenge, Recipient, ResetToken, User
from ..ports import AlreadyUsed, Clock, OtpChannel, OtpRepository, PasswordHasher, RateLimiter, UserRepository
from ..settings import AuthSettings
from .common import Auditor, AuthError, hash_token, new_id, new_token, normalise_email
from .password_policy import PasswordPolicy
from .session_service import SessionService

log = logging.getLogger("auth")
HOUR = 3600


class TooManyRequests(AuthError):
    status = 429
    code = "too_many_requests"
    message = "Please wait before asking for another code."


class OtpInvalid(AuthError):
    status = 400
    code = "otp_invalid"
    message = "That code is not correct."


class OtpExpired(AuthError):
    status = 400
    code = "otp_expired"
    message = "That code has expired. Request a new one."


class OtpLocked(AuthError):
    status = 400
    code = "otp_locked"
    message = "Too many wrong codes. Request a new one."


class ResetTokenInvalid(AuthError):
    status = 400
    code = "reset_token_invalid"
    message = "This reset link is no longer valid. Start again from the login page."


class PasswordMismatch(AuthError):
    status = 400
    code = "password_mismatch"
    message = "The two passwords do not match."


class PasswordRejected(AuthError):
    status = 400
    code = "password_policy"


class PasswordReused(PasswordRejected):
    code = "password_reused"


class PasswordResetService:
    def __init__(self, users: UserRepository, otp: OtpRepository, sessions: SessionService, limiter: RateLimiter,
                 hasher: PasswordHasher, policy: PasswordPolicy, channel: OtpChannel, auditor: Auditor, clock: Clock,
                 settings: AuthSettings, clear_lockout: Callable[[str], None] = lambda email: None,
                 sleep: Callable[[float], None] = time.sleep, monotonic: Callable[[], float] = time.monotonic):
        self._users, self._otp, self._sessions, self._limiter = users, otp, sessions, limiter
        self._hasher, self._policy, self._channel, self._audit = hasher, policy, channel, auditor
        self._clock, self._s, self._clear_lockout, self._sleep = clock, settings, clear_lockout, sleep
        self._monotonic = monotonic

    # ---- keys -----------------------------------------------------------------------------------
    @staticmethod
    def _k(kind: str, who: str) -> str:
        return f"otp:{kind}:{who}"

    def _code_hmac(self, challenge_id: str, code: str) -> str:
        return hmac.new(self._s.secret.encode(), f"{challenge_id}:{code}".encode(), hashlib.sha256).hexdigest()

    # ---- request / resend -----------------------------------------------------------------------
    def forgot(self, email: str, ip: str | None = None) -> None:
        """Issue a code if the account exists. Always completes the same way, and takes at least
        `forgot_min_seconds`, for the caller (real accounts do slower work: hashing and sending)."""
        started = self._monotonic()
        try:
            self._forgot(normalise_email(email), ip)
        finally:
            remaining = self._s.forgot_min_seconds - (self._monotonic() - started)
            if remaining > 0:
                self._sleep(remaining)

    resend = forgot

    def _forgot(self, ident: str, ip: str | None) -> None:
        self._check_send_limits(ident, ip)
        self._limiter.hit(self._k("send", ident), HOUR)
        self._limiter.hit(self._k("ipsend", ip or "unknown"), HOUR)
        self._limiter.lock(self._k("cooldown", ident), self._s.otp_resend_seconds)

        user = self._users.get_by_email(ident)
        if user is None or user.disabled:
            self._limiter.hit(self._k("phantom_seen", ident), 24 * HOUR)
            self._limiter.lock(self._k("phantom", ident), self._s.otp_ttl_seconds)
            self._audit.record("otp_requested", "ignored", identifier=ident, ip=ip, reason="no_such_account")
            return
        self._issue(user, ip)

    def _check_send_limits(self, ident: str, ip: str | None) -> None:
        wait = self._limiter.retry_after(self._k("cooldown", ident))
        if wait:
            raise TooManyRequests(retry_after=wait)
        s = self._s
        if self._limiter.count(self._k("send", ident), HOUR) >= s.otp_max_sends_per_hour or \
                self._limiter.count(self._k("ipsend", ip or "unknown"), HOUR) >= s.otp_max_sends_per_hour_per_ip:
            self._audit.record("otp_requested", "limited", identifier=ident, ip=ip)
            raise TooManyRequests("Too many codes requested. Try again later.", retry_after=600)

    def _issue(self, user: User, ip: str | None) -> None:
        now = self._clock.now()
        code = "".join(secrets.choice("0123456789") for _ in range(self._s.otp_length))
        self._otp.cancel_challenges_for_user(user.id)
        challenge = OtpChallenge(id=new_id(), user_id=user.id, code_hmac="", created_at=now,
                                 expires_at=now + self._s.otp_ttl_seconds)
        challenge.code_hmac = self._code_hmac(challenge.id, code)
        self._otp.add_challenge(challenge)
        self._audit.record("otp_requested", user_id=user.id, ip=ip)
        self._deliver(user, code, "password_reset", self._s.otp_ttl_seconds, ip)

    def _deliver(self, user: User, code: str, purpose: str, ttl: int, ip: str | None) -> None:
        """Delivery problems are audited, never raised, and never shown to the caller."""
        recipient = Recipient(user_id=user.id, email=user.email, display_name=user.display_name)
        try:
            result = self._channel.send(recipient, code, purpose, ttl)
            sent, reason = result.sent, result.reason
        except Exception as exc:  # noqa: BLE001 - a broken channel must not break the endpoint
            sent, reason = False, type(exc).__name__
            log.error("OTP channel %s raised %s", getattr(self._channel, "name", "?"), reason)
        if sent:
            self._audit.record("otp_sent" if purpose == "password_reset" else "notice_sent", user_id=user.id, ip=ip,
                               channel=getattr(self._channel, "name", "?"))
        else:
            self._audit.record("otp_send_failed", "fail", user_id=user.id, ip=ip, purpose=purpose,
                               channel=getattr(self._channel, "name", "?"), reason=str(reason)[:120])

    # ---- verify ---------------------------------------------------------------------------------
    def verify(self, email: str, code: str, ip: str | None = None) -> str:
        """Check the code. Returns a one-time reset token, or raises OtpInvalid / OtpExpired / OtpLocked."""
        ident = normalise_email(email)
        code = (code or "").strip()
        user = self._users.get_by_email(ident)
        challenge = self._otp.active_challenge_for_user(user.id) if user and not user.disabled else None
        now = self._clock.now()

        if challenge is None:
            self._verify_without_challenge(ident, ip, user)  # always raises
        if challenge.attempts >= self._s.otp_max_attempts:
            self._audit.record("otp_locked", "locked", user_id=user.id, ip=ip)
            raise OtpLocked()
        if now >= challenge.expires_at:
            self._audit.record("otp_expired", "fail", user_id=user.id, ip=ip)
            raise OtpExpired()

        ok = len(code) == self._s.otp_length and code.isascii() and code.isdigit() and hmac.compare_digest(
            self._code_hmac(challenge.id, code), challenge.code_hmac)
        if not ok:
            challenge.attempts += 1
            self._otp.update_challenge(challenge)
            self._audit.record("otp_failed", "fail", user_id=user.id, ip=ip, attempts=challenge.attempts)
            left = max(self._s.otp_max_attempts - challenge.attempts, 0)
            raise OtpInvalid(extra={"attemptsLeft": left})

        challenge.consumed = True
        try:
            self._otp.update_challenge(challenge)
        except AlreadyUsed:  # another request spent this code first: it cannot be used twice
            raise OtpInvalid(extra={"attemptsLeft": 0}) from None
        token = new_token()
        self._otp.add_reset_token(ResetToken(id=new_id(), token_hash=hash_token(token), user_id=user.id,
                                             challenge_id=challenge.id, created_at=now,
                                             expires_at=now + self._s.reset_token_ttl_seconds))
        self._audit.record("otp_verified", user_id=user.id, ip=ip)
        return token

    def _verify_without_challenge(self, ident: str, ip: str | None, user: User | None) -> None:
        """No usable challenge (unknown email, or none requested): answer like a wrong code for a real account."""
        s = self._s
        key = self._k("vfail", ident)
        failures = self._limiter.count(key, HOUR)
        if failures >= s.otp_max_attempts:
            self._audit.record("otp_locked", "locked", identifier=ident, ip=ip)
            raise OtpLocked()
        if user is None and self._limiter.count(self._k("phantom_seen", ident), 24 * HOUR) > 0 and \
                self._limiter.retry_after(self._k("phantom", ident)) == 0:
            raise OtpExpired()  # a fake request that would have expired by now
        failures = self._limiter.hit(key, HOUR)
        self._audit.record("otp_failed", "fail", identifier=ident, ip=ip, attempts=failures)
        raise OtpInvalid(extra={"attemptsLeft": max(s.otp_max_attempts - failures, 0)})

    # ---- reset ----------------------------------------------------------------------------------
    def reset(self, reset_token: str, new_password: str, confirm_password: str, ip: str | None = None) -> None:
        now = self._clock.now()
        record = self._otp.get_reset_token_by_hash(hash_token(reset_token or ""))
        user = self._users.get(record.user_id) if record else None
        if record is None or record.used or now >= record.expires_at or user is None or user.disabled:
            raise ResetTokenInvalid()
        if new_password != confirm_password:
            raise PasswordMismatch()
        history = self._users.password_history(user.id, self._s.password_history)
        violation = self._policy.check(new_password, user.email, user.password_hash, history)
        if violation:
            self._audit.record("password_change_rejected", "fail", user_id=user.id, ip=ip, rule=violation.rule)
            raise (PasswordReused if violation.code == "password_reused" else PasswordRejected)(
                violation.message, extra={"rule": violation.rule})

        record.used = True
        try:
            self._otp.update_reset_token(record)
        except AlreadyUsed:
            raise ResetTokenInvalid() from None
        user.password_hash = self._hasher.hash(new_password)
        user.password_issued_by = None  # a self-chosen password is never cleared at handoff
        self._users.update(user)
        self._users.add_password_history(user.id, user.password_hash, now)
        self._sessions.revoke_all_for_user(user.id)
        self._otp.cancel_challenges_for_user(user.id)
        self._otp.delete_reset_tokens_for_user(user.id)
        self._clear_lockout(user.email)
        self._audit.record("password_changed", user_id=user.id, ip=ip)
        self._deliver(user, "", "password_changed_notice", 0, ip)
