"""Ports: the small interfaces the auth services depend on. Concrete adapters live in `adapters/`.

Swapping an open client decision (email provider, WhatsApp, cloud storage) means writing one adapter that
satisfies one of these Protocols and changing `container.py`. Nothing else should need to change.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, Sequence

from .models import AuditEvent, DeliveryResult, OtpChallenge, Purpose, Recipient, ResetToken, User


class Clock(Protocol):
    """Source of time. Services never read the system clock directly, so tests can control it."""

    def now(self) -> float:
        """Seconds since the Unix epoch."""


class PasswordHasher(Protocol):
    """One-way password hashing. Implementations must salt, and verify() must not raise on a wrong password."""

    def hash(self, password: str) -> str:
        """Return a self-describing hash string."""

    def verify(self, stored_hash: str, password: str) -> bool:
        """True only when `password` matches `stored_hash`. Malformed hashes return False."""

    def needs_rehash(self, stored_hash: str) -> bool:
        """True when the stored hash uses weaker parameters than the current configuration."""


class RateLimiter(Protocol):
    """Counters with windows and time-based locks, keyed by an opaque string."""

    def hit(self, key: str, window_seconds: int) -> int:
        """Record one event and return how many fall inside the window."""

    def count(self, key: str, window_seconds: int) -> int:
        """Events inside the window, without recording one."""

    def lock(self, key: str, seconds: int) -> None:
        """Block `key` until `seconds` from now."""

    def retry_after(self, key: str) -> int:
        """Seconds until the lock on `key` ends; 0 when not locked (rounded up)."""

    def reset(self, key: str) -> None:
        """Forget the counters and any lock for `key`."""


class UserRepository(Protocol):
    """Stores users and their password history. Emails are already normalised by the caller."""

    def add(self, user: User) -> None: ...
    def get(self, user_id: str) -> User | None: ...
    def get_by_email(self, email: str) -> User | None: ...
    def list(self) -> list[User]: ...
    def update(self, user: User) -> None: ...
    def password_history(self, user_id: str, limit: int) -> list[str]:
        """Newest first: the hashes of the user's most recent passwords."""
    def add_password_history(self, user_id: str, password_hash: str, at: float) -> None: ...
    def mark_lockout_cleared(self, email: str, at: float) -> None:
        """Record that an administrator cleared the lockout of `email` (the CLI runs in another process)."""
    def lockout_cleared_at(self, email: str) -> float | None: ...
    def bump_session_version(self, user_id: str) -> int:
        """End every session of the user at once; returns the new version."""


class AlreadyUsed(Exception):
    """A one-time code or reset token was used (or its attempts spent) by another request first."""


class OtpRepository(Protocol):
    """Stores one-time-code challenges and reset tokens (hashes only)."""

    def add_challenge(self, challenge: OtpChallenge) -> None: ...
    def active_challenge_for_user(self, user_id: str) -> OtpChallenge | None:
        """The newest challenge that is neither consumed nor cancelled (it may be expired or out of attempts)."""
    def update_challenge(self, challenge: OtpChallenge) -> None:
        """Save attempts, consumed and cancelled. Raises AlreadyUsed when the code was consumed by someone else first."""
    def cancel_challenges_for_user(self, user_id: str) -> None: ...
    def add_reset_token(self, token: ResetToken) -> None: ...
    def get_reset_token_by_hash(self, token_hash: str) -> ResetToken | None: ...
    def update_reset_token(self, token: ResetToken) -> None:
        """Raises AlreadyUsed when the token was used by someone else first."""
    def delete_reset_tokens_for_user(self, user_id: str) -> None: ...


class PersonaRepository(Protocol):
    """Stores persona configuration as plain dicts (the schema is validated by `PersonaConfig`)."""

    def list(self) -> list[dict]: ...
    def get(self, persona_id: str) -> dict | None: ...
    def save(self, persona: dict) -> None: ...
    def count(self) -> int: ...


class AuditLog(Protocol):
    """Append-only security events. Must never receive passwords, codes or tokens."""

    def write(self, event: AuditEvent) -> None: ...
    def list(self, limit: int = 100) -> list[AuditEvent]: ...


class OtpChannel(Protocol):
    """Delivers a short-lived code (or a notice) to a person. The reset service depends only on this."""

    name: str

    def send(self, recipient: Recipient, code: str, purpose: Purpose, ttl_seconds: int) -> DeliveryResult:
        """Deliver `code`. For `password_changed_notice` the code is empty and ttl_seconds is 0.
        Return a failed DeliveryResult instead of raising for ordinary delivery problems."""

    def describe(self) -> str:
        """Short text for the OTP screen, for example 'sent to your email address'."""


@dataclass(frozen=True)
class Attachment:
    """One file sent with an email."""

    filename: str
    content_type: str  # e.g. "application/pdf"
    data: bytes


class EmailSender(Protocol):
    """Sends one email. No provider-specific behaviour leaks through this interface."""

    def send(self, to: str, subject: str, text: str, html: str, *,
             attachments: Sequence[Attachment] = ()) -> DeliveryResult: ...


class ChannelNotConfigured(RuntimeError):
    """Raised when a selected channel has no adapter yet (for example WhatsApp)."""
