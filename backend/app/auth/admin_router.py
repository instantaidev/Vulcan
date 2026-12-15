"""Admin-only persona management (no UI yet). GET lists, PUT edits; both need a signed-in admin."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from .. import persona_config
from .. import personas_catalog as catalog
from .container import current_container
from .deps import require_admin
from .models import User

router = APIRouter(prefix="/api/admin", tags=["admin"])


@router.get("/personas")
def list_personas(_admin: User = Depends(require_admin)):
    c = current_container()
    return {"personas": c.personas.raw(),
            "catalog": {"views": [vars(v) for v in catalog.VIEWS.values()], "queryTools": catalog.QUERY_TOOLS,
                        "audiences": list(catalog.AUDIENCES), "scopeKeys": list(catalog.SCOPE_KEYS),
                        "kpis": catalog.KPI_NAMES}}


@router.put("/personas/{persona_id}")
def update_persona(persona_id: str, changes: dict, admin: User = Depends(require_admin)):
    """Change fields of one persona. Send only the fields to change (for example {"views": [...]}).
    The result is validated against the catalog; nothing is saved when it is invalid."""
    c = current_container()
    current = c.store.personas.get(persona_id)
    if current is None:
        raise HTTPException(404, f"No persona '{persona_id}'.")
    if "id" in changes and changes["id"] != persona_id:
        raise HTTPException(400, {"code": "persona_invalid", "errors": ["The id of a persona cannot be changed."]})
    merged = {**current, **changes, "id": persona_id}
    errors = persona_config.validate(merged)
    if errors:
        c.auditor.record("persona_update_rejected", "fail", user_id=admin.id, persona=persona_id)
        raise HTTPException(400, {"code": "persona_invalid", "errors": errors})
    cfg = c.personas.save(merged)
    changed = sorted(k for k in persona_config.PersonaConfig.to_dict(cfg) if cfg.to_dict()[k] != current.get(k))
    c.auditor.record("persona_updated", user_id=admin.id, persona=persona_id, changed=changed)
    return cfg.to_dict()
