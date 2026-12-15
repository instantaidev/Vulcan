"""Gemini Live endpoints."""

from fastapi import APIRouter, Depends, HTTPException

from .. import config, data_source, live
from ..personas import Persona, current_persona

router = APIRouter(prefix="/api/live", dependencies=[Depends(data_source.bind_data_source)])


@router.get("/status")
def status():
    """Tells the UI whether to show the assistant at all (never exposes the key).

    enabled=false (the phase 1 default) means: no assistant button, nothing about Gemini revealed.
    """
    if not config.ASSISTANT_ENABLED:
        return {"enabled": False}
    return {"enabled": True, "configured": bool(config.GEMINI_API_KEY),
            "model": config.GEMINI_LIVE_MODEL, "voice": config.GEMINI_VOICE}


@router.post("/token")
def token(persona: Persona = Depends(current_persona)):
    if not config.ASSISTANT_ENABLED:
        raise HTTPException(404, "The assistant is switched off (ASSISTANT_ENABLED=false).")
    return live.mint_token(persona)
