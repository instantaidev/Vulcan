"""Efficiency by value and quantity (openspec efficiency-by-value-and-qty): the daily snapshot of frozen lines, the
December 2026 fill-in of freeze-day quantities, and the old-versus-new comparison report. The formula itself lives in
metrics.efficiency_value_qty / metrics.line_achievement.
"""

from __future__ import annotations

import json
import logging
import threading
from datetime import date, datetime
from pathlib import Path

from . import calendar as cal
from . import metrics as m
from .repository import DailyLine, ReadyOpenLine

log = logging.getLogger("planning.efficiency")
_lock = threading.Lock()
_saved: dict[tuple[str, str], object] = {}  # (source, day) -> the data build it was taken from


# ------------------------------------------------------------------------------------------------ daily snapshot
def running_months(repo, source: str, as_of: date) -> list[str]:
    """Frozen months not yet over: the current month and any frozen month after it."""
    cur = cal.month_of(as_of)
    return sorted(ym for ym in repo.freezes(source) if ym >= cur)


def snapshot(repo, loaded, force: bool = False) -> int:
    """Record status, open qty and ready qty of every line frozen in a running month, for the day of the data build.
    Runs again (replacing that day) only when a newer build arrives. Returns the number of rows written."""
    if loaded.source == "simulated":
        return 0
    built = loaded.synced_at
    day = (built.astimezone(cal.IST).date() if isinstance(built, datetime) else loaded.as_of).isoformat()
    key = (loaded.source, day)
    with _lock:
        if not force and _saved.get(key) == built:
            return 0
    by_id = loaded.by_id
    n = 0
    for ym in running_months(repo, loaded.source, loaded.as_of):
        rows = []
        for b in repo.baseline(loaded.source, ym):
            l = by_id.get(b.line_id)
            if l is None:
                rows.append(DailyLine(ym, day, b.line_id, None, None, None, False))
            else:
                rows.append(DailyLine(ym, day, b.line_id, l.src.sap_status, 0.0 if l.dispatched else float(l.open_qty),
                                      0.0 if l.dispatched else float(l.src.ready_qty or 0.0), True))
        repo.save_daily(loaded.source, ym, day, rows)
        n += len(rows)
    with _lock:
        _saved[key] = built
    if n:
        log.info("Efficiency snapshot (%s, %s): %s frozen lines recorded.", loaded.source, day, n)
    return n


def free_supply(order_type: str | None) -> bool:
    return (order_type or "").upper().startswith("ZFD")


def ready_lines(lines) -> list[ReadyOpenLine]:
    """Ready stock of every open line: stock booked to the order (EBEW), never more than the open quantity, valued at the
    line's unit price. Free-supply (ZFD) orders are left out, as their invoices are."""
    out = []
    for l in lines:
        if l.dispatched or l.src.ready_qty is None or free_supply(l.src.order_type):
            continue
        qty = max(min(float(l.src.ready_qty), float(l.open_qty)), 0.0)
        if qty > 0:
            out.append(ReadyOpenLine(l.line_id, l.division, l.customer_id, qty, float(l.src.unit_price)))
    return out


def capture_opening(repo, loaded) -> bool:
    """Take the ready stock at the start of the current month, once: the first data build of a month. The opening of a
    month is also the closing of the month before. True when it was taken now."""
    if loaded.source == "simulated" or not any(l.src.ready_qty is not None for l in loaded.lines):
        return False
    month = cal.month_of(loaded.as_of)
    if repo.ready_open(loaded.source, month) is not None:
        return False
    built = loaded.synced_at.isoformat() if isinstance(loaded.synced_at, datetime) else loaded.as_of.isoformat()
    rows = ready_lines(loaded.lines)
    saved = repo.save_ready_open(loaded.source, month, rows, built)
    if saved:
        log.info("Ready stock at the start of %s (%s): %s lines, %.2f.", month, loaded.source, len(rows), sum(r.value for r in rows))
    return saved


def forget_snapshots() -> None:
    with _lock:
        _saved.clear()


# --------------------------------------------------------------------------------------- December 2026 fill-in
def backfill(repo, source: str, month: str, captured: dict, freeze_day: date | None = None) -> int:
    """Fill the freeze-day quantities of a month frozen before they were kept (design D6), from quantities captured on
    the first data load after the freeze (`captured`: the JSON written on 30 Nov 2026). A line completed by the time of
    the capture was open at the cutoff (the client kept it in the plan), so its open qty at freeze is its order qty and
    its ready stock 0. Only empty fields are written."""
    values = {}
    for line_id, c in captured.get("lines", {}).items():
        open_qty = c["order_qty"] if c.get("completed") else c["open_qty"]
        values[line_id] = {"open_qty": float(open_qty), "ready_qty": 0.0 if c.get("completed") else float(c.get("ready_qty") or 0.0),
                           "unit_price": float(c["unit_price"]), "sap_status": "A" if c.get("completed") else c.get("sap_status"),
                           "order_type": c.get("order_type")}
    return repo.fill_baseline_quantities(source, month, values)


def load_capture(path: str | Path) -> dict:
    return json.loads(Path(path).read_text())


# ------------------------------------------------------------------------------------------ comparison report
REASONS = ("ready-not-dispatched", "partial-dispatch", "dispatched-late", "zfd-excluded", "ready-at-freeze", "missing-in-sap")


