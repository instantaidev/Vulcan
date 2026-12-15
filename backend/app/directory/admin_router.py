"""/api/management/members: management lists, adds, changes and removes users and their departments (design D8).

Needs a signed-in user whose persona has `manage-members` (local auth only). BigQuery stays the single store: each write
is one parameterised MERGE through `BigQueryDirectory.upsert`, then the directory sync runs at once so the user's login and
the departments they see change without waiting for the 5-minute check. No password or secret is read or written here.
"""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from ..auth.container import current_container
from ..auth.deps import persona_for, user_from_session
from ..auth.models import User
from ..planning.config import get as planning_config
from . import admin
from .admin import MemberError

router = APIRouter(prefix="/api/management/members", tags=["management"])
CAPABILITY = "manage-members"


def require_manager(request: Request) -> User:
    c = current_container()
    if c.settings.auth_mode != "local":
        raise HTTPException(403, "Managing users needs a signed-in account.")
    user = user_from_session(request, c)
    if CAPABILITY not in persona_for(user, c).capabilities:
        raise HTTPException(403, "You cannot manage users (needs the manage-members capability).")
    return user


def _repo():
    repo = current_container().directory_repo
    if repo is None:
        raise HTTPException(503, "The member table is not configured on this server (BigQuery settings are missing).")
    return repo


def _fail(e: MemberError) -> HTTPException:
    detail = {"message": e.message}
    if e.field:
        detail["field"] = e.field
    if e.current is not None:
        detail["current"] = e.current
    return HTTPException(e.status, detail)


def _labels() -> tuple[list[str], dict[str, str]]:
    cfg = planning_config()
    return cfg.division_ids(), {d.id: d.label for d in cfg.divisions}


def _after_write(c, actor: User, email: str, result: dict, event: str = "member.change") -> dict:
    """Audit the change and run the directory sync now. A failed sync does not undo the write: it runs again in 5 minutes."""
    c.auditor.record(event, user_id=actor.id, identifier=email, before=result["before"], after=result["after"],
                     written=result["written"])
    syncer = c.directory_syncer
    if syncer is None:
        return {"applied": None, "note": "The directory sync is off here: the app will update on the next sync."}
    res = syncer.run_now()
    if res is None:
        return {"applied": None, "note": "Saved. The app could not run the sync just now and will update on the next sync."}
    return {"applied": {"created": res.created, "updated": res.updated, "disabled": res.disabled, "enabled": res.enabled},
            "note": None}


@router.get("")
def list_members(actor: User = Depends(require_manager)):
    c = current_container()
    valid, labels = _labels()
    try:
        out = admin.list_members(_repo(), c.store.users.list(), valid, labels)
    except HTTPException:
        raise
    except Exception:  # noqa: BLE001  (BigQuery down, credentials, quota)
        raise HTTPException(502, "The member table could not be read from BigQuery. Please try again in a few minutes.") from None
    me = actor.email.lower()
    for m in out["members"]:
        m["isYou"] = m["email"] == me
    out["syncEnabled"] = c.directory_syncer is not None
    return out


class AddIn(BaseModel):
    email: str
    name: str
    departments: list[str] = []
    role: str = "planner"


class ChangeIn(BaseModel):
    expectedVersion: str
    name: str | None = None
    role: str | None = None
    departments: list[str] | None = None
    active: bool | None = None


@router.post("", status_code=201)
def add_member(body: AddIn, actor: User = Depends(require_manager)):
    c = current_container()
    valid, _ = _labels()
    try:
        result = admin.add_member(_repo(), c.store.users.list(), actor.email, datetime.now(timezone.utc), valid, body.email, body.name,
                                  body.departments, body.role)
    except MemberError as e:
        raise _fail(e) from None
    return {"member": result["member"], **_after_write(c, actor, result["member"]["email"], result)}


@router.patch("/{email}")
def change_member(email: str, body: ChangeIn, actor: User = Depends(require_manager)):
    c = current_container()
    valid, _ = _labels()
    try:
        result = admin.change_member(_repo(), c.store.users.list(), actor.email, datetime.now(timezone.utc), valid, email,
                                     body.expectedVersion, body.name, body.role, body.departments, body.active)
    except MemberError as e:
        raise _fail(e) from None
    if not result["written"]:
        return {"member": result["member"], "applied": None, "note": "Nothing changed."}
    return {"member": result["member"], **_after_write(c, actor, result["member"]["email"], result)}


@router.delete("/{email}")
def remove_member(email: str, expectedVersion: str, actor: User = Depends(require_manager)):
    """Remove user (client, 7 Dec 2026): the user's rows leave the table and the sync switches their login off at once."""
    c = current_container()
    valid, _ = _labels()
    try:
        result = admin.remove_member(_repo(), c.store.users.list(), actor.email, valid, email, expectedVersion)
    except MemberError as e:
        raise _fail(e) from None
    return {"removed": result["member"]["email"], **_after_write(c, actor, result["member"]["email"], result, "member.remove")}
