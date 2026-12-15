"""Plan lines (design D3): one schedule line of a sales order item.

Three groups of fields:
  LineSource  read from the data source (simulated or SAP): never edited here
  LineState   owned by the app and stored (planned week, status, remarks, delay reason ...)
  derived     computed from the calendar, the configuration and the as-of date (see `build_line`)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from . import calendar as cal
from .config import SYSTEM_STATUS, PlanningConfig


def line_id(sales_order: str, item: str, schedule_line: str | int) -> str:
    return f"{sales_order}/{item}/{schedule_line}"


def parse_line_id(value: str) -> tuple[str, str, str]:
    parts = value.split("/")
    if len(parts) != 3 or not all(parts):
        raise ValueError(f"'{value}' is not a line id (expected salesOrder/item/scheduleLine).")
    return parts[0], parts[1], parts[2]


@dataclass
class LineSource:
    sales_order: str
    item: str
    schedule_line: str
    customer_id: str
    customer_name: str
    division: str
    material: str
    product: str
    qty: float
    unit: str
    unit_price: float
    currency: str
    customer_delivery_date: date
    dispatch_date: date | None = None
    sap_status: str | None = None
    design_no: str | None = None  # None where the source cannot supply it (SAP sandbox)
    repeat: str | None = None  # "R" repeat order, "N" new, None unknown
    customer_po: str | None = None  # the customer's purchase order number; None where the source has none
    open_qty: float | None = None  # quantity still to ship; None = the source does not say (all of qty while undispatched)
    delay_from_customer_week: bool = False  # delay = today (or dispatch) - customer delivery date (bigquery source)
    initial_status: str | None = None  # status id the line starts from (from SAP's release status); a stored status wins
    # Completed in SAP (overall status VBUP.GBSTA = 'C'), as the client asked: open/completed comes from the status, not
    # from the open quantity. None = the source has no status (simulated, SAP sandbox): a dispatch date means completed.
    completed: bool | None = None
    ready_qty: float | None = None  # stock booked to the order but not yet invoiced (EBEW); None = the source has none
    mrp_controller: str | None = None  # SAP MRP controller code; None = the source has none
    order_type: str | None = None  # SAP sales document type (ZOR1, ZFD1 ...); None = the source has none

    @property
    def free_supply(self) -> bool:
        """ZFD* orders are free supplies (warranty, replacements): left out of efficiency only (Dharmesh, 30 Nov 2026)."""
        return (self.order_type or "").upper().startswith("ZFD")

    @property
    def is_completed(self) -> bool:
        return self.completed if self.completed is not None else self.dispatch_date is not None

    @property
    def line_id(self) -> str:
        return line_id(self.sales_order, self.item, self.schedule_line)

    @property
    def value(self) -> float:
        return round(self.qty * self.unit_price, 2)

    @property
    def open_value(self) -> float | None:
        """Rupee value of the open quantity, or None where the source does not supply it (design D11)."""
        return None if self.open_qty is None else round(self.open_qty * self.unit_price, 2)


@dataclass
class LineState:
    """What the app stores per line and source. `planned_*` None means 'not changed: use the delivery week'."""
    planned_fy: int | None = None
    planned_week: int | None = None
    status: str | None = None
    remarks: str = ""
    delay_reason: str | None = None
    delay_remarks: str = ""
    communicated_fy: int | None = None
    communicated_week: int | None = None
    version: int = 0
    updated_by: str | None = None
    updated_at: str | None = None


@dataclass
class PlanLine:
    src: LineSource
    state: LineState
    planned_fy: int
    planned_week: int
    status: str
    # derived
    planned_week_start: date = None
    planned_week_end: date = None
    planned_month: str = ""
    dispatched: bool = False
    late_by_weeks: float = 0.0
    is_delayed: bool = False
    within_grace: bool = False
    counted_delay: bool = False
    reason_counts: bool = True
    overdue: bool = False
    locked: bool = False
    customer_slip_weeks: int = 0
    unavailable: tuple[str, ...] = field(default_factory=tuple)

    # convenient pass-throughs
    @property
    def line_id(self) -> str: return self.src.line_id
    @property
    def division(self) -> str: return self.src.division
    @property
    def customer_id(self) -> str: return self.src.customer_id
    @property
    def customer_name(self) -> str: return self.src.customer_name
    @property
    def value(self) -> float: return self.src.value
    @property
    def dispatch_date(self) -> date | None: return self.src.dispatch_date
    @property
    def open_qty(self) -> float:
        """Quantity still to ship: the source's figure when it has one, else all of it until the line is dispatched."""
        if self.src.open_qty is not None:
            return self.src.open_qty
        return 0 if self.dispatched else self.src.qty
    @property
    def pending_value(self) -> float:
        """Rupee value of the open quantity where the source supplies it, else the order value (unchanged behaviour)."""
        ov = self.src.open_value
        return self.value if ov is None else ov
    @property
    def not_planned(self) -> bool:
        """No planner has entered a week. The week used in calculations is then only the customer's week (real data)."""
        return self.src.delay_from_customer_week and self.state.planned_week is None
    @property
    def open(self) -> bool: return not self.dispatched
    @property
    def open_delay(self) -> bool: return self.counted_delay and not self.dispatched

    @property
    def week_index(self) -> int:
        return cal.week_index(self.planned_fy, self.planned_week)

    @property
    def planned_fin_year(self) -> int:
        """The financial year of the planned week (by the month it belongs to). `planned_fy` is the ISO week-year."""
        return cal.fy_of_week(self.planned_fy, self.planned_week)


