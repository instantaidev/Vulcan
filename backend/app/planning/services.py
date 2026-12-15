"""Planning use-cases: scoped lists, filters, paging, CSV, and editing a line (one function holds the edit rules)."""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Any

from fastapi import HTTPException

from . import calendar as cal
from . import columns as column_filters
from .config import REASON_SEP, reason_ids
from .config import SYSTEM_STATUS, PlanningConfig
from .config import get as planning_config
from .lines import Loaded
from .models import LineState, PlanLine, to_dict
from .repository import PlanningRepository, VersionConflict

PAGE_SIZES = (25, 50, 100)
CSV_LIMIT = 10_000
PLAN_FIELDS = {"plannedWeek", "plannedFy", "status"}
DELAY_FIELDS = {"delayReason", "delayReasons", "delayRemarks", "communicated", "communicatedWeek", "communicatedFy"}
EDITABLE = PLAN_FIELDS | DELAY_FIELDS | {"remarks"}
SORTS = {
    "salesOrder": lambda l: (l.src.sales_order, l.src.item, l.src.schedule_line),
    "customer": lambda l: (l.customer_name.lower(), l.src.sales_order),
    "plannedWeek": lambda l: (l.week_index, l.src.sales_order),
    "status": lambda l: (l.status, l.src.sales_order),
    "value": lambda l: (l.value, l.src.sales_order),
    "qty": lambda l: (l.src.qty, l.src.sales_order),
    "product": lambda l: (l.src.product.lower(), l.src.sales_order),
    "deliveryDate": lambda l: (l.src.customer_delivery_date, l.src.sales_order, l.src.item, l.src.schedule_line),
    "totalPrice": lambda l: (l.pending_value, l.src.sales_order, l.src.item, l.src.schedule_line),  # the figure the column shows
    "delayWeek": lambda l: (l.late_by_weeks, l.src.sales_order, l.src.item, l.src.schedule_line),
}
# Lines for which a sort has no meaning: they come after the others whichever way the sort runs.
SORT_LAST = {"delayWeek": lambda l: not l.is_delayed}


def error(status: int, message: str, **extra) -> HTTPException:
    return HTTPException(status, message if not extra else {"message": message, **extra})


MANAGEMENT_PORTAL_VIEWS = frozenset({"plan-overview", "customer-delays"})  # the management portal's pages


@dataclass(frozen=True)
class Scope:
    """Who is asking: the divisions they may see (None = all), their capabilities and name."""
    divisions: tuple[str, ...] | None
    capabilities: frozenset[str] = frozenset()
    name: str = ""
    exclude_customers: frozenset[str] = frozenset()  # customer ids this caller never sees (management: Vulcan's own stock)

    @classmethod
    def of(cls, persona) -> "Scope":
        divs = persona.scope.get("divisions") if persona.scope else None
        # An empty list is "no department" (fail closed), not "all": only a missing key means everything.
        views = {getattr(v, "id", v) for v in (getattr(persona, "views", ()) or ())}
        # The management portal leaves Vulcan's own stock customer out of every figure and list (client, 26 Nov 2026).
        hidden = frozenset(planning_config().stock_customers) if views & MANAGEMENT_PORTAL_VIEWS else frozenset()
        return cls(tuple(divs) if divs is not None else None, frozenset(getattr(persona, "capabilities", ()) or ()), persona.name,
                   hidden)

    def allows(self, division: str) -> bool:
        return self.divisions is None or division in self.divisions


def multi_arg(values, valid: tuple[str, ...] | list[str] | None = None, name: str = "value") -> tuple[str, ...] | None:
    """A filter that may hold several values: repeated parameters, comma-separated text, or both. Empty or 'all' means no
    filter (None). With `valid`, an unknown value is a 422 that names it. Customer ids never contain a comma."""
    if values is None:
        return None
    parts: list[str] = []
    for raw in ([values] if isinstance(values, str) else values):
        for p in str(raw).split(","):
            p = p.strip()
            if p and p not in parts:
                parts.append(p)
    if not parts or any(p.lower() == "all" for p in parts):
        return None
    if valid is not None:
        bad = [p for p in parts if p not in valid]
        if bad:
            raise error(422, f"Unknown {name}: {', '.join(bad)}. Use one of {', '.join(valid)}.")
    return tuple(parts)


def as_set(value) -> frozenset[str] | None:
    """One value, several values, or none, as a set. A single value behaves as it always has."""
    if not value:
        return None
    return frozenset([value] if isinstance(value, str) else value)


