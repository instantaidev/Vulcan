"""The one place where persona scope is applied. Every data endpoint loads rows through here."""

from fastapi import HTTPException

from . import data_source, filters
from .personas import Persona
from .sources import SOURCES

POOL_LIMIT = 1000  # max rows pulled from SAP per request, then filtered/sorted in memory
ASSISTANT_ROW_CAP = 100  # max rows ever returned to the model
UI_ROW_CAP = 500


def get_source(persona: Persona, entity: str):
    if entity not in SOURCES:
        raise HTTPException(404, f"Unknown entity '{entity}'. Valid: {', '.join(SOURCES)}")
    if entity not in persona.entities:
        raise HTTPException(403, f"{persona.role} cannot access '{entity}' data. "
                                 f"Allowed: {', '.join(persona.entities)}")
    return SOURCES[entity]


def no_scope_access(persona: Persona, source) -> bool:
    """True when the persona's scope names a dimension this source is limited by but lists nothing in it: an empty
    list means no data, never all data (SEC-002, 9 Dec 2026; a department planner with no departments). A scope
    without the key (management, admin) is not limited."""
    for key, field in (("plants", "PLANT_FIELD"), ("divisions", "DIVISION_FIELD")):
        if getattr(source, field, None) and key in persona.scope and not persona.scope.get(key):
            return True
    return False


def scope_filters(persona: Persona, source) -> list[dict]:
    """Filters the persona can never remove. Added after the user's own filters (AND)."""
    out = []
    plants = persona.scope.get("plants")
    if plants and getattr(source, "PLANT_FIELD", None):
        # Only one plant per persona today; extend to an `in` operator if several are needed.
        out.append({"field": source.PLANT_FIELD, "op": "eq", "value": plants[0]})
    divisions = persona.scope.get("divisions")
    if divisions and getattr(source, "DIVISION_FIELD", None):
        out.append({"field": source.DIVISION_FIELD, "op": "in", "value": list(divisions)})
    return out


def load_rows(persona: Persona, entity: str, user_filters: list[dict] | None = None,
              pool: int = POOL_LIMIT) -> tuple[list[dict], dict]:
    """Scoped, filtered rows (unsorted-by-user, default order) plus pool metadata."""
    source = get_source(persona, entity)
    all_filters = filters.validate(source, user_filters or []) + scope_filters(persona, source)
    if no_scope_access(persona, source):  # fail closed before any SAP / BigQuery call
        return [], {"source": data_source.mode_label(), "poolLimited": False}
    odata = None if data_source.is_simulated() else filters.build_odata(source, all_filters)
    fetched = source.fetch(pool, odata)
    rows = filters.apply_in_memory(fetched, all_filters)
    limited = len(fetched) >= pool and not getattr(source, "UNLIMITED", False)
    meta = {"source": data_source.mode_label(), "poolLimited": limited}
    if limited:
        meta["note"] = (f"Covers at most the {pool:,} most recent matching records, so counts and totals "
                        "can be lower than the full SAP dataset.")
    return rows, meta


def sort_rows(source, rows: list[dict], order_by: dict | None) -> list[dict]:
    column, direction = (order_by or {}).get("column"), (order_by or {}).get("direction", "asc")
    if not order_by:
        column, direction = source.DEFAULT_SORT
    if column not in source.FILTER_FIELDS:
        raise HTTPException(400, f"Cannot sort by '{column}'. Sortable: {', '.join(source.FILTER_FIELDS)}")
    if direction not in ("asc", "desc"):
        raise HTTPException(400, "Sort direction must be 'asc' or 'desc'.")
    return sorted(rows, key=lambda r: (r.get(column) is None, r.get(column)), reverse=direction == "desc")


def query(persona: Persona, entity: str, user_filters: list[dict], top: int,
          order_by: dict | None, assistant: bool = False) -> dict:
    source = get_source(persona, entity)
    cap = ASSISTANT_ROW_CAP if assistant else UI_ROW_CAP
    rows, meta = load_rows(persona, entity, user_filters)
    rows = sort_rows(source, rows, order_by)
    returned = rows[: min(top, cap)]
    return {"ok": True, "entity": entity, "rows": returned, "returned": len(returned),
            "total": len(rows), "truncated": len(returned) < len(rows), **meta}