def customer_delay_weeks(src: LineSource, planned_fy: int, planned_week: int, as_of: date) -> float:
    """Weeks late against the customer's required delivery DATE (the client's rule, meeting of 17 Nov 2026).

    Open: (today - delivery date) / 7, so an order becomes a delay once its delivery date is more than a week (the grace)
    behind today, and grows each day until it is completed. The planned week does not matter. Completed: fixed at
    (dispatch date - delivery date) / 7; completed in SAP without an invoice date: 0 (cannot be judged). Zero or
    negative means not delayed. `planned_fy` and `planned_week` are kept for the callers' signature."""
    if src.dispatch_date and src.dispatch_date <= as_of:
        days = (src.dispatch_date - src.customer_delivery_date).days
    elif src.is_completed:
        days = 0
    else:
        days = (as_of - src.customer_delivery_date).days
    return round(days / 7, 1)


def build_line(src: LineSource, state: LineState | None, as_of: date, cfg: PlanningConfig,
               unavailable: tuple[str, ...] = ()) -> PlanLine:
    """Combine source, stored state and the as-of date into a line with all derived fields."""
    state = state or LineState()
    dispatched = src.is_completed
    if state.planned_week is not None and state.planned_fy is not None:
        pfy, pwk = state.planned_fy, state.planned_week
    else:
        pfy, pwk = cal.week_of(src.customer_delivery_date)  # default: the week of the customer delivery date
    status = SYSTEM_STATUS if dispatched else (state.status or src.initial_status or "planned")  # planner > SAP > default

    start, end = cal.week_start(pfy, pwk), cal.week_end(pfy, pwk)
    ref = src.dispatch_date or (end if dispatched else as_of)  # completed without a date: not late by itself
    late = round((ref - end).days / 7, 1)
    if src.delay_from_customer_week:
        late = float(customer_delay_weeks(src, pfy, pwk, as_of))
    grace = cfg.grace_weeks
    delayed = late > 0
    within = delayed and late <= grace
    reasons = cfg.reasons_of(state.delay_reason)
    # a line without a reason counts; with several, it counts unless every reason is outside production's control
    reason_counts = any(r.counts for r in reasons) if reasons else True
    cur = cal.week_of(as_of)
    delivery_week = cal.week_of(src.customer_delivery_date)
    return PlanLine(
        src=src, state=state, planned_fy=pfy, planned_week=pwk, status=status,
        planned_week_start=start, planned_week_end=end, planned_month=cal.planned_month(pfy, pwk),
        dispatched=dispatched, late_by_weeks=late, is_delayed=delayed, within_grace=within,
        counted_delay=delayed and not within and reason_counts, reason_counts=reason_counts,
        overdue=not dispatched and end < as_of,
        # Only completed lines are locked (client, 1 Dec 2026): an open line whose planned week has passed (planned in
        # November, not invoiced) must be movable to this week or later. A past week can still not be chosen.
        locked=dispatched,
        customer_slip_weeks=cal.week_distance(delivery_week, (pfy, pwk)),
        unavailable=unavailable,
    )