def echo(value) -> str | None:
    """A filter as the pages report it back: one value stays the same text, several are comma-separated."""
    if not value:
        return None
    return value if isinstance(value, str) else ",".join(value)


def scoped(lines: list[PlanLine], scope: Scope) -> list[PlanLine]:
    if scope.exclude_customers:
        lines = [l for l in lines if l.customer_id not in scope.exclude_customers]
    return lines if scope.divisions is None else [l for l in lines if l.division in scope.divisions]


@dataclass
class Filters:
    customer: str | None = None  # customer id
    division: str | None = None
    month: str | None = None  # planned month YYYY-MM; None = every month
    q: str | None = None
    overdue: bool = False
    reason: str | None = None  # delay reason id, or "none" for lines without one
    status: str | None = None  # delays page: "open" | "dispatched"
    fy: int | None = None
    columns: dict = field(default_factory=dict)  # Employee tables: {column name: value}, see columns.py
    needs_reason: bool = False  # the bell: open counted delays without a reason (same rule as notifications)
    exclude_customers: tuple[str, ...] = ()  # customer ids left out (Vulcan's own stock customers, in one list)


def needs_reason(line: PlanLine) -> bool:
    """What the notification bell counts: an open delay that counts and has no reason yet."""
    return line.open_delay and not line.state.delay_reason


def apply(lines: list[PlanLine], f: Filters) -> list[PlanLine]:
    out = lines
    divisions, customers = as_set(f.division), as_set(f.customer)
    if divisions:
        out = [l for l in out if l.division in divisions]
    if customers:
        out = [l for l in out if l.customer_id in customers or l.customer_name in customers]
    if f.exclude_customers:
        out = [l for l in out if l.customer_id not in f.exclude_customers]
    if f.month:
        out = [l for l in out if l.planned_month == f.month]
    if f.fy is not None:
        out = [l for l in out if l.planned_fin_year == f.fy]
    if f.overdue:
        out = [l for l in out if l.overdue]
    if f.q:
        needle = f.q.strip().lower()
        out = [l for l in out if needle in " ".join(
            (l.src.sales_order, l.line_id, l.src.design_no or "", l.src.product, l.customer_name)).lower()]
    if f.reason:
        out = [l for l in out if (not reason_ids(l.state.delay_reason)) == (f.reason == "none")
               and (f.reason == "none" or f.reason in reason_ids(l.state.delay_reason))]
    if f.status == "open":
        out = [l for l in out if not l.dispatched]
    elif f.status == "dispatched":
        out = [l for l in out if l.dispatched]
    if f.needs_reason:
        out = [l for l in out if needs_reason(l)]
    if f.columns:
        out = column_filters.apply(out, f.columns)
    return out


def parse_sort(sort: str | None, default: str = "salesOrder:asc") -> tuple[str, bool]:
    field_name, _, direction = (sort or default).partition(":")
    if field_name not in SORTS:
        raise error(422, f"Cannot sort by '{field_name}'. Sortable: {', '.join(SORTS)}.")
    if direction not in ("", "asc", "desc"):
        raise error(422, "Sort direction must be asc or desc.")
    return field_name, direction == "desc"


def sort_lines(lines: list[PlanLine], sort: str | None) -> list[PlanLine]:
    name, desc = parse_sort(sort)
    last = SORT_LAST.get(name)
    if last is None:
        return sorted(lines, key=SORTS[name], reverse=desc)
    ranked = sorted((l for l in lines if not last(l)), key=SORTS[name], reverse=desc)
    return ranked + sorted((l for l in lines if last(l)), key=SORTS["salesOrder"])


def check_page(page: int, page_size: int) -> None:
    if page_size not in PAGE_SIZES:
        raise error(422, "pageSize must be 25, 50 or 100")
    if page < 1:
        raise error(422, "page must be 1 or more")


def paginate(items: list, page: int, page_size: int) -> list:
    check_page(page, page_size)
    return items[(page - 1) * page_size: page * page_size]


def summary(lines: list[PlanLine]) -> dict:
    return {"lines": len(lines), "value": round(sum(l.value for l in lines), 2),
            "overdue": sum(1 for l in lines if l.overdue), "complete": sum(1 for l in lines if l.dispatched)}


def open_lines(lines: list[PlanLine]) -> list[PlanLine]:
    """R1 (the client): lists show only lines SAP has not completed (VBUP.GBSTA is not C). Figures keep every line."""
    return [l for l in lines if not l.dispatched]


def listed_lines(loaded: Loaded, scope: Scope, f: Filters, sort: str | None) -> list[PlanLine]:
    """The rows of the Planning week update list and its exports: the caller's lines under the filters, open ones only."""
    return sort_lines(open_lines(apply(scoped(loaded.lines, scope), f)), sort)


