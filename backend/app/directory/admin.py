"""Management's view of the member table: list, add and change users and their departments (design D8).

Pure over a `DirectoryRepository`: every list is a fresh read, every write is a set of rows for `upsert` (a parameterised
MERGE). Nothing here sets, reads or stores a password or any other secret. Switching a user off is `active = false`;
Remove user (client, 7 Dec 2026) deletes the user's rows, and the sync then disables the login (the app account and its
history stay, so the user can be added again later).
"""

from __future__ import annotations

from datetime import datetime

from .models import ALL_DEPARTMENTS, ROLE_RANK, ROLES, MemberRow, normalise_email, problem
from .repository import DirectoryRepository

ALL = "ALL"  # the department a management row without one is stored under


class MemberError(Exception):
    """A refused request: `status` is the HTTP code, `field` the input at fault, `current` the member as it stands now."""

    def __init__(self, status: int, message: str, field: str | None = None, current: dict | None = None):
        super().__init__(message)
        self.status, self.message, self.field, self.current = status, message, field, current


def _version(rows: list[MemberRow]) -> str:
    stamps = [r.updated_at for r in rows if r.updated_at]
    return max(stamps).isoformat() if stamps else ""


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _group(rows: list[MemberRow]) -> dict[str, list[MemberRow]]:
    out: dict[str, list[MemberRow]] = {}
    for raw in rows:
        r = raw.normalised()
        out.setdefault(r.email, []).append(r)
    return out


def _entry(email: str, rows: list[MemberRow], order: dict[str, int], outside: bool) -> dict:
    latest = max(rows, key=lambda r: r.updated_at.timestamp() if r.updated_at else 0)
    live = [r for r in rows if r.active]
    role = max((r.role for r in (live or rows)), key=lambda x: ROLE_RANK.get(x, 0))
    depts = sorted(rows, key=lambda r: (order.get(r.department, 999), r.department))
    return {
        "email": email, "name": latest.display_name, "role": role, "active": bool(live),
        "departments": [{"department": r.department or ALL, "active": r.active} for r in depts],
        "activeDepartments": [r.department or ALL for r in depts if r.active],
        "updatedAt": _iso(latest.updated_at), "updatedBy": latest.updated_by,
        "version": _version(rows), "managedOutside": outside,
    }


def _users_outside(users) -> set[str]:
    """Emails of app users the directory did not create: the sync never touches them, so the page does not edit them."""
    return {u.email for u in users if getattr(u, "source", None) != "directory"}


def list_members(repo: DirectoryRepository, users, valid_departments, labels: dict[str, str] | None = None) -> dict:
    """Every user in the table, grouped by email, read from BigQuery now."""
    valid = list(valid_departments)
    order = {d: i for i, d in enumerate(valid)}
    outside = _users_outside(users)
    grouped = _group(repo.rows())
    members = [_entry(email, rows, order, email in outside) for email, rows in grouped.items()]
    members.sort(key=lambda m: (not m["active"], m["name"].lower(), m["email"]))
    return {"members": members, "roles": list(ROLES),
            "departments": [{"id": d, "label": (labels or {}).get(d, d)} for d in valid]}


def _snapshot(entry: dict | None) -> dict | None:
    if entry is None:
        return None
    return {"name": entry["name"], "role": entry["role"], "active": entry["active"],
            "departments": entry["activeDepartments"]}


def _target_departments(role: str, departments: list[str], valid: set[str]) -> list[str]:
    """Normalised, de-duplicated departments. A management user with none is stored under ALL."""
    seen: list[str] = []
    for d in departments or []:
        d = (d or "").strip().upper()
        if d in ALL_DEPARTMENTS:
            continue
        if d not in valid:
            raise MemberError(422, f"Unknown department '{d}'.", "departments")
        if d not in seen:
            seen.append(d)
    if not seen:
        if role == "management":
            return [ALL]
        raise MemberError(422, "Choose at least one department.", "departments")
    return seen