def _iso(d: date | None) -> str | None:
    return d.isoformat() if d else None


def to_dict(line: PlanLine, cfg: PlanningConfig) -> dict:
    """The API shape of a line (camelCase). Fields the source lacks are null and listed in unavailableFields."""
    s, st = line.src, line.state
    reasons = cfg.reasons_of(st.delay_reason)
    reason = reasons[0] if reasons else None
    category = cfg.category(reason.category) if reason else None
    status = cfg.status(line.status)
    not_counted = None
    if line.is_delayed and not line.counted_delay:
        not_counted = (f"Not counted (within {cfg.grace_weeks:g} week{'s' if cfg.grace_weeks != 1 else ''})"
                       if line.within_grace else "Not counted (customer)")
    return {
        "lineId": line.line_id, "salesOrder": s.sales_order, "item": s.item, "scheduleLine": s.schedule_line,
        "customerId": s.customer_id, "customerName": s.customer_name, "division": s.division,
        "designNo": s.design_no, "repeat": s.repeat, "customerPo": s.customer_po, "material": s.material, "product": s.product,
        "qty": s.qty, "openQty": line.open_qty, "unit": s.unit, "unitPrice": s.unit_price, "value": s.value, "totalPrice": line.pending_value, "currency": s.currency,
        "customerDeliveryDate": _iso(s.customer_delivery_date), "dispatchDate": _iso(s.dispatch_date),
        "sapStatus": s.sap_status,
        "plannedFy": line.planned_fy, "plannedWeek": line.planned_week,
        "plannedWeekLabel": cal.week_label(line.planned_week),
        "notPlanned": line.not_planned,
        "plannedWeekDisplay": "Not planned" if line.not_planned else cal.week_year_label(line.planned_fy, line.planned_week),
        "customerDeliveryWeekDisplay": cal.week_year_label(*cal.week_of(s.customer_delivery_date)),
        "plannedWeekStart": _iso(line.planned_week_start), "plannedWeekEnd": _iso(line.planned_week_end),
        "plannedMonth": line.planned_month,
        "status": line.status, "statusLabel": status.label if status else "DISPATCHED",
        "sapStatusLabel": cfg.sap_status_label(line.status),
        # several reasons (client, 3 Dec 2026): delayReasons lists them; delayReason is the first (older screens)
        "remarks": st.remarks, "delayReason": reason.id if reason else None, "delayReasons": [r.id for r in reasons],
        "delayReasonLabel": ", ".join(r.label for r in reasons) or None, "delayReasonLabels": [r.label for r in reasons],
        "delayCategory": reason.category if reason else None, "delayCategoryLabel": category.label if category else None,
        "delayRemarks": st.delay_remarks,
        "communicatedWeek": (cal.week_label(st.communicated_week) if st.communicated_week else None),
        "communicatedFy": st.communicated_fy,
        "version": st.version, "updatedBy": st.updated_by, "updatedAt": st.updated_at,
        "dispatched": line.dispatched, "lateByWeeks": line.late_by_weeks, "isDelayed": line.is_delayed,
        "withinGrace": line.within_grace, "countedDelay": line.counted_delay, "notCounted": not_counted,
        "overdue": line.overdue, "locked": line.locked, "customerSlipWeeks": line.customer_slip_weeks,
        "unavailableFields": list(line.unavailable) + (["customerPo"] if s.customer_po is None else []),
    }
