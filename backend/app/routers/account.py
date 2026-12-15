"""/api/me/profile and /api/me/preferences: the signed-in user's own Settings (AUTH_MODE=local only)."""

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from .. import data_source
from ..auth import account
from ..auth.container import current_container
from ..auth.deps import persona_for, user_from_session

router = APIRouter(prefix="/api/me", tags=["account"], dependencies=[Depends(data_source.bind_data_source)])


def _local_user(request: Request):
    c = current_container()
    if c.settings.auth_mode != "local":
        raise HTTPException(404, "Not available.")
    return user_from_session(request, c), c


class ProfileIn(BaseModel):
    fullName: str | None = Field(default=None, max_length=200)
    designation: str | None = Field(default=None, max_length=200)
    model_config = {"extra": "ignore"}  # email and phone are never changed here


def profile_response(user, c) -> dict:
    return {**persona_for(user, c).profile(), **account.extras(user, c.settings.app_name),
            "dataSource": data_source.current()}


@router.put("/profile")
def put_profile(body: ProfileIn, request: Request):
    user, c = _local_user(request)
    if body.fullName is not None:
        name = account.clean_text(body.fullName, account.NAME_MAX)
        if not name:
            raise HTTPException(422, "Enter your name.")
        if len(name) > account.NAME_MAX:
            raise HTTPException(422, f"Use at most {account.NAME_MAX} characters for the name.")
        user.display_name = name
    if body.designation is not None:
        designation = account.clean_text(body.designation, account.DESIGNATION_MAX)
        if len(designation) > account.DESIGNATION_MAX:
            raise HTTPException(422, f"Use at most {account.DESIGNATION_MAX} characters for the designation.")
        user.designation = designation or None
    c.store.users.update(user)
    c.auditor.record("profile_updated", user_id=user.id)
    return profile_response(user, c)


class PreferencesIn(BaseModel):
    emailNotifications: bool | None = None
    dashboardAlerts: bool | None = None
    marketingUpdates: bool | None = None
    model_config = {"extra": "ignore"}


@router.get("/preferences")
def get_preferences(request: Request):
    user, _ = _local_user(request)
    return account.preferences_of(user)


@router.put("/preferences")
def put_preferences(body: PreferencesIn, request: Request):
    user, c = _local_user(request)
    prefs = account.preferences_of(user)
    prefs.update({k: v for k, v in body.model_dump().items() if v is not None})
    user.prefs = prefs
    c.store.users.update(user)
    c.auditor.record("preferences_updated", user_id=user.id)
    return prefs
