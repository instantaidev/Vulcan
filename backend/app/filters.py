"""Whitelisted filters. The model/client sends {field, op, value}; we never accept raw OData."""

from datetime import date
from typing import Any

from fastapi import HTTPException

OPS_BY_TYPE = {
    "str": {"eq", "ne", "contains"},
    "num": {"eq", "ne", "gt", "ge", "lt", "le", "between"},
    "date": {"eq", "ne", "gt", "ge", "lt", "le", "between"},
    "enum": {"eq", "ne"},
    "bool": {"eq", "ne"},
}


def _bad(msg: str) -> HTTPException:
    return HTTPException(400, msg)


def _coerce(spec: dict, field: str, op: str, value: Any) -> Any:
    kind = spec["type"]
    if op == "between":
        if not isinstance(value, (list, tuple)) or len(value) != 2:
            raise _bad(f"Filter '{field}' with op 'between' needs value [from, to].")
        return [_coerce(spec, field, "eq", v) for v in value]
    if kind == "str":
        return str(value).strip()
    if kind == "num":
        try:
            return float(value)
        except (TypeError, ValueError):
            raise _bad(f"Filter '{field}' needs a number, got {value!r}.") from None
    if kind == "date":
        try:
            return date.fromisoformat(str(value)[:10]).isoformat()
        except ValueError:
            raise _bad(f"Filter '{field}' needs a date as YYYY-MM-DD, got {value!r}.") from None
    if kind == "bool":
        if isinstance(value, bool):
            return value
        if str(value).lower() in ("true", "false"):
            return str(value).lower() == "true"
        raise _bad(f"Filter '{field}' needs true or false, got {value!r}.")
    if kind == "enum":
        allowed = list(spec["enum"])
        match = next((a for a in allowed if a.lower() == str(value).lower()), None)
        if match is None:
            raise _bad(f"Filter '{field}' must be one of: {', '.join(allowed)}. Got {value!r}.")
        return match
    raise _bad(f"Unsupported filter type for '{field}'.")


def validate(source, filters: list[dict]) -> list[dict]:
    """Check fields/operators against the source's whitelist and normalize the values."""
    fields = source.FILTER_FIELDS
    clean = []
    for f in filters or []:
        field, op, value = f.get("field"), f.get("op"), f.get("value")
        if field not in fields:
            raise _bad(f"Unknown filter field '{field}'. Allowed fields: {', '.join(fields)}.")
        allowed_ops = OPS_BY_TYPE[fields[field]["type"]]
        if op not in allowed_ops:
            raise _bad(f"Operator '{op}' is not allowed for '{field}'. "
                       f"Allowed: {', '.join(sorted(allowed_ops))}.")
        clean.append({"field": field, "op": op, "value": _coerce(fields[field], field, op, value)})
    return clean


# ------------------------------------------------------------ in-memory matching
def _matches_one(row_value: Any, op: str, value: Any) -> bool:
    if row_value is None:
        return False
    if op == "contains":
        return str(value).lower() in str(row_value).lower()
    if op == "between":
        return value[0] <= row_value <= value[1]
    if op == "in":  # only used by persona scope (divisions), never accepted from a client
        return row_value in value
    return {
        "eq": row_value == value, "ne": row_value != value, "gt": row_value > value,
        "ge": row_value >= value, "lt": row_value < value, "le": row_value <= value,
    }[op]


def apply_in_memory(rows: list[dict], filters: list[dict]) -> list[dict]:
    """Always applied (also in sandbox mode), so derived fields and scope are guaranteed."""
    for f in filters:
        rows = [r for r in rows if _matches_one(r.get(f["field"]), f["op"], f["value"])]
    return rows


# ------------------------------------------------------------------- OData V2
def _literal(kind: str, value: Any, spec: dict) -> str:
    if kind == "enum":
        value = spec["enum"][value]
        if isinstance(value, bool):
            return "true" if value else "false"
        return "'" + str(value).replace("'", "''") + "'"
    if kind == "str":
        return "'" + str(value).replace("'", "''") + "'"
    if kind == "num":
        return f"{value:g}M"
    if kind == "date":
        return f"datetime'{value}T00:00:00'"
    if kind == "bool":
        return "true" if value else "false"
    raise ValueError(kind)


def build_odata(source, filters: list[dict]) -> str | None:
    """$filter for the parts SAP can evaluate. Derived fields are left to apply_in_memory."""
    parts = []
    for f in filters:
        spec = source.FILTER_FIELDS[f["field"]]
        sap, kind, op, value = spec["sap"], spec["type"], f["op"], f["value"]
        if sap is None:
            continue
        if op == "contains":
            parts.append(f"substringof({_literal(kind, value, spec)},{sap})")
        elif op == "between":
            lo, hi = (_literal(kind, v, spec) for v in value)
            parts.append(f"({sap} ge {lo} and {sap} le {hi})")
        else:
            parts.append(f"{sap} {op} {_literal(kind, value, spec)}")
    return " and ".join(parts) or None


