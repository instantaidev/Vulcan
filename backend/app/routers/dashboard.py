"""Health and persona-scoped dashboard endpoints."""

from fastapi import APIRouter, Depends, Query

from .. import dashboards, data, data_source
from ..personas import Persona, current_persona

router = APIRouter(prefix="/api", dependencies=[Depends(data_source.bind_data_source)])


@router.get("/health")
def health():
    return {"ok": True, "mode": data_source.mode_label()}


@router.get("/sales-orders")
def sales_orders_list(top: int = Query(100, ge=1, le=1000), persona: Persona = Depends(current_persona)):
    rows, _ = data.load_rows(persona, "orders", pool=top)
    return rows[:top]


@router.get("/dashboard")
def dashboard(view: str | None = None, top: int = Query(data.POOL_LIMIT, ge=1, le=data.POOL_LIMIT),
              persona: Persona = Depends(current_persona)):
    """Payload for a dashboard view. Defaults to the persona's home view."""
    return dashboards.build(persona, view or persona.views[0].id, top)