def list_lines(loaded: Loaded, scope: Scope, f: Filters, sort: str | None, page: int, page_size: int) -> dict:
    check_page(page, page_size)
    rows = listed_lines(loaded, scope, f, sort)
    return {"items": [to_dict(l, loaded.cfg) for l in paginate(rows, page, page_size)], "page": page,
            "pageSize": page_size, "total": len(rows), "summary": summary(rows), "totals": column_filters.totals(rows),
            "unavailableFields": list(loaded.unavailable)}


CSV_COLUMNS = [("Sales order", "salesOrder"), ("Line", "item"), ("Customer", "customerName"), ("Division", "division"),
               ("Design no", "designNo"), ("Product", "product"), ("Qty", "qty"), ("Unit", "unit"),
               ("Planned week", "plannedWeekLabel"), ("Planned week end", "plannedWeekEnd"), ("Status", "statusLabel"),
               ("Value", "value"), ("Currency", "currency"), ("Dispatched", "dispatchDate"), ("Late by (weeks)", "lateByWeeks"),
               ("Delay reason", "delayReasonLabel"), ("Remarks", "remarks")]


def _safe(cell: Any) -> Any:
    """Spreadsheet formula injection: a text cell must not start with = + - @."""
    if isinstance(cell, str) and cell[:1] in ("=", "+", "-", "@"):
        return "'" + cell
    return "" if cell is None else cell


def to_csv(loaded: Loaded, rows: list[PlanLine], columns=CSV_COLUMNS) -> str:
    if len(rows) > CSV_LIMIT:
        rows = rows[:CSV_LIMIT]
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow([c[0] for c in columns])
    for l in rows:
        d = to_dict(l, loaded.cfg)
        w.writerow([_safe(d.get(key)) for _, key in columns])
    return out.getvalue()


# --------------------------------------------------------------------------------------------------- editing
def _week_from(changes: dict, base: PlanLine) -> tuple[int, int] | None:
    if "plannedWeek" not in changes and "plannedFy" not in changes:
        return None
    try:
        fy = int(changes.get("plannedFy", base.planned_fy))
        week = int(changes["plannedWeek"] if "plannedWeek" in changes else base.planned_week)
    except (TypeError, ValueError):
        raise error(422, "Planned week must be a week number") from None
    return fy, week


def check_edit(line: PlanLine, changes: dict, caps: frozenset[str], cfg: PlanningConfig, as_of: date) -> dict:
    """The edit rules (design D7), in one place. Returns the state fields to store (only the ones that change);
    raises HTTPException 403 (capability), 422 (rules) otherwise."""
    unknown = set(changes) - EDITABLE
    if unknown:
        raise error(422, f"Cannot edit: {', '.join(sorted(unknown))}. Editable: {', '.join(sorted(EDITABLE))}.")
    wants_plan = bool(set(changes) & PLAN_FIELDS)
    wants_delay = bool(set(changes) & DELAY_FIELDS)
    if wants_plan and "plan-edit" not in caps:
        raise error(403, "You cannot change the planned week or status (needs the plan-edit capability).")
    if wants_delay and "delay-edit" not in caps:
        raise error(403, "You cannot change delay reasons or communication (needs the delay-edit capability).")
    if "remarks" in changes and not ({"plan-edit", "delay-edit"} & caps):
        raise error(403, "You cannot change remarks.")

    new: dict[str, Any] = {}
    current_week = cal.week_of(as_of)
    if wants_plan and line.locked and (
            "plannedWeek" in changes and _week_from(changes, line) != (line.planned_fy, line.planned_week)
            or "status" in changes and changes["status"] != line.status):
        raise error(422, "This line is locked")

    week = _week_from(changes, line)
    if week is not None and (week != (line.planned_fy, line.planned_week) or line.not_planned):  # picking the default week is a real plan
        fy, wk = week
        if not 1 <= wk <= cal.weeks_in_fy(fy):
            raise error(422, "Planned week must be between W1 and W53")
        if fy not in (current_week[0], current_week[0] + 1):
            raise error(422, "Planned week must be in the current or next financial year")
        if cal.week_index(fy, wk) < cal.week_index(*current_week):
            raise error(422, "Planned week must be this week or later")
        new["planned_fy"], new["planned_week"] = fy, wk

    if "status" in changes and changes["status"] != line.status:
        status = changes["status"]
        if status == SYSTEM_STATUS or not cfg.status(status) or cfg.status(status).hidden:
            raise error(422, f"Unknown status '{status}'. Valid: {', '.join(s.id for s in cfg.statuses if not s.hidden)}.")
        new["status"] = status

    for key, attr in (("remarks", "remarks"), ("delayRemarks", "delay_remarks")):
        if key in changes:
            text = changes[key] if changes[key] is not None else ""
            if not isinstance(text, str):
                raise error(422, f"{key} must be text")
            if len(text) > 200:
                raise error(422, "Remarks must be 200 characters or fewer")
            if key == "remarks" and text and text != line.state.remarks and cfg.remark_options and text not in cfg.remark_options:
                raise error(422, f"Remarks must be one of: {', '.join(cfg.remark_options)}.")
            if text != getattr(line.state, attr):
                new[attr] = text

    if "delayReasons" in changes or "delayReason" in changes:
        # several reasons (client, 3 Dec 2026): delayReasons is a list; delayReason (one id, or none) still works
        raw = changes["delayReasons"] if "delayReasons" in changes else changes["delayReason"]
        picked = raw if isinstance(raw, list) else reason_ids(raw)
        if not all(isinstance(x, str) for x in picked):
            raise error(422, "delayReasons must be a list of reason ids")
        picked = list(dict.fromkeys(x.strip() for x in picked if x and x.strip()))
        for rid in picked:
            if not cfg.reason(rid):
                raise error(422, f"Unknown delay reason '{rid}'.")
        reason = REASON_SEP.join(picked) or None
        if reason != line.state.delay_reason:
            new["delay_reason"] = reason

    if changes.get("communicated") is True:
        new["communicated_fy"], new["communicated_week"] = current_week
    elif "communicatedWeek" in changes:
        wk = changes["communicatedWeek"]
        if wk is None:
            new["communicated_fy"], new["communicated_week"] = None, None
        else:
            try:
                wk = int(wk)
            except (TypeError, ValueError):
                raise error(422, "communicatedWeek must be a week number") from None
            if not 1 <= wk <= 53:
                raise error(422, "communicatedWeek must be between W1 and W53")
            new["communicated_fy"], new["communicated_week"] = int(changes.get("communicatedFy", current_week[0])), wk
    return new