def _check(email: str, name: str, role: str, valid: set[str]) -> tuple[str, str, str]:
    email, name, role = normalise_email(email), " ".join((name or "").split()), (role or "").strip().lower()
    # the row model owns the rules for email, name and role: a problem names the input at fault
    why = problem(MemberRow(email, name, ALL if role == "management" else next(iter(valid), ""), role).normalised(), valid)
    if why:
        field = {"malformed email": "email", "missing name": "name", "unknown role": "role"}.get(why)
        raise MemberError(422, f"{why[0].upper()}{why[1:]}.", field)
    return email, name, role


def add_member(repo: DirectoryRepository, users, actor: str, now: datetime, valid_departments, email: str, name: str,
               departments: list[str], role: str) -> dict:
    valid = set(valid_departments)
    email, name, role = _check(email, name, role, valid)
    if email in _group(repo.rows()):
        raise MemberError(409, f"{email} is already in the table. Change that user instead.", "email")
    target = _target_departments(role, departments, valid)
    rows = [MemberRow(email, name, d, role, True, now, actor) for d in target]
    repo.upsert(rows)
    after = _entry(email, rows, {d: i for i, d in enumerate(valid_departments)}, False)
    return {"before": None, "after": _snapshot(after), "member": after, "written": len(rows)}


def change_member(repo: DirectoryRepository, users, actor: str, now: datetime, valid_departments, email: str,
                  expected_version: str, name: str | None = None, role: str | None = None,
                  departments: list[str] | None = None, active: bool | None = None) -> dict:
    valid = set(valid_departments)
    order = {d: i for i, d in enumerate(valid_departments)}
    email = normalise_email(email)
    rows = _group(repo.rows()).get(email)  # re-read just before writing: the version check is against the table now
    if not rows:
        raise MemberError(404, f"{email} is not in the table.")
    outside = email in _users_outside(users)
    current = _entry(email, rows, order, outside)
    if current["version"] != (expected_version or ""):
        raise MemberError(409, "This user was changed by someone else. The current values are shown; review and save again.",
                          None, current)
    if outside:
        raise MemberError(409, "This user is managed outside the directory and cannot be changed here.", None, current)
    name = current["name"] if name is None else name
    role = current["role"] if role is None else role
    active = current["active"] if active is None else active
    _, name, role = _check(email, name, role, valid)
    if email == normalise_email(actor):  # nobody can lock the last manager out
        if role != "management":
            raise MemberError(422, "You cannot remove your own management role.", "role")
        if not active:
            raise MemberError(422, "You cannot deactivate yourself.", "active")
    wanted = _target_departments(role, departments if departments is not None else current["activeDepartments"], valid) \
        if active else []
    by_dept = {r.department or ALL: r for r in rows}
    out: list[MemberRow] = []
    for dept in sorted(set(by_dept) | set(wanted), key=lambda d: (order.get(d, 999), d)):
        old = by_dept.get(dept)
        row = MemberRow(email, name, dept, role, dept in wanted, now, actor)
        if old is None or not old.same_content(row):
            out.append(row)
    if not out:
        return {"before": _snapshot(current), "after": _snapshot(current), "member": current, "written": 0}
    repo.upsert(out)
    final = _group(repo.rows()).get(email, [])
    after = _entry(email, final, order, False)
    return {"before": _snapshot(current), "after": _snapshot(after), "member": after, "written": len(out)}


def remove_member(repo: DirectoryRepository, users, actor: str, valid_departments, email: str, expected_version: str) -> dict:
    """Take a user out of the member table (every department row). Same guards as a change: the version read on the page,
    not a user managed outside the directory, and never yourself."""
    order = {d: i for i, d in enumerate(valid_departments)}
    email = normalise_email(email)
    rows = _group(repo.rows()).get(email)  # re-read just before writing
    if not rows:
        raise MemberError(404, f"{email} is not in the table.")
    outside = email in _users_outside(users)
    current = _entry(email, rows, order, outside)
    if current["version"] != (expected_version or ""):
        raise MemberError(409, "This user was changed by someone else. The current values are shown; review and try again.",
                          None, current)
    if outside:
        raise MemberError(409, "This user is managed outside the directory and cannot be removed here.", None, current)
    if email == normalise_email(actor):
        raise MemberError(422, "You cannot remove yourself.")
    repo.delete(email)
    return {"before": _snapshot(current), "after": None, "member": current, "written": len(rows)}
