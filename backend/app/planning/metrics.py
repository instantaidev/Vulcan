"""Every planning number, defined once (design D9). Pure functions over plan lines, baselines and the as-of date.

Callers filter lines (and baselines) by scope and page filters first; nothing here reads a request or the database.
Values are in the line currency (simulated data is INR).
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import date

from . import calendar as cal
from .config import PlanningConfig
from .models import PlanLine, customer_delay_weeks
from .repository import BaselineLine


def total_value(lines) -> float:
    return round(sum(l.value for l in lines), 2)


# ---------------------------------------------------------------------------------------- plan values
def month_plan_lines(ym: str, lines: list[PlanLine], baseline: list[BaselineLine] | None) -> int:
    """Number of lines in a month's plan: the frozen baseline if the month is frozen, else the current plan."""
    return len(baseline) if baseline is not None else sum(1 for l in lines if l.planned_month == ym)


def month_plan_value(ym: str, lines: list[PlanLine], baseline: list[BaselineLine] | None) -> float:
    """Plan value of a month. `baseline` is None for a month that is not frozen."""
    if baseline is not None:
        return round(sum(b.value for b in baseline), 2)
    return total_value(l for l in lines if l.planned_month == ym)


def quarter_plan(fy: int, quarter: int, lines, baselines: dict[str, list[BaselineLine]]) -> float:
    return round(sum(month_plan_value(ym, lines, baselines.get(ym)) for ym in cal.quarter_months(fy, quarter)), 2)


def fy_plan(fy: int, lines, baselines) -> float:
    return round(sum(quarter_plan(fy, q, lines, baselines) for q in (1, 2, 3, 4)), 2)


# ----------------------------------------------------------------------------------------- dispatched
def dispatched_between(lines, start: date, end: date) -> float:
    """Value of lines dispatched from `start` to `end` inclusive."""
    return total_value(l for l in lines if l.dispatch_date and start <= l.dispatch_date <= end)


def quarter_dates(fy: int, quarter: int) -> tuple[date, date]:
    months = cal.quarter_months(fy, quarter)
    first, last = months[0], months[-1]
    start = date(int(first[:4]), int(first[5:]), 1)
    ly, lm = int(last[:4]), int(last[5:])
    end = date(ly + (lm == 12), lm % 12 + 1, 1)
    return start, date.fromordinal(end.toordinal() - 1)


def quarter_dispatched(fy: int, quarter: int, lines) -> float:
    return dispatched_between(lines, *quarter_dates(fy, quarter))


def dispatched_ytd(lines, fy: int, as_of: date) -> float:
    return dispatched_between(lines, cal.fy_start(fy), as_of)


def dispatched_ytd_previous(lines, fy: int, as_of: date) -> float | None:
    """Same window of the previous fiscal year; None when there is no data for it."""
    try:
        prev_as_of = as_of.replace(year=as_of.year - 1)
    except ValueError:  # 29 Feb
        prev_as_of = as_of.replace(year=as_of.year - 1, day=28)
    value = dispatched_between(lines, cal.fy_start(fy - 1), prev_as_of)
    return value if value > 0 else None


def achievement(dispatched: float, plan: float) -> float:
    return round(dispatched / plan * 100, 1) if plan else 0.0


# -------------------------------------------------------------------------------------------- efficiency
def efficiency(baseline: list[BaselineLine], lines_by_id: dict[str, PlanLine]) -> float | None:
    """Frozen baseline lines dispatched on or before the end of their FROZEN week / baseline lines x 100.
    A baseline line that no longer exists counts as not on time. None when there is no baseline."""
    if not baseline:
        return None
    on_time = 0
    for b in baseline:
        line = lines_by_id.get(b.line_id)
        if line and line.dispatch_date and line.dispatch_date <= cal.week_end(b.planned_fy, b.planned_week):
            on_time += 1
    return round(on_time / len(baseline) * 100, 1)


def efficiency_counts(baseline: list[BaselineLine], lines_by_id: dict[str, PlanLine]) -> tuple[int, int, float, float]:
    """(planned lines, lines done in their frozen week, planned value, value of those done): the same rule as
    `efficiency`, with the counts and rupee values behind the percentage."""
    done = value_done = 0
    for b in baseline:
        line = lines_by_id.get(b.line_id)
        if line and line.dispatch_date and line.dispatch_date <= cal.week_end(b.planned_fy, b.planned_week):
            done += 1
            value_done += b.value
    return len(baseline), done, round(sum(b.value for b in baseline), 2), round(value_done, 2)


READY_STATUSES = frozenset({"ready", "dispatched"})


