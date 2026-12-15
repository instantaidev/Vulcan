"""Rows of the member table, their validation, and the per-email grouping the sync works from."""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import datetime

ROLES = ("planner", "admin", "management")
ALL_DEPARTMENTS = ("", "ALL")  # a management row may name no department: they see every one
ROLE_RANK = {"planner": 0, "admin": 1, "management": 2}
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def normalise_email(email: str | None) -> str:
    return (email or "").strip().lower()


@dataclass(frozen=True)
class MemberRow:
    """One (email, department) pair: the table's row."""
    email: str
    display_name: str
    department: str
    role: str = "planner"
    active: bool = True
    updated_at: datetime | None = None
    updated_by: str | None = None

    def normalised(self) -> "MemberRow":
        return replace(self, email=normalise_email(self.email), display_name=" ".join((self.display_name or "").split()),
                       department=(self.department or "").strip().upper(), role=(self.role or "planner").strip().lower())

    def key(self) -> tuple[str, str]:
        return (self.email, self.department)

    def same_content(self, other: "MemberRow") -> bool:
        return (self.display_name, self.role, self.active) == (other.display_name, other.role, other.active)


def problem(row: MemberRow, valid_departments) -> str | None:
    """Why the app will skip this row, or None when it is usable."""
    if not EMAIL_RE.match(row.email or ""):
        return "malformed email"
    if not (row.display_name or "").strip():
        return "missing name"
    if row.role not in ROLES:
        return "unknown role"
    if row.role == "management" and row.department in ALL_DEPARTMENTS:
        return None
    if row.department not in set(valid_departments):
        return "unknown department"
    return None


@dataclass(frozen=True)
class Member:
    email: str
    name: str
    departments: tuple[str, ...]
    role: str  # planner | admin | management (the highest role among the email's rows)


def group_by_email(rows: list[MemberRow], valid_departments) -> tuple[dict[str, Member], list[tuple[MemberRow, str]]]:
    """Active, usable rows grouped by email, with each member's departments in `planning.yaml` order (so the first one, the
    department that opens by default, does not depend on how BigQuery happens to return rows); plus (row, reason) for skipped
    rows. Inactive rows are not skipped: they simply do not count."""
    valid = list(valid_departments)
    members: dict[str, dict] = {}
    skipped: list[tuple[MemberRow, str]] = []
    for raw in rows:
        row = raw.normalised()
        why = problem(row, valid)
        if why:
            skipped.append((row, why))
            continue
        if not row.active:
            continue
        m = members.setdefault(row.email, {"name": row.display_name, "departments": [], "role": "planner"})
        if row.department in valid and row.department not in m["departments"]:
            m["departments"].append(row.department)
        if ROLE_RANK[row.role] > ROLE_RANK[m["role"]]:
            m["role"] = row.role
    order = {d: i for i, d in enumerate(valid)}
    out = {email: Member(email, m["name"], tuple(sorted(m["departments"], key=order.__getitem__)), m["role"])
           for email, m in members.items()}
    return out, skipped
