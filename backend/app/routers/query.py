"""Filtered queries, KPIs and single records (used by tables and the assistant's data tools)."""

import json
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from .. import data, data_source, kpis
from ..sap_client import SapRejected
from ..personas import Persona, current_persona

router = APIRouter(prefix="/api", dependencies=[Depends(data_source.bind_data_source)])

RECORD_TYPES = {"order": "orders", "billing-document": "billing", "billing": "billing",
                "production-order": "production-orders", "plan-line": "sales-plan"}


class FilterIn(BaseModel):
    field: str
    op: str
    value: Any


class SortIn(BaseModel):
    column: str
    direction: Literal["asc", "desc"] = "asc"


class QueryIn(BaseModel):
    filters: list[FilterIn] = []
    top: int = Field(50, ge=1, le=data.POOL_LIMIT)  # clamped to the row cap in data.query
    orderBy: SortIn | None = None
    assistant: bool = False  # true = called on behalf of the model: rows are capped at 100


def _run_query(entity: str, body: QueryIn, persona: Persona):
    return data.query(persona, entity, [f.model_dump() for f in body.filters], body.top,
                      body.orderBy.model_dump() if body.orderBy else None, body.assistant)


@router.post("/query/orders")
def query_orders(body: QueryIn, persona: Persona = Depends(current_persona)):
    return _run_query("orders", body, persona)


@router.post("/query/billing")
def query_billing(body: QueryIn, persona: Persona = Depends(current_persona)):
    return _run_query("billing", body, persona)


@router.post("/query/production-orders")
def query_production_orders(body: QueryIn, persona: Persona = Depends(current_persona)):
    return _run_query("production-orders", body, persona)


@router.post("/query/sales-plan")
def query_sales_plan(body: QueryIn, persona: Persona = Depends(current_persona)):
    return _run_query("sales-plan", body, persona)


@router.get("/kpi")
def get_kpi(name: str, entity: str | None = None, filters: str | None = Query(None, description="JSON list"),
            persona: Persona = Depends(current_persona)):
    entity = entity or persona.primary_entity
    data.get_source(persona, entity)  # 403/404 checks
    valid = list(kpis.KPIS[entity])
    if name not in valid:
        raise HTTPException(400, f"Unknown KPI '{name}' for {entity}. Valid: {', '.join(valid)}")
    try:
        parsed = json.loads(filters) if filters else []
    except json.JSONDecodeError:
        raise HTTPException(400, "filters must be a JSON list of {field, op, value}.") from None
    rows, meta = data.load_rows(persona, entity, parsed)
    summary = kpis.summarize(entity, rows)
    return {"ok": True, "name": name, "entity": entity, "value": summary[name], "rowCount": len(rows),
            "currencies": summary.get("currencies"), **meta}


@router.get("/records/{record_type}/{record_id}")
def get_record(record_type: str, record_id: str, persona: Persona = Depends(current_persona)):
    entity = RECORD_TYPES.get(record_type)
    if not entity:
        raise HTTPException(404, f"Unknown record type '{record_type}'. Valid: {', '.join(RECORD_TYPES)}")
    source = data.get_source(persona, entity)
    # Scoped load: a record outside the persona's scope simply isn't found (404, not 403).
    try:
        rows, meta = data.load_rows(persona, entity, [{"field": source.KEY_FIELD, "op": "eq", "value": record_id}])
    except SapRejected:  # e.g. an id that is not even a valid key format
        rows, meta = [], {"source": data_source.mode_label()}
    if not rows:
        raise HTTPException(404, f"{record_type} '{record_id}' not found.")
    return {"ok": True, "type": record_type, "record": rows[0], "source": meta["source"]}
