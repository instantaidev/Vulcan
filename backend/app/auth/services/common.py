"""Small helpers shared by the auth services."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid

from ..models import AuditEvent
from ..ports import AuditLog, Clock


class AuthError(Exception):
    """An expected failure with an HTTP status and a stable machine-readable code."""

    status = 400
    code = "error"
    message = "Something went wrong."

    def __init__(self, message: str | None = None, *, retry_after: int | None = None, extra: dict | None = None):
        super().__init__(message or self.message)
        self.message = message or self.message
        self.retry_after = retry_after
        self.extra = extra or {}

    def body(self) -> dict:
        return {"code": self.code, "message": self.message, **self.extra}


class InvalidCredentials(AuthError):
    status = 401
    code = "invalid_credentials"
    message = "Invalid email or password."


class TooManyAttempts(AuthError):
    status = 429
    code = "too_many_attempts"
    message = "Invalid email or password. Too many attempts. Try again later."


class DataSourceUnavailable(AuthError):
    status = 422
    code = "data_source_unavailable"
    message = "That data source is not available"


def normalise_email(email: str) -> str:
    return (email or "").strip().lower()


def new_id() -> str:
    return uuid.uuid4().hex


def new_token() -> str:
    """32 random bytes, URL-safe. Only its hash is ever stored."""
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class Auditor:
    """Writes audit events. Callers pass only non-secret facts; identifiers are stored as keyed hashes."""

    def __init__(self, log: AuditLog, clock: Clock, secret: str):
        self._log, self._clock, self._secret = log, clock, secret.encode("utf-8")

    def identifier_hash(self, identifier: str) -> str:
        return hmac.new(self._secret, identifier.encode("utf-8"), hashlib.sha256).hexdigest()[:24]

    def record(self, event: str, outcome: str = "ok", *, user_id: str | None = None, identifier: str | None = None,
               ip: str | None = None, user_agent: str | None = None, **detail) -> None:
        self._log.write(AuditEvent(
            event=event, outcome=outcome, user_id=user_id,
            identifier_hash=self.identifier_hash(identifier) if identifier else None,
            ip=ip, user_agent=(user_agent or "")[:200] or None, detail=detail, at=self._clock.now()))
