"""Column filters of the Employee tables: `col.<name>=value` on the lines and delays endpoints.

A fixed allow-list: text columns match a case-insensitive substring, the others match exactly (a date column also
matches a year or a month: `2026`, `2026-12`). The filters are applied
after the persona's scope, so they can only narrow what the user may already see.
"""

from __future__ import annotations

import re
from typing import Callable, Mapping

from fastapi import HTTPException

from . import calendar as cal
from .models import PlanLine

MAX_VALUE = 100
_DATE_PREFIX = re.compile(r"\d{4}(-(0[1-9]|1[0-2])(-(0[1-9]|[12]\d|3[01]))?)?")


def _week(l: PlanLine) -> str:
    return "Not planned" if l.not_planned else cal.week_label(l.planned_week)


_WEEK_VALUE = re.compile(r"(\d{4})-W(\d{1,2})")


def _planned_week_matches(l: PlanLine, wanted: str) -> bool:
    """The Planned Week picker sends `none` (not planned), `YYYY`, `YYYY-MM` (weeks whose Thursday is in that month,
    the same rule as Planned Month) or `YYYY-Www`. The old exact labels (`W48`, `Not planned`) still work."""
    w = wanted.strip()
    if w.lower() in ("none", "not planned"):
        return l.not_planned
    if l.not_planned:
        return False
    if m := _WEEK_VALUE.fullmatch(w.upper()):
        return (l.planned_fy, l.planned_week) == (int(m[1]), int(m[2]))
    if _DATE_PREFIX.fullmatch(w) and len(w) <= 7:
        return l.planned_month.startswith(w)
    return _week(l).lower() == w.lower()


def _planned_month_matches(l: PlanLine, wanted: str) -> bool:
    """The Planned Month picker sends `none` (not planned), `YYYY` or `YYYY-MM`."""
    w = wanted.strip()
    if w.lower() in ("none", "not planned"):
        return l.not_planned
    if l.not_planned or not (_DATE_PREFIX.fullmatch(w) and len(w) <= 7):
        return False
    return l.planned_month.startswith(w)


def _delay_week(l: PlanLine) -> str:
    return str(round(l.late_by_weeks)) if l.is_delayed else ""


# name -> (kind, value getter). Numbers compare by value, everything else as text.
COLUMNS: dict[str, tuple[str, Callable[[PlanLine], object]]] = {
    "soNumber": ("text", lambda l: l.src.sales_order),
    "item": ("text", lambda l: l.src.item),
    "schLine": ("text", lambda l: l.src.schedule_line),
    "customer": ("text", lambda l: l.customer_name),
    "material": ("text", lambda l: l.src.material),
    "description": ("text", lambda l: l.src.product),
    "customerPo": ("text", lambda l: l.src.customer_po or ""),
    "remarks": ("exact", lambda l: l.state.remarks or ""),
    "status": ("exact", lambda l: l.status),
    "orderQty": ("number", lambda l: l.src.qty),
    "openQty": ("number", lambda l: l.open_qty),
    "totalPrice": ("number", lambda l: l.pending_value),
    "deliveryDate": ("date-prefix", lambda l: l.src.customer_delivery_date.isoformat()),
    "plannedWeek": ("week", _week),
    "plannedMonth": ("month", lambda l: "" if l.not_planned else l.planned_month),
    "delayWeek": ("exact", _delay_week),
    "reason": ("exact", lambda l: l.state.delay_reason or "none"),
}


def parse(params: Mapping[str, str]) -> dict[str, str]:
    """`col.<name>` entries of a query string -> {name: value}. Blank values are dropped; bad names or long values are 422."""
    out: dict[str, str] = {}
    for key, value in params.items():
        if not key.startswith("col."):
            continue
        name = key[4:]
        if name not in COLUMNS:
            raise HTTPException(422, f"Cannot filter by '{name}'. Columns: {', '.join(COLUMNS)}.")
        value = (value or "").strip()
        if len(value) > MAX_VALUE:
            raise HTTPException(422, f"The filter for '{name}' is longer than {MAX_VALUE} characters.")
        if value:
            out[name] = value
    return out


def _matches(line: PlanLine, name: str, wanted: str) -> bool:
    kind, get = COLUMNS[name]
    have = get(line)
    if kind == "text":
        return wanted.lower() in str(have).lower()
    if kind == "date-prefix":  # YYYY, YYYY-MM or a full ISO date; any other shape matches nothing
        return bool(_DATE_PREFIX.fullmatch(wanted)) and str(have).startswith(wanted)
    if kind == "week":
        return _planned_week_matches(line, wanted)
    if kind == "month":
        return _planned_month_matches(line, wanted)
    if kind == "number":
        try:
            return abs(float(have) - float(wanted.replace(",", ""))) < 0.005
        except ValueError:
            return False
    return str(have).lower() == wanted.lower()


def apply(lines: list[PlanLine], filters: Mapping[str, str]) -> list[PlanLine]:
    for name, wanted in filters.items():
        lines = [l for l in lines if _matches(l, name, wanted)]
    return lines


def totals(lines: list[PlanLine]) -> dict:
    """Order quantity, open quantity and total price of a set of lines (the tables' totals row)."""
    return {"orderQty": round(sum(l.src.qty for l in lines), 3),
            "openQty": round(sum(l.open_qty for l in lines), 3),
            "totalPrice": round(sum(l.pending_value for l in lines), 2)}
