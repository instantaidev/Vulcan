"""The signed-in user's own account: what the Settings page shows and saves (profile and preferences).

Email is the sign-in identity and is never changed here. Phone numbers are not stored: the client has not allowed it yet.
"""

from __future__ import annotations

from datetime import datetime, timezone

from .models import User

PREF_KEYS = ("emailNotifications", "dashboardAlerts", "marketingUpdates")
NAME_MAX = 80
DESIGNATION_MAX = 80


def preferences_of(user: User) -> dict[str, bool]:
    saved = user.prefs or {}
    return {k: bool(saved.get(k, True)) for k in PREF_KEYS}


def extras(user: User, organisation: str) -> dict:
    """Extra keys of the profile the Settings page and the top bar read (flat, next to the persona's own keys)."""
    member = datetime.fromtimestamp(user.created_at, timezone.utc).date().isoformat() if user.created_at else None
    return {"fullName": user.display_name, "email": user.email, "designation": user.designation, "memberSince": member,
            "organisation": organisation, "location": None}


def clean_text(value: str | None, maximum: int) -> str:
    """Trimmed, single-spaced, without control characters."""
    text = " ".join("".join(ch for ch in (value or "") if ch.isprintable() or ch == " ").split())
    return text[:maximum + 1]  # one over the limit so the caller can tell it was too long
