"""Keep app users in step with the member table (design D3).

`plan_sync` is a pure function: directory rows + current users -> actions. `apply_sync` carries them out, with audit
events (`via=directory`). `DirectorySyncer` runs it at startup and then when the table's modified time changes.
Users the directory did not create (`source != "directory"`) are never touched. Users are never deleted.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, field

from ..auth.models import User
from ..auth.services.common import new_id
from .models import Member, MemberRow, group_by_email
from .repository import DirectoryRepository

log = logging.getLogger("directory")
SOURCE = "directory"
PLANNER_PERSONA = "department-planner"
ADMIN_PERSONA = "department-admin"
MANAGEMENT_PERSONA = "management"
CHECK_EVERY_SECONDS = 300


def persona_for_role(role: str) -> str:
    return {"admin": ADMIN_PERSONA, "management": MANAGEMENT_PERSONA}.get(role, PLANNER_PERSONA)


def scope_for(member: Member) -> dict | None:
    """Management sees every department: no personal scope. Everyone else is limited to their departments."""
    return None if member.role == "management" else {"divisions": list(member.departments)}


@dataclass(frozen=True)
class Action:
    kind: str  # create | update | disable | enable | skip
    email: str
    member: Member | None = None
    message: str = ""

    def describe(self) -> str:
        depts = f" ({', '.join(self.member.departments)})" if self.member else ""
        return f"{self.kind:<8} {self.email}{depts}" + (f"  {self.message}" if self.message else "")


def plan_sync(rows: list[MemberRow], users: list[User], valid_departments) -> list[Action]:
    members, skipped = group_by_email(rows, valid_departments)
    by_email = {u.email: u for u in users}
    actions = [Action("skip", row.email or "?", message=f"{row.department or '?'}: {why}") for row, why in skipped]
    for email, m in members.items():
        user = by_email.get(email)
        if user is None:
            actions.append(Action("create", email, m))
        elif user.source != SOURCE:
            actions.append(Action("skip", email, m, "an existing user that the directory did not create is left unchanged"))
        else:
            # A user the sync disabled has no departments recorded; one an administrator disabled keeps them.
            if user.disabled and user.directory_departments is None:
                actions.append(Action("enable", email, m))
            if (user.display_name != m.name or list(user.directory_departments or []) != list(m.departments)
                    or user.persona_id != persona_for_role(m.role)
                    or user.scope != scope_for(m)):
                actions.append(Action("update", email, m))
    for user in users:
        if user.source == SOURCE and not user.disabled and user.email not in members:
            actions.append(Action("disable", user.email, message="no active rows left in the directory"))
    return actions


@dataclass
class SyncResult:
    created: int = 0
    updated: int = 0
    disabled: int = 0
    enabled: int = 0
    skipped: int = 0
    warnings: list[str] = field(default_factory=list)

    def summary(self) -> str:
        return (f"created {self.created}, updated {self.updated}, disabled {self.disabled}, "
                f"re-enabled {self.enabled}, skipped {self.skipped}")


def apply_sync(actions: list[Action], c) -> SyncResult:
    """Carry out the actions on the auth container `c`. Passwords are never set or read here."""
    out = SyncResult()
    for a in actions:
        if a.kind == "skip":
            out.skipped += 1
            out.warnings.append(f"{a.email}: {a.message}")
            continue
        if a.kind == "create":
            persona = persona_for_role(a.member.role)
            if c.personas.get(persona) is None:
                out.skipped += 1
                out.warnings.append(f"{a.email}: persona '{persona}' is not available; run import-personas")
                continue
            depts = list(a.member.departments)
            user = User(id=new_id(), email=a.email, display_name=a.member.name, persona_id=persona, password_hash=None,
                        scope=scope_for(a.member), created_at=c.clock.now(), source=SOURCE, directory_departments=depts)
            c.store.users.add(user)
            c.auditor.record("user_created", user_id=user.id, admin=False, has_password=False, via=SOURCE,
                             departments=depts)
            out.created += 1
            continue
        user = c.store.users.get_by_email(a.email)
        if user is None or user.source != SOURCE:
            continue
        if a.kind == "update":
            depts = list(a.member.departments)
            user.display_name, user.persona_id = a.member.name, persona_for_role(a.member.role)
            user.scope, user.directory_departments = scope_for(a.member), depts
            c.store.users.update(user)
            c.auditor.record("user_updated", user_id=user.id, via=SOURCE, departments=depts)
            out.updated += 1
        elif a.kind == "disable":
            user.disabled, user.directory_departments = True, None
            c.store.users.update(user)
            c.sessions.revoke_all_for_user(user.id)
            c.auditor.record("user_disabled", user_id=user.id, via=SOURCE)
            out.disabled += 1
        elif a.kind == "enable":
            user.disabled = False
            c.store.users.update(user)
            c.auditor.record("user_enabled", user_id=user.id, via=SOURCE)
            out.enabled += 1
    return out


class DirectorySyncer:
    """Runs the sync. `run_once(force)` reads the table only when its modified time changed (a free metadata call)."""

    def __init__(self, repo: DirectoryRepository, container, valid_departments):
        self._repo, self._c, self._valid = repo, container, list(valid_departments)
        self._last_modified = None
        self._failing = False
        self._stop = threading.Event()
        self._lock = threading.Lock()

    def _fail(self, exc: Exception) -> None:
        if not self._failing:  # one warning per failure streak
            log.warning("Directory sync could not read BigQuery: %s. Existing users keep working; retrying.",
                        getattr(exc, "message", None) or exc)
        self._failing = True

    def run_once(self, force: bool = False) -> SyncResult | None:
        with self._lock:
            try:
                modified = self._repo.modified_at()
                if modified is None:
                    if not self._failing:
                        log.warning("Directory table does not exist yet: run `python -m app.directory.cli push`.")
                    self._failing = True
                    return None
                if not force and modified == self._last_modified:
                    self._failing = False
                    return SyncResult()
                rows = self._repo.rows()
            except Exception as exc:  # noqa: BLE001  (credentials, network, quota: keep the users we have)
                self._fail(exc)
                return None
            self._failing = False
            result = SyncResult()
            if not rows and any(u.source == SOURCE and not u.disabled for u in self._c.store.users.list()):
                # An empty table is far more likely an accident than a request to disable everyone.
                log.warning("Directory table is empty: no user was disabled.")
                self._last_modified = modified
                return result
            result = apply_sync(plan_sync(rows, self._c.store.users.list(), self._valid), self._c)
            for w in result.warnings:
                log.warning("Directory: %s", w)
            if result.created or result.updated or result.disabled or result.enabled:
                log.info("Directory sync: %s", result.summary())
            self._last_modified = modified
            return result

    def run_now(self) -> SyncResult | None:
        """Sync at once, whatever the table's modified time says (after an admin write). Shares the lock with the loop."""
        return self.run_once(force=True)

    def start(self) -> threading.Thread:
        def loop() -> None:
            self.run_once(force=True)
            while not self._stop.wait(CHECK_EVERY_SECONDS):
                self.run_once()
        t = threading.Thread(target=loop, name="directory-sync", daemon=True)
        t.start()
        return t

    def stop(self) -> None:
        self._stop.set()