def efficiency_counts_by_status(baseline: list[BaselineLine], lines_by_id: dict[str, PlanLine]) -> tuple[int, int, float, float]:
    """Management efficiency (client, 27 Nov 2026): a frozen line is actual once its SO Release Status is Ready, or it has
    gone past Ready (dispatched / completed). The current status counts, whenever it changed. Values are the frozen ones.
    A line no longer in the SAP data counts as planned, not actual."""
    done = value_done = 0
    for b in baseline:
        line = lines_by_id.get(b.line_id)
        if line and (line.status in READY_STATUSES or line.dispatch_date or not line.open):
            done += 1
            value_done += b.value
    return len(baseline), done, round(sum(b.value for b in baseline), 2), round(value_done, 2)


# ------------------------------------------------- efficiency by value and quantity (Dharmesh, 30 Nov 2026)
@dataclass(frozen=True)
class LineAchievement:
    line_id: str
    division: str
    customer_id: str
    free_supply: bool  # ZFD*: shown, never counted
    present: bool  # still in today's SAP data
    open_at_freeze: float
    ready_at_freeze: float
    open_today: float
    ready_today: float
    unit_price: float
    achieved_qty: float  # (open at freeze - open today) + (ready today - ready at freeze), within 0 .. open at freeze
    raw_qty: float  # the same before the 0 .. open-at-freeze limit
    approximate: bool  # the freeze did not keep the quantities: open at freeze worked out from the frozen value

    @property
    def planned_value(self) -> float: return self.open_at_freeze * self.unit_price
    @property
    def achieved_value(self) -> float: return self.achieved_qty * self.unit_price


def line_achievement(b: BaselineLine, line: PlanLine | None) -> LineAchievement:
    src = line.src if line else None
    unit = b.unit_price if b.unit_price is not None else (src.unit_price if src else 0.0)
    approximate = b.open_qty is None
    if b.open_qty is not None:
        open_f = b.open_qty
    else:
        open_f = round(b.value / unit, 4) if unit else 0.0
    ready_f = b.ready_qty or 0.0
    order_type = b.order_type if b.order_type is not None else (src.order_type if src else None)
    free = (order_type or "").upper().startswith("ZFD")
    if line is None:
        open_t, ready_t, raw = open_f, ready_f, 0.0  # gone from SAP: nothing achieved, still in the target
    else:
        open_t = 0.0 if line.dispatched else float(line.open_qty)
        ready_t = 0.0 if line.dispatched else float(src.ready_qty or 0.0)
        raw = (open_f - open_t) + (ready_t - ready_f)
    achieved = min(max(raw, 0.0), open_f)
    return LineAchievement(b.line_id, b.division, b.customer_id, free, line is not None, open_f, ready_f, open_t, ready_t,
                           unit, achieved, raw, approximate)


def _pct(a: float, b: float) -> float | None:
    return round(a / b * 100, 1) if b else None


def efficiency_value_qty(baseline: list[BaselineLine] | None, lines_by_id: dict[str, PlanLine]) -> dict | None:
    """Efficiency of a frozen list, ZFD left out:
        by value    = sum(achieved qty x unit price) / sum(open qty at freeze x unit price)
        by quantity = sum(achieved qty) / sum(open qty at freeze)
    None when the month is not frozen."""
    if baseline is None:
        return None
    rows = [line_achievement(b, lines_by_id.get(b.line_id)) for b in baseline]
    counted = [r for r in rows if not r.free_supply]
    pv, av = sum(r.planned_value for r in counted), sum(r.achieved_value for r in counted)
    pq, aq = sum(r.open_at_freeze for r in counted), sum(r.achieved_qty for r in counted)
    return {"plannedValue": round(pv, 2), "achievedValue": round(av, 2), "valuePct": _pct(av, pv),
            "plannedQty": round(pq, 3), "achievedQty": round(aq, 3), "qtyPct": _pct(aq, pq),
            "lines": len(counted), "freeSupplyLines": len(rows) - len(counted),
            "approximate": any(r.approximate for r in counted)}


def efficiency_counts_v2(baseline: list[BaselineLine], lines_by_id: dict[str, PlanLine]) -> tuple:
    """(lines counted, lines fully achieved, target value, achieved value, target qty, achieved qty), ZFD left out: the
    sums behind efficiency_value_qty, in the shape the efficiency report adds up."""
    rows = [line_achievement(b, lines_by_id.get(b.line_id)) for b in baseline]
    rows = [r for r in rows if not r.free_supply]
    return (len(rows), sum(1 for r in rows if r.open_at_freeze and r.achieved_qty >= r.open_at_freeze),
            round(sum(r.planned_value for r in rows), 2), round(sum(r.achieved_value for r in rows), 2),
            round(sum(r.open_at_freeze for r in rows), 3), round(sum(r.achieved_qty for r in rows), 3))


# ------------------------------------------------------------------------------------------- delays etc.
def overdue_lines(lines) -> list[PlanLine]:
    return [l for l in lines if l.overdue]


def deadlines_risk(lines, as_of: date) -> list[PlanLine]:
    """Open lines with planned week <= current week + 1 whose status is not `ready`, most urgent first."""
    limit = cal.week_index(*cal.week_of(as_of)) + 1
    risky = [l for l in lines if l.open and l.week_index <= limit and l.status != "ready"]
    return sorted(risky, key=lambda l: (l.week_index, -l.value, l.line_id))


