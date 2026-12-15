"""Plain data models passed between services and adapters. No behaviour, no framework imports."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

Purpose = Literal["password_reset", "password_changed_notice"]


@dataclass
class User:
    id: str
    email: str  # normalised: lower case, trimmed
    display_name: str
    persona_id: str
    password_hash: str | None = None  # None = invited, no password yet
    scope: dict[str, Any] | None = None  # personal override of the persona's default scope
    is_admin: bool = False
    disabled: bool = False
    created_at: float = 0.0
    designation: str | None = None  # shown on the Settings page; the user edits it
    prefs: dict[str, Any] | None = None  # per-user preferences (notification switches), see PREF_KEYS
    source: str | None = None  # "directory" = created and kept in step by the department member directory
    directory_departments: list[str] | None = None  # departments the directory last gave this user
    password_issued_by: str | None = None  # "initial" while the password is one issued for the demo credential file
    session_version: int = 0  # raised to end every session of the user (password change, log out everywhere, disabling)


@dataclass
class Session:
    id: str
    token_hash: str
    user_id: str
    created_at: float
    last_seen: float
    idle_expires_at: float
    absolute_expires_at: float
    remember: bool = False
    data_source: str | None = None  # simulated | sap, chosen at login; None on sessions made before it existed
    renewed_token: str | None = None  # set by resolve when the cookie should be sent again (a new `last`)


@dataclass
class OtpChallenge:
    id: str
    user_id: str
    code_hmac: str
    created_at: float
    expires_at: float
    attempts: int = 0
    consumed: bool = False
    cancelled: bool = False


@dataclass
class ResetToken:
    id: str
    token_hash: str
    user_id: str
    challenge_id: str
    created_at: float
    expires_at: float
    used: bool = False


@dataclass(frozen=True)
class Recipient:
    """Where a code goes. A phone number can be added later without breaking callers."""
    user_id: str
    email: str
    display_name: str = ""


@dataclass(frozen=True)
class DeliveryResult:
    sent: bool
    reason: str = ""


@dataclass
class AuditEvent:
    event: str
    outcome: str = "ok"
    user_id: str | None = None
    identifier_hash: str | None = None
    ip: str | None = None
    user_agent: str | None = None
    detail: dict = field(default_factory=dict)
    at: float = 0.0
