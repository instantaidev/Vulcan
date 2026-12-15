"""Persona catalog and the logged-in persona's profile."""

from fastapi import APIRouter, Depends, HTTPException, Request

from .. import data_source
from ..personas import PERSONAS, Persona, current_persona

router = APIRouter(prefix="/api", dependencies=[Depends(data_source.bind_data_source)])


@router.get("/personas")
def list_personas():
    """The demo login page's persona cards. Only exists in AUTH_MODE=demo."""
    from ..auth.container import current_container
    if current_container().settings.auth_mode != "demo":
        raise HTTPException(404, "Not available.")
    return [p.public() for p in PERSONAS.values()]


@router.get("/me")
def me(request: Request, persona: Persona = Depends(current_persona)):
    from ..auth import account
    from ..auth.container import current_container
    from ..auth.deps import user_from_session
    c = current_container()
    extras = account.extras(user_from_session(request, c), c.settings.app_name) if c.settings.auth_mode == "local" else {}
    return {**persona.profile(), **extras, "dataSource": data_source.current()}
