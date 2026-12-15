"""Password policy (design D5): length over composition, plus a common-password list and history checks."""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from ..ports import PasswordHasher

_COMMON_FILE = Path(__file__).resolve().parent.parent / "data" / "common_passwords.txt"
_TRAILING_NOISE = re.compile(r"[\d\W_]+$")


@dataclass(frozen=True)
class PolicyViolation:
    code: str  # password_policy | password_reused
    rule: str  # short machine name of the failed rule
    message: str  # shown to the user


@lru_cache(maxsize=1)
def common_passwords() -> frozenset[str]:
    lines = _COMMON_FILE.read_text(encoding="utf-8").splitlines()
    return frozenset(line.strip().lower() for line in lines if line.strip() and not line.startswith("#"))


def email_local_part(email: str) -> str:
    return email.split("@", 1)[0].strip().lower()


class PasswordPolicy:
    def __init__(self, hasher: PasswordHasher, min_length: int = 12, max_length: int = 128, history: int = 5):
        self.hasher = hasher
        self.min_length = min_length
        self.max_length = max_length
        self.history = history

    def check(self, password: str, email: str, current_hash: str | None = None,
              previous_hashes: list[str] | None = None) -> PolicyViolation | None:
        """Return the first failing rule, or None when the password is acceptable."""
        if len(password) < self.min_length:
            return PolicyViolation("password_policy", "length",
                                   f"Use at least {self.min_length} characters. A few random words work well.")
        if len(password) > self.max_length:
            return PolicyViolation("password_policy", "length",
                                   f"Use at most {self.max_length} characters.")
        lowered = password.lower()
        common = common_passwords()
        if lowered in common or _TRAILING_NOISE.sub("", lowered) in common:
            return PolicyViolation("password_policy", "common",
                                   "This password is too common. Choose something less guessable.")
        local = email_local_part(email)
        if len(local) >= 3 and local in lowered:
            return PolicyViolation("password_policy", "email",
                                   "Your password must not contain the first part of your email address.")
        for stored in ([current_hash] if current_hash else []) + list(previous_hashes or [])[: self.history]:
            if stored and self.hasher.verify(stored, password):
                return PolicyViolation("password_reused", "reuse",
                                       "Choose a password you have not used recently.")
        return None