def _audit_value(field_name: str, value: Any) -> Any:
    if field_name in ("planned_week", "communicated_week") and value is not None:
        return f"W{value}"
    return value


def edit_line(repo: PlanningRepository, loaded: Loaded, scope: Scope, line_id: str, changes: dict,
              expected_version: int, user_name: str) -> dict:
    """Apply an edit. Order of errors: 404 (outside scope), 403, 422, then 409 (stale version)."""
    line = loaded.by_id.get(line_id)
    if line is None or not scope.allows(line.division):
        raise error(404, f"Line '{line_id}' not found.")
    new = check_edit(line, changes, scope.capabilities, loaded.cfg, loaded.as_of)
    if not new:
        return to_dict(line, loaded.cfg)  # nothing changes: no new version, no audit entry
    if expected_version != line.state.version:
        raise conflict(line, loaded)
    audit = [(k, _audit_value(k, getattr(line.state, k)), _audit_value(k, v)) for k, v in new.items()]
    if "planned_fy" in new and new["planned_fy"] == line.state.planned_fy:
        audit = [a for a in audit if a[0] != "planned_fy"]  # the year did not change: no noise entry (the freeze
        # rebuilds past plans from these entries, so a real year change must always be recorded)
    base = LineState(**line.state.__dict__)
    # a first re-plan stores the week the line is currently in, so the row is complete
    if "planned_week" in new and base.planned_week is None:
        base.planned_fy, base.planned_week = line.planned_fy, line.planned_week
    now = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    try:
        stored = repo.apply_edit(loaded.source, line_id, base, expected_version, new, audit, user_name, now)
    except VersionConflict as exc:
        current = Loaded(loaded.source, [], loaded.as_of, loaded.synced_at, loaded.unavailable, loaded.cfg)
        from .models import build_line
        fresh = build_line(line.src, exc.current, loaded.as_of, loaded.cfg, line.unavailable)
        raise conflict(fresh, current) from None
    from .models import build_line
    return to_dict(build_line(line.src, stored, loaded.as_of, loaded.cfg, line.unavailable), loaded.cfg)


def conflict(line: PlanLine, loaded: Loaded) -> HTTPException:
    d = to_dict(line, loaded.cfg)
    who, at = d["updatedBy"] or "someone", d["updatedAt"] or ""
    when = at[11:16] if len(at) >= 16 else ""
    message = f"Changed by {who}{' at ' + when if when else ''}. Review and try again."
    return error(409, message, code="version_conflict", current=d)