def counted_delays(lines) -> list[PlanLine]:
    return [l for l in lines if l.counted_delay]


def open_delays(lines) -> list[PlanLine]:
    return [l for l in lines if l.open_delay]


def dispatched_late(lines, start: date, end: date) -> list[PlanLine]:
    return [l for l in lines if l.counted_delay and l.dispatch_date and start <= l.dispatch_date <= end]


def lines_due(lines, as_of: date) -> list[PlanLine]:
    cur = cal.week_index(*cal.week_of(as_of))
    return [l for l in lines if l.week_index <= cur]


def delay_rate(lines, as_of: date) -> float:
    """Counted delays / lines whose planned week is the current week or earlier, in percent."""
    due = lines_due(lines, as_of)
    return round(len(counted_delays(due)) / len(due) * 100, 1) if due else 0.0


def value_at_risk(lines) -> float:
    return total_value(open_delays(lines))


def average_delay(lines) -> float | None:
    o = open_delays(lines)
    return round(sum(l.late_by_weeks for l in o) / len(o), 1) if o else None


def average_delay_as_of(lines, as_of: date, grace_weeks: float) -> float | None:
    """Average weeks late of the counted delays as they stood on `as_of` (a line dispatched later was still open then)."""
    late = []
    for l in lines:
        if l.src.delay_from_customer_week:
            weeks = float(customer_delay_weeks(l.src, l.planned_fy, l.planned_week, as_of))
        else:
            ref = l.dispatch_date if l.dispatch_date and l.dispatch_date <= as_of else as_of
            weeks = round((ref - l.planned_week_end).days / 7, 1)
        if weeks > grace_weeks and l.reason_counts:
            late.append(weeks)
    return round(sum(late) / len(late), 1) if late else None


def reason_counts(lines, cfg: PlanningConfig) -> Counter:
    """Counted delays by reason category id (lines without a reason are under 'none')."""
    c: Counter = Counter()
    for l in counted_delays(lines):  # several reasons: the line is split evenly across them (client, 3 Dec 2026)
        rs = cfg.reasons_of(l.state.delay_reason)
        if not rs:
            c["none"] += 1
        for r in rs:
            c[r.category] += 1 / len(rs)
    return c


def top_reason(lines, as_of: date, cfg: PlanningConfig) -> tuple[str | None, bool]:
    """(category id, rising?) The most frequent category among counted delays that have a reason.
    Rising = its share of the last four weeks' delays is above its share of the four weeks before."""
    delays = [l for l in counted_delays(lines) if cfg.reasons_of(l.state.delay_reason)]
    if not delays:
        return None, False

    def weight(l, cat):  # the line's share in the category: several reasons split it evenly (client, 3 Dec 2026)
        rs = cfg.reasons_of(l.state.delay_reason)
        return sum(1 for r in rs if r.category == cat) / len(rs)

    totals: Counter = Counter()
    for l in delays:
        rs = cfg.reasons_of(l.state.delay_reason)
        for r in rs:
            totals[r.category] += 1 / len(rs)
    top = totals.most_common(1)[0][0]
    cur = cal.week_index(*cal.week_of(as_of))

    def share(lo, hi):
        window = [l for l in delays if lo <= l.week_index <= hi]
        return (sum(weight(l, top) for l in window) / len(window)) if window else 0.0

    return top, share(cur - 3, cur) > share(cur - 7, cur - 4)


def current_deadlines(lines, as_of: date, n: int = 4) -> list[PlanLine]:
    """The Sales Overview card: deadline-risk lines due this week or next first (soonest, then biggest), then the
    older overdue ones. The card shows the first `n`; "View all" opens the Sales Plan filtered to overdue."""
    cur = cal.week_index(*cal.week_of(as_of))
    risky = deadlines_risk(lines, as_of)
    risky.sort(key=lambda l: (l.week_index < cur, l.week_index, l.line_id))
    return risky[:n]


# ---------------------------------------------------------------------------------------- as of a past date
def completed_by(line: PlanLine, d: date) -> bool:
    """Completed on or before `d`. A line completed in SAP without an invoice date counts as completed then too."""
    return line.dispatched and (line.dispatch_date is None or line.dispatch_date <= d)


def open_delay_on(line: PlanLine, d: date, grace_weeks: float) -> bool:
    """Was the line an open counted delay on `d`? Uses today's planned week and reason (past edits are not replayed).
    SAP data: delivery date more than the grace behind `d`; simulated data: planned week end."""
    if completed_by(line, d) or not line.reason_counts:
        return False
    ref = line.src.customer_delivery_date if line.src.delay_from_customer_week else line.planned_week_end
    return (d - ref).days / 7 > grace_weeks


def open_delays_on(lines, d: date, grace_weeks: float) -> list[PlanLine]:
    return [l for l in lines if open_delay_on(l, d, grace_weeks)]