def _old_done(b, line) -> bool:
    """The rule on the employee screens today (metrics.efficiency): dispatched by the end of the frozen week."""
    return bool(line and line.dispatch_date and line.dispatch_date <= cal.week_end(b.planned_fy, b.planned_week))


def compare(repo, loaded, month: str) -> tuple[list[dict], list[dict]]:
    """(line rows, department totals): the current employee efficiency next to the new one, for every frozen line,
    with a reason wherever the two rules do not agree."""
    by_id = loaded.by_id
    rows = []
    for b in repo.baseline(loaded.source, month):
        line = by_id.get(b.line_id)
        a = m.line_achievement(b, line)
        old = _old_done(b, line)
        new_full = not a.free_supply and a.open_at_freeze > 0 and a.achieved_qty >= a.open_at_freeze
        new_some = not a.free_supply and a.achieved_qty > 0
        reason = ""
        if a.free_supply:
            reason = "zfd-excluded"
        elif not a.present:
            reason = "missing-in-sap"
        elif old != new_full or (not old and new_some):
            if old and not new_full and a.ready_at_freeze > 0:
                reason = "ready-at-freeze"
            elif line.dispatched and not old:
                reason = "dispatched-late"
            elif a.ready_today > a.ready_at_freeze and a.open_today >= a.open_at_freeze:
                reason = "ready-not-dispatched"
            elif 0 < a.achieved_qty < a.open_at_freeze:
                reason = "partial-dispatch"
            elif a.ready_at_freeze > 0:
                reason = "ready-at-freeze"
            else:
                reason = "partial-dispatch" if new_some else "ready-at-freeze"
        so, item, sl = (b.line_id.split("/") + ["", "", ""])[:3]
        rows.append({"division": b.division, "lineId": b.line_id, "salesOrder": so, "item": item, "scheduleLine": sl,
                     "customer": line.customer_name if line else b.customer_id, "orderType": b.order_type or (line.src.order_type if line else None),
                     "frozenWeek": f"{b.planned_fy}-W{b.planned_week:02d}", "frozenValue": round(b.value, 2),
                     "oldDone": old, "openAtFreeze": a.open_at_freeze, "readyAtFreeze": a.ready_at_freeze,
                     "openToday": a.open_today, "readyToday": a.ready_today, "unitPrice": a.unit_price,
                     "achievedQty": round(a.achieved_qty, 3), "achievedValue": round(a.achieved_value, 2),
                     "plannedValue": round(a.planned_value, 2), "approximate": a.approximate, "reason": reason})
    totals = []
    for div in sorted({r["division"] for r in rows}) + [None]:
        rs = [r for r in rows if div is None or r["division"] == div]
        counted = [r for r in rs if r["reason"] != "zfd-excluded"]
        old_pct = round(sum(r["oldDone"] for r in rs) / len(rs) * 100, 1) if rs else None
        pv, av = sum(r["plannedValue"] for r in counted), sum(r["achievedValue"] for r in counted)
        pq, aq = sum(r["openAtFreeze"] for r in counted), sum(r["achievedQty"] for r in counted)
        totals.append({"division": div or "Total", "lines": len(rs), "oldDone": sum(r["oldDone"] for r in rs), "oldPct": old_pct,
                       "plannedValue": round(pv, 2), "achievedValue": round(av, 2), "valuePct": round(av / pv * 100, 1) if pv else None,
                       "plannedQty": round(pq, 3), "achievedQty": round(aq, 3), "qtyPct": round(aq / pq * 100, 1) if pq else None,
                       "differences": sum(1 for r in rs if r["reason"])})
    return rows, totals


LINE_COLUMNS = [("Department", "division"), ("SO", "salesOrder"), ("Item", "item"), ("Schedule line", "scheduleLine"),
                ("Customer", "customer"), ("Order type", "orderType"), ("Frozen week", "frozenWeek"), ("Frozen value (₹)", "frozenValue"),
                ("Old rule: done", "oldDone"), ("Open qty at freeze", "openAtFreeze"), ("Ready qty at freeze", "readyAtFreeze"),
                ("Open qty today", "openToday"), ("Ready qty today", "readyToday"), ("Unit price (₹)", "unitPrice"),
                ("Achieved qty", "achievedQty"), ("Achieved value (₹)", "achievedValue"), ("Efficiency target value (₹)", "plannedValue"),
                ("Approximate", "approximate"), ("Why they differ", "reason")]
TOTAL_COLUMNS = [("Department", "division"), ("Frozen lines", "lines"), ("Old rule: lines done", "oldDone"), ("Old efficiency %", "oldPct"),
                 ("Target value (₹)", "plannedValue"), ("Achieved value (₹)", "achievedValue"), ("By value %", "valuePct"),
                 ("Target qty", "plannedQty"), ("Achieved qty", "achievedQty"), ("By quantity %", "qtyPct"),
                 ("Lines that differ", "differences")]


def compare_workbook(rows: list[dict], totals: list[dict]) -> bytes:
    from .xlsx_export import build_sheets
    cell = lambda v: ("Yes" if v else "No") if isinstance(v, bool) else ("" if v is None else v)
    return build_sheets([
        ("Departments", [c for c, _ in TOTAL_COLUMNS], [[cell(t[k]) for _, k in TOTAL_COLUMNS] for t in totals]),
        ("Lines", [c for c, _ in LINE_COLUMNS], [[cell(r[k]) for _, k in LINE_COLUMNS] for r in rows]),
    ])
