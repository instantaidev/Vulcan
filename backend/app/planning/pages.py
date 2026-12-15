"""What each planning page shows: pure assembly of numbers from `metrics`, so every page agrees with every other.

All monetary values are in the line currency (rupees for simulated data); the frontend formats them (Cr, L).
"""

from __future__ import annotations

from collections import Counter
from datetime import date, datetime, timezone

from .. import data_source
from . import calendar as cal
from . import metrics as m
from . import columns as column_filters
from .config import PlanningConfig
from .lines import Loaded
from .models import PlanLine, to_dict
from .repository import BaselineLine, PlanningRepository
from .services import Filters, Scope, apply, as_set, echo, error, needs_reason, paginate, scoped, sort_lines, summary

NONE_CATEGORY = {"id": "none", "label": "No reason"}


# ------------------------------------------------------------------------------------------------- helpers
def base_info(loaded: Loaded) -> dict:
    return {"source": data_source.mode_label(loaded.source), "asOf": loaded.as_of.isoformat(),
            "asOfPinned": loaded.source == "simulated"}


def month_arg(value: str | None, name: str = "month") -> str | None:
    if value in (None, "", "all"):
        return None
    try:
        y, mo = int(value[:4]), int(value[5:])
        if len(value) != 7 or value[4] != "-" or not 1 <= mo <= 12 or not 2000 <= y <= 2100:
            raise ValueError
    except (ValueError, TypeError):
        raise error(422, f"{name} must look like 2026-10") from None
    return value


def filtered_baseline(repo: PlanningRepository, source: str, month: str, scope: Scope, division: str | None,
                      customer: str | None) -> list[BaselineLine] | None:
    """The frozen baseline of a month narrowed to the caller's scope and filters; None if the month is not frozen."""
    if month not in repo.freezes(source):
        return None
    out = repo.baseline(source, month)
    out = [b for b in out if scope.allows(b.division) and b.customer_id not in scope.exclude_customers]
    divisions, customers = as_set(division), as_set(customer)
    if divisions:
        out = [b for b in out if b.division in divisions]
    if customers:
        out = [b for b in out if b.customer_id in customers]
    return out


def baselines_for(repo, loaded: Loaded, months, scope, division=None, customer=None) -> dict[str, list[BaselineLine] | None]:
    return {ym: filtered_baseline(repo, loaded.source, ym, scope, division, customer) for ym in months}


def narrow(loaded: Loaded, scope: Scope, division: str | None = None, customer: str | None = None) -> list[PlanLine]:
    return apply(scoped(loaded.lines, scope), Filters(division=division, customer=customer))


class Sales:
    """Dispatched value for a period (design D10). Where the source supplies billing totals (bigquery) they are used,
    within the user's departments and the configured value basis; otherwise the value of dispatched lines, as before.
    Billing has no customer grain, so a customer filter falls back to the dispatched lines."""

    def __init__(self, loaded: Loaded, lines: list[PlanLine], scope: Scope, division: str | None = None,
                 customer: str | None = None):
        self.lines, self.billing, self.basis = lines, loaded.sales if not customer else None, loaded.cfg.sales_value_basis
        divisions = as_set(division)
        if divisions:
            self.departments: set[str] | None = {d for d in divisions if scope.allows(d)}
        else:
            self.departments = None if scope.divisions is None else set(scope.divisions)

    def between(self, start: date, end: date) -> float:
        if self.billing is None:
            return m.dispatched_between(self.lines, start, end)
        return self.billing.total(start, end, self.departments, self.basis)

    def quarter(self, fy: int, quarter: int) -> float:
        return self.between(*m.quarter_dates(fy, quarter))

    def ytd(self, fy: int, as_of: date) -> float:
        return self.between(cal.fy_start(fy), as_of)

    def ytd_previous(self, fy: int, as_of: date) -> float | None:
        try:
            prev = as_of.replace(year=as_of.year - 1)
        except ValueError:  # 29 Feb
            prev = as_of.replace(year=as_of.year - 1, day=28)
        value = self.between(cal.fy_start(fy - 1), prev)
        return value if value > 0 else None


# ------------------------------------------- efficiency: (invoiced - ready earlier + ready not invoiced) / frozen target (4 Dec 2026)
def invoice_ready_rule() -> bool:
    from .. import config
    return config.EFFICIENCY_RULE == "invoice-ready"


class InvoiceReady:
    """Production efficiency of a month = (I - C + U) / T x 100 (client, 4 Dec 2026).

    - I: every invoice of the department in the month, from any order (Ankit, 1 Dec 2026), on the same basis as Sales
      Till Date (excluded invoice types left out, credit notes subtracted).
    - C: the part of I for stock that was already ready before the month: per order item, this month's invoices up to
      the stock ready on the 1st (oldest stock is invoiced first), at the invoice's own value.
    - U: stock made ready during the month and not invoiced by its end: per order item, ready stock at the end of the
      month (today, for the running month) less what is left of the stock ready on the 1st, at the order's unit price.
      Ready stock that leaves without an invoice is ignored, as the formula says.
    - T: the whole frozen target of the month (open value at the freeze); free supply (ZFD) left out.
    A month whose opening ready stock was never taken counts invoices only (`readyKnown` False). Without invoice lines
    (view v_billing_items not readable) C and U are unknown and the month falls back to I + (ready at end - at start)."""

    def __init__(self, repo, loaded: Loaded, scope: Scope, division=None, customer=None, lines: list[PlanLine] | None = None):
        from . import efficiency as eff
        self.repo, self.loaded, self.scope = repo, loaded, scope
        self.lines = lines if lines is not None else narrow(loaded, scope, division, customer)
        self.sales = Sales(loaded, self.lines, scope, division, customer)
        self.divisions, self.customers = as_set(division), as_set(customer)
        self.cur = cal.month_of(loaded.as_of)
        self._live = eff.ready_lines(self.lines)
        sales = getattr(loaded, "sales", None)
        self._items = getattr(sales, "items", None)
        self._basis = loaded.cfg.sales_value_basis

    def _keep(self, division: str, customer_id: str) -> bool:
        s = self.scope
        return (s.allows(division) and customer_id not in s.exclude_customers
                and (not self.divisions or division in self.divisions) and (not self.customers or customer_id in self.customers))

    def _opening(self, ym: str):
        rows = self.repo.ready_open(self.loaded.source, ym)
        return None if rows is None else [r for r in rows if self._keep(r.division, r.customer_id)]

    def _ready_at_start(self, ym: str) -> float | None:
        rows = self._opening(ym)
        return None if rows is None else sum(r.value for r in rows)

    def _closing(self, ym: str):
        return self._live if ym >= self.cur else self._opening(cal.add_months(ym, 1))

    def _billed(self, start: date, end: date) -> dict:
        """Order item -> [qty, value] invoiced between the two days, within the departments (and customer) of I."""
        out: dict = {}
        deps = self.sales.departments
        for b in self._items:
            if start <= b.day <= end and (deps is None or b.department in deps) and b.customer_id not in self.scope.exclude_customers \
                    and (not self.customers or b.customer_id in self.customers):
                got = out.setdefault(b.order_item, [0.0, 0.0])
                got[0] += b.qty
                got[1] += b.value(self._basis)
        return out

    def _c_and_u(self, opening, closing, billed: dict) -> tuple[float, float]:
        from .bigquery_source import item_key
        from .models import parse_line_id

        def by_item(rows):
            out: dict = {}
            for r in rows:
                so, item, _ = parse_line_id(r.line_id)
                got = out.setdefault(item_key(so, item), [0.0, 0.0])
                got[0] += r.ready_qty
                got[1] += r.value
            return out
        start, end = by_item(opening), by_item(closing)
        c = u = 0.0
        for key in start.keys() | end.keys():
            ready_qty = start.get(key, [0.0, 0.0])[0]
            qty, value = billed.get(key, [0.0, 0.0])
            from_stock = min(ready_qty, qty) if qty > 0 else 0.0
            if from_stock > 0:
                c += value * from_stock / qty  # the invoice's own value for the stock that was ready on the 1st
            left = ready_qty - from_stock  # stock ready on the 1st and not invoiced this month
            end_qty, end_value = end.get(key, [0.0, 0.0])
            new_qty = max(end_qty - left, 0.0)
            if new_qty > 0:
                u += end_value * new_qty / end_qty
        return round(c, 2), round(u, 2)

    def month(self, ym: str, baseline: list[BaselineLine] | None) -> dict | None:
        """None when the month is not frozen."""
        if baseline is None:
            return None
        from .efficiency import free_supply
        by_id = self.loaded.by_id
        def zfd(b):
            line = by_id.get(b.line_id)
            return free_supply(b.order_type if b.order_type is not None else (line.src.order_type if line else None))
        target = round(sum(b.value for b in baseline if not zfd(b)), 2)
        start, end = _month_bounds(ym)
        started = start <= self.loaded.as_of
        until = min(end, self.loaded.as_of)
        invoiced = self.sales.between(start, until) if started else 0.0
        c = u = ready_added = None
        if started:
            opening, closing = self._opening(ym), self._closing(ym)
            if opening is not None and closing is not None:
                ready_added = round(sum(r.value for r in closing) - sum(r.value for r in opening), 2)
                if self._items is not None:
                    c, u = self._c_and_u(opening, closing, self._billed(start, until))
        achieved = invoiced - c + u if c is not None else invoiced + (ready_added or 0.0)
        achieved = round(max(achieved, 0.0), 2)
        return {"month": ym, "target": target, "invoiced": round(invoiced, 2), "readyEarlier": c, "readyNotInvoiced": u,
                "readyAdded": ready_added, "readyKnown": ready_added is not None or not started, "achieved": achieved,
                "pct": round(achieved / target * 100, 1) if target else None, "started": started}

    def months(self, items: list[tuple[str, list[BaselineLine] | None]]) -> dict | None:
        """The months added up (a quarter, the year): sum achieved / sum target over the frozen ones."""
        got = [x for x in (self.month(ym, b) for ym, b in items) if x is not None and x["started"]]  # months to come: no figure yet
        if not got:
            return None
        return sum_ir(got)


def _sum_known(parts: list[dict], key: str) -> float | None:
    known = [x[key] for x in parts if x.get(key) is not None]
    return round(sum(known), 2) if known else None


def sum_ir(parts: list[dict]) -> dict:
    """Months or departments of InvoiceReady added up."""
    target, achieved = sum(x["target"] for x in parts), sum(x["achieved"] for x in parts)
    return {"target": round(target, 2), "invoiced": round(sum(x["invoiced"] for x in parts), 2),
            "readyEarlier": _sum_known(parts, "readyEarlier"), "readyNotInvoiced": _sum_known(parts, "readyNotInvoiced"),
            "readyAdded": _sum_known(parts, "readyAdded"), "readyKnown": all(x["readyKnown"] for x in parts),
            "achieved": round(achieved, 2), "pct": round(achieved / target * 100, 1) if target else None}


def status_pill(cfg: PlanningConfig, status_id: str) -> dict:
    s = cfg.status(status_id)
    return {"id": status_id, "label": s.label if s else "DISPATCHED", "tone": s.tone if s else "green"}


def fy_arg(value: int | None, loaded: Loaded) -> int:
    fy = value if value is not None else cal.fy_of(loaded.as_of)
    if not 2000 <= fy <= 2100:
        raise error(422, "fy must be a start year such as 2026")
    return fy


def category_of(line: PlanLine, cfg: PlanningConfig) -> str:
    """The first reason's category ("none" without a reason)."""
    return categories_of(line, cfg)[0]


def categories_of(line: PlanLine, cfg: PlanningConfig) -> list[str]:
    """Every category of the line's reasons, once each; ["none"] without a reason."""
    return list(dict.fromkeys(r.category for r in cfg.reasons_of(line.state.delay_reason))) or ["none"]


def category_label(cfg: PlanningConfig, cid: str) -> str:
    if cid == "none":
        return NONE_CATEGORY["label"]
    c = cfg.category(cid)
    return c.label if c else cid


def distribution(lines: list[PlanLine], cfg: PlanningConfig) -> list[dict]:
    """Delays by reason category. A line with several reasons is split evenly across them (2 reasons: ½ each; client,
    3 Dec 2026), so the counts add up to the number of lines and the shares to 100%. `lines` is how many lines mention
    the category at all."""
    counts: Counter = Counter()
    mentions: Counter = Counter()
    for l in lines:
        rs = cfg.reasons_of(l.state.delay_reason)
        if not rs:
            counts["none"] += 1
            mentions["none"] += 1
            continue
        for r in rs:
            counts[r.category] += 1 / len(rs)
        for cat in dict.fromkeys(r.category for r in rs):
            mentions[cat] += 1
    total = len(lines)
    order = [c.id for c in cfg.categories] + ["none"]
    return [{"category": cid, "label": category_label(cfg, cid), "count": round(counts[cid], 2), "lines": mentions[cid],
             "share": round(counts[cid] / total * 100, 1) if total else 0.0} for cid in order if counts.get(cid)]


# ------------------------------------------------------------------------------------------------- context
def customer_options(lines, label=None) -> dict[str, dict]:
    """Customer id -> {id, name, division, divisions}. A customer with lines in several departments belongs to each of
    them (`divisions`, most lines first), so the Customer filter lists it under every one; `division` is the first
    (client, 5 Dec 2026: 4M Solutions has lines in UNC, MMP, MPD and FDR and was listed under MMP only)."""
    counts: dict[str, Counter] = {}
    out: dict[str, dict] = {}
    for l in lines:
        out.setdefault(l.customer_id, {"id": l.customer_id, "name": l.customer_name})
        counts.setdefault(l.customer_id, Counter())[l.division] += 1
    for cid, c in out.items():
        order = [d for d, _ in sorted(counts[cid].items(), key=lambda kv: (-kv[1], kv[0]))]
        c["division"], c["divisions"] = order[0], order
        if label is not None:
            c["divisionLabel"], c["divisionLabels"] = label(order[0]), [label(d) for d in order]
    return out


def context(loaded: Loaded, repo: PlanningRepository, scope: Scope, capabilities: list[str]) -> dict:
    cfg = loaded.cfg
    fy, wk = cal.week_of(loaded.as_of)
    visible = scoped(loaded.lines, scope)
    fys = sorted({cal.fy_of_week(l.planned_fy, l.planned_week) for l in visible} | {cal.fy_of(loaded.as_of)}, reverse=True)
    freezes = repo.freezes(loaded.source)
    through = max(freezes) if freezes else None
    customers = customer_options(visible)
    counts: dict[str, int] = {}
    for l in visible:
        counts[l.division] = counts.get(l.division, 0) + 1
    divisions = [{"id": d.id, "label": d.label, "dataNote": d.data_note, "lineCount": counts.get(d.id, 0)}
                 for d in cfg.divisions if scope.allows(d.id)]
    if scope.divisions is None:  # the admin sees the departments that have data; a member sees all of theirs (empty state if none)
        present = {l.division for l in visible}
        divisions = [d for d in divisions if d["id"] in present] or divisions
    return {
        **cfg.public(),  # statuses, reasons, categories, graceWeeks, dispatchTag (and all divisions, replaced below)
        **base_info(loaded),
        "currentFy": cal.fy_of(loaded.as_of), "fyList": [{"fy": f, "label": cal.fy_label(f)} for f in fys],
        # "fy" of a week is its ISO week-year (kept as the key the week pickers send back as plannedFy)
        "currentWeek": {"fy": fy, "year": fy, "week": wk, "label": cal.week_label(wk), "start": cal.week_start(fy, wk).isoformat(),
                        "end": cal.week_end(fy, wk).isoformat(), "range": cal.week_range_label(fy, wk)},
        "months": {f: [{"month": ym, "label": cal.MONTH_NAMES[int(ym[5:]) - 1], "frozen": ym in freezes} for ym in cal.months_of_fy(f)]
                   for f in fys},
        "frozen": {ym: {"frozenAt": i.frozen_at, "frozenBy": i.frozen_by} for ym, i in sorted(freezes.items())},
        "frozenThrough": through, "frozenThroughLabel": f"{cal.month_label(through)} and earlier frozen" if through else None,
        "divisions": divisions, "customers": sorted(customers.values(), key=lambda c: c["name"].lower()),
        "capabilities": capabilities,
        "notifications": {"openDelaysWithoutReason": sum(1 for l in visible if needs_reason(l))},
        "sourceInfo": {"source": loaded.source, "syncedAt": loaded.synced_at.isoformat() if loaded.synced_at else None,
                       "asOfPinned": loaded.source == "simulated"},
        "unavailableFields": list(loaded.unavailable),
    }


# ------------------------------------------------------------------------------------------------ overview
def _rolling(repo, loaded, scope, division, customer, window: list[str], lines: list[PlanLine],
             group: str = "customer", live: bool = False) -> dict:
    """The 3-month plan. `group="customer"` (employee portal) lists customers under each department; `"department"`
    (management) gives one row per department (MRP controller) and no customer rows."""
    cfg = loaded.cfg
    # live (management, client 27 Nov 2026): always the planning table as it is now, never the frozen baseline
    bl = {ym: None for ym in window} if live else baselines_for(repo, loaded, window, scope, division, customer)
    cells: dict[tuple[str, str], list[float]] = {}  # (division, customer) -> value per month

    def add(div, cust, idx, value):
        cells.setdefault((div, cust), [0.0] * len(window))[idx] += value

    for i, ym in enumerate(window):
        if bl[ym] is not None:
            names = {l.customer_id: l.customer_name for l in lines}
            for b in bl[ym]:
                add(b.division, names.get(b.customer_id, b.customer_id), i, b.value)
        else:
            for l in lines:
                # live (management): only lines a planner has put in a week; an unplanned line's fallback week comes from
                # the customer's requested delivery date, which the client does not count as plan
                if l.planned_month == ym and not (live and l.not_planned):
                    if live:  # client, 1 Dec 2026: only the open value counts; invoiced lines and quantities drop out
                        if not l.dispatched:
                            add(l.division, l.customer_name, i, l.pending_value)
                    else:
                        add(l.division, l.customer_name, i, l.value)
    rows, totals = [], [0.0] * len(window)
    chosen = as_set(division)
    present = {l.division for l in loaded.lines}  # as the context: unrestricted scope lists the departments that have data
    listed = lambda d: scope.allows(d) and (not chosen or d in chosen) and (scope.divisions is not None or d in present)
    for d in cfg.divisions:
        mine = {c: v for (div, c), v in cells.items() if div == d.id}
        if not mine and not (live and listed(d.id)):
            continue  # live: every department in view is listed, with 0 where nothing is planned
        sub = [round(sum(v[i] for v in mine.values()), 2) for i in range(len(window))]
        if group == "department":
            rows.append({"kind": "department", "division": d.label, "divisionId": d.id, "label": d.label,
                         "months": sub, "total": round(sum(sub), 2)})
            totals = [totals[i] + sub[i] for i in range(len(window))]
            continue
        rows.append({"kind": "subtotal", "division": d.label, "customer": "Division Subtotal", "months": sub, "total": round(sum(sub), 2)})
        for cust, vals in sorted(mine.items(), key=lambda kv: -sum(kv[1])):
            rows.append({"kind": "customer", "division": d.label, "customer": cust, "months": [round(x, 2) for x in vals],
                         "total": round(sum(vals), 2)})
        totals = [totals[i] + sub[i] for i in range(len(window))]
    return {"months": [{"month": ym, "label": cal.month_label(ym).upper()} for ym in window], "rows": rows,
            "grandTotal": {"months": [round(x, 2) for x in totals], "total": round(sum(totals), 2)}}


def quarter_table(repo, loaded, scope, division, customer, fy: int, lines: list[PlanLine]) -> list[dict]:
    out = []
    by_id = {l.line_id: l for l in lines}
    sales = Sales(loaded, lines, scope, division, customer)
    ir = InvoiceReady(repo, loaded, scope, division, customer, lines) if invoice_ready_rule() else None
    ir_year: list = []
    all_frozen: list[BaselineLine] = []
    year_plan, year_dispatched, year_frozen = 0.0, 0.0, True
    for q in (1, 2, 3, 4):
        months = cal.quarter_months(fy, q)
        bl = baselines_for(repo, loaded, months, scope, division, customer)
        plan = m.quarter_plan(fy, q, lines, bl)
        frozen_lines = [b for ym in months if bl[ym] for b in bl[ym]]
        eff = m.efficiency(frozen_lines, by_id)
        v2 = _efficiency_v2(frozen_lines if any(bl[ym] is not None for ym in months) else None, by_id)
        if ir is not None:
            x = ir.months([(ym, bl[ym]) for ym in months])
            ir_year += [(ym, bl[ym]) for ym in months]
            v2 = {"efficiencyValue": x["pct"] if x else None, "efficiencyQty": None}
        frozen = all(bl[ym] is not None for ym in months)
        dispatched = sales.quarter(fy, q)
        started = m.quarter_dates(fy, q)[0] <= loaded.as_of
        out.append({"quarter": q, "label": f"Q{q}", "plan": plan, "dispatched": dispatched,
                    "efficiency": eff if eff is not None else 0.0, "frozen": frozen, "started": started,
                    "efficiencyValue": v2["efficiencyValue"], "efficiencyQty": v2["efficiencyQty"]})
        all_frozen += frozen_lines
        year_plan, year_dispatched, year_frozen = year_plan + plan, year_dispatched + dispatched, year_frozen and frozen
    eff = m.efficiency(all_frozen, by_id)
    v2 = _efficiency_v2(all_frozen or None, by_id)
    if ir is not None:
        x = ir.months(ir_year)
        v2 = {"efficiencyValue": x["pct"] if x else None, "efficiencyQty": None}
    out.append({"quarter": 0, "label": "Year", "plan": round(year_plan, 2), "dispatched": round(year_dispatched, 2),
                "efficiency": eff if eff is not None else 0.0, "frozen": year_frozen,
                "efficiencyValue": v2["efficiencyValue"], "efficiencyQty": v2["efficiencyQty"],
                "started": cal.fy_start(fy) <= loaded.as_of})
    return out


QUARTER_SPAN = {1: "Apr–Jun", 2: "Jul–Sep", 3: "Oct–Dec", 4: "Jan–Mar"}


def quarter_arg(value: int | None) -> int | None:
    if value is None:
        return None
    if value not in (1, 2, 3, 4):
        raise error(422, "quarter must be 1, 2, 3 or 4")
    return value


def quarter_label(fy: int, q: int) -> str:
    return f"Q{q} {cal.fy_label(fy).replace('FY ', 'FY')} ({QUARTER_SPAN[q]})"


def _month_end(ym: str) -> date:
    return _month_bounds(ym)[1]


def _sparkline_months(fy: int, as_of: date, n: int = 6) -> list[str]:
    last = cal.month_of(as_of) if fy == cal.fy_of(as_of) else cal.months_of_fy(fy)[-1]
    return [cal.add_months(last, -i) for i in range(n - 1, -1, -1)]


def _sparklines(repo, loaded, scope, division, customer, fy: int, lines: list[PlanLine], sales: "Sales") -> dict:
    """Decorative: each card's value at the end of each of the last 6 months (design D5)."""
    months = _sparkline_months(fy, loaded.as_of)
    fy_months = cal.months_of_fy(fy)
    bl = baselines_for(repo, loaded, fy_months, scope, division, customer)
    plan = {ym: m.month_plan_value(ym, lines, bl[ym]) for ym in fy_months}
    in_fy = [l for l in lines if l.planned_fin_year == fy]
    out: dict[str, list[dict]] = {k: [] for k in ("quarterTarget", "totalPlan", "pendingAnnual", "dispatchedYtd", "deadlines",
                                                  "annualPlan", "invoicedYtd", "pendingToDate", "ready", "monthTarget")}
    for ym in months:
        end = min(_month_end(ym), loaded.as_of)
        upto = [x for x in fy_months if x <= ym]
        pending = [l for l in in_fy if not (l.dispatched and (l.dispatch_date is None or l.dispatch_date <= end))]
        invoiced = sales.between(cal.fy_start(fy), end) if end >= cal.fy_start(fy) else 0.0
        to_date = round(sum(plan[x] for x in upto), 2)
        values = {
            "quarterTarget": plan.get(ym, 0.0),
            "totalPlan": to_date,
            "pendingAnnual": m.total_value(pending),
            "dispatchedYtd": invoiced,
            "deadlines": float(sum(1 for l in lines if l.planned_month == ym)),
            "annualPlan": to_date,  # the plan built up month by month
            "invoicedYtd": invoiced,
            "pendingToDate": max(round(to_date - invoiced, 2), 0.0),
            "ready": None,  # Ready Qty has no history
            "monthTarget": plan.get(ym, 0.0),
        }
        for k, v in values.items():
            out[k].append({"month": ym, "value": v})
    return out


def _sales_trend(repo, loaded, scope, division, customer, fy: int, quarter: int, lines, sales: "Sales",
                 frozen_only: bool = False) -> list[dict]:
    """Monthly sales (invoiced) and target. `frozen_only` (management): the target is the frozen target and is None for a
    month that is not frozen, never the live plan."""
    if frozen_only:  # management (client, 1 Dec 2026): the whole financial year, April to March
        months = cal.months_of_fy(fy)
    else:
        last = cal.quarter_months(fy, quarter)[-1]
        months = [x for x in cal.months_of_fy(fy) if x <= last]
    bl = baselines_for(repo, loaded, months, scope, division, customer)
    out = []
    for ym in months:
        start, end = _month_bounds(ym)
        if frozen_only and start > loaded.as_of:  # not reached yet: no sales bar
            target = round(sum(b.value for b in bl[ym]), 2) if bl[ym] is not None else None
            out.append({"month": ym, "label": cal.MONTH_NAMES[int(ym[5:]) - 1], "sales": None, "target": target,
                        "frozen": bl[ym] is not None})
            continue
        if frozen_only:
            target = round(sum(b.value for b in bl[ym]), 2) if bl[ym] is not None else None
        else:
            target = m.month_plan_value(ym, lines, bl[ym])
        out.append({"month": ym, "label": cal.MONTH_NAMES[int(ym[5:]) - 1], "sales": sales.between(start, end) if start <= loaded.as_of else 0.0,
                    "target": target, "frozen": bl[ym] is not None})
    return out


# The first month with a sales plan in the planning table (client, 3 Dec 2026): earlier months show "No plan".
PLAN_FROM_MONTH = "2026-11"


def sales_vs_plan(loaded: Loaded, scope: Scope, division, customer, fy: int | None = None) -> dict:
    """Sales Overview "Sales (Invoiced) vs Sales (Planned)" (client, 3 Dec 2026), April to March. Invoiced: the month's
    invoices (None for a month not reached yet). Planned: the live planning table, i.e. the value of every line whose
    planned week falls in the month (the Sales Planning table's total), None before PLAN_FROM_MONTH."""
    fy = fy_arg(fy, loaded)
    lines = narrow(loaded, scope, division, customer)
    sales = Sales(loaded, lines, scope, division, customer)
    planned: dict[str, float] = {}
    for l in lines:
        if not l.not_planned:
            planned[l.planned_month] = planned.get(l.planned_month, 0.0) + l.value
    out = []
    for ym in cal.months_of_fy(fy):
        start, end = _month_bounds(ym)
        out.append({"month": ym, "label": cal.MONTH_NAMES[int(ym[5:]) - 1],
                    "invoiced": sales.between(start, end) if start <= loaded.as_of else None,
                    "planned": round(planned.get(ym, 0.0), 2) if ym >= PLAN_FROM_MONTH else None})
    return {"fy": fy, "fyLabel": cal.fy_label(fy), "planFrom": PLAN_FROM_MONTH, "months": out}


def frozen_orders(repo, loaded: Loaded, scope: Scope, division, customer, month: str | None) -> dict:
    """Frozen Orders (client feedback, 27 Nov 2026): the order lines of a month's frozen list, with the columns a planner sees
    on Planning Week Update plus Division; all divisions together, narrowed by the Division / Customer filters. Planned Week
    and Planned Month are the frozen ones (what the target counts). `month` defaults to the current month; the options are
    the frozen months of the current and previous financial year, plus the current month."""
    cfg, as_of = loaded.cfg, loaded.as_of
    cur = cal.month_of(as_of)
    first = cal.months_of_fy(cal.fy_of(as_of) - 1)[0]
    frozen_months = sorted({ym for ym in repo.freezes(loaded.source) if first <= ym <= cal.add_months(cur, 1)} | {cur},
                           reverse=True)
    month = month if month in frozen_months else cur
    bl = filtered_baseline(repo, loaded.source, month, scope, division, customer)
    rows, missing = [], 0
    for b in bl or []:
        line = loaded.by_id.get(b.line_id)
        if line is None:  # no longer in the SAP data (deleted or archived)
            missing += 1
            continue
        d = to_dict(line, cfg)
        week_end = cal.week_end(b.planned_fy, b.planned_week)
        d.update({
            "divisionLabel": cfg.division_label(b.division), "frozenValue": b.value,
            "plannedFy": b.planned_fy, "plannedWeek": b.planned_week, "plannedWeekLabel": cal.week_label(b.planned_week),
            "plannedWeekDisplay": cal.week_year_label(b.planned_fy, b.planned_week), "plannedMonth": month, "notPlanned": False,
            "statusPill": status_pill(cfg, line.status),
            "doneInWeek": bool(line.src.dispatch_date and line.src.dispatch_date <= week_end),
        })
        rows.append(d)
    rows.sort(key=lambda r: (r["customerDeliveryDate"] or "", r["salesOrder"], r["item"], r["scheduleLine"]))
    return {"month": month, "label": cal.month_label(month), "frozen": bl is not None,
            "months": [{"month": ym, "label": cal.month_label(ym)} for ym in frozen_months],
            "rows": rows, "count": len(rows), "missing": missing,
            "total": {"value": round(sum(r["frozenValue"] for r in rows), 2),
                      "openQty": round(sum(r["openQty"] or 0 for r in rows), 3),
                      "orderQty": round(sum(r["qty"] or 0 for r in rows), 3),
                      "done": sum(1 for r in rows if r["doneInWeek"])}}


FROZEN_ORDER_COLUMNS = [("salesOrder", "SO Number"), ("item", "Line Item"), ("scheduleLine", "Sch Line"),
                        ("customerName", "Customer"), ("divisionLabel", "Division"), ("material", "Material Code"),
                        ("product", "Description"), ("customerPo", "Customer PO Number"), ("statusLabel", "SO Release Status"),
                        ("qty", "Order Qty"), ("openQty", "Open Qty"), ("frozenValue", "Total Price (₹)"),
                        ("customerDeliveryDate", "Customer Delivery Date"), ("plannedWeekDisplay", "Planned Week"),
                        ("plannedMonth", "Planned Month"), ("remarks", "Remarks")]


SALES_PLANNING_COLUMNS = [("salesOrder", "SO Number"), ("item", "Line Item"), ("scheduleLine", "Sch Line"),
                          ("customerName", "Customer"), ("divisionLabel", "Division"), ("material", "Material Code"),
                          ("product", "Description"), ("customerPo", "Customer PO Number"), ("statusLabel", "SO Release Status"),
                          ("qty", "Order Qty"), ("openQty", "Open Qty"), ("value", "Total Price (₹)"),
                          ("customerDeliveryDate", "Customer Delivery Date"), ("plannedWeekDisplay", "Planned Week"),
                          ("remarks", "Remarks")]


def months_label(months: list[str]) -> str:
    """'December 2026'; 'Dec 2026 – Feb 2027' for consecutive months; else 'Dec 2026, Feb 2027'."""
    if len(months) == 1:
        return cal.month_long(months[0])
    short = lambda ym: cal.month_label(ym, long=True)
    if all(cal.add_months(a, 1) == b for a, b in zip(months, months[1:])):
        return f"{short(months[0])} – {short(months[-1])}"
    return ", ".join(short(ym) for ym in months)


MAX_PLANNING_MONTHS = 24
NOT_PLANNED = "none"  # the Month filter's "Not planned yet" option (client, 5 Dec 2026)
NOT_PLANNED_LABEL = "Not planned yet"


def sales_planning(loaded: Loaded, scope: Scope, division, customer, month) -> dict:
    """Sales Planning (management, client 27 Nov / 1 Dec 2026): the planning table as it is now. Every line whose current
    planned week falls in one of the chosen months (the week's Thursday), with the planner's columns plus Division; the
    SO release status, planned week and remarks are the planners' latest saves. `month`: one month, a comma list or a
    list; default the current month. Dispatched lines stay in (the client removes them with the status filter).
    "none" (Not planned yet, client 5 Dec 2026): the open lines no planner has given a week, e.g. a newly released order;
    it can be chosen alone or with months.
    Options: the months that hold planned lines in the current and next financial year, plus the current month, then
    Not planned yet."""
    cfg, as_of = loaded.cfg, loaded.as_of
    cur = cal.month_of(as_of)
    raw = month if isinstance(month, (list, tuple)) else ([month] if month else [])
    parts = [part.strip() for v in raw for part in str(v).split(",")]
    with_unplanned = NOT_PLANNED in parts
    chosen = sorted({ym for part in parts if part != NOT_PLANNED and (ym := month_arg(part))})
    if len(chosen) > MAX_PLANNING_MONTHS:
        raise error(422, f"choose at most {MAX_PLANNING_MONTHS} months")
    if not chosen and not with_unplanned:
        chosen = [cur]
    scoped = narrow(loaded, scope, division, customer)
    fy = cal.fy_of(as_of)
    span = set(cal.months_of_fy(fy)) | set(cal.months_of_fy(fy + 1))
    options = sorted({l.planned_month for l in narrow(loaded, scope, None, None) if not l.not_planned and l.planned_month in span}
                     | {cur} | set(chosen))
    wanted = set(chosen)
    lines = [l for l in scoped if (l.planned_month in wanted if not l.not_planned else with_unplanned and not l.dispatched)]
    # planned lines in week order, then the lines not planned yet (by customer delivery date)
    lines.sort(key=lambda l: (l.not_planned, l.week_index, l.src.customer_delivery_date or date.max, l.src.sales_order, l.src.item,
                              l.src.schedule_line))
    rows = []
    sold = pending = 0.0
    for l in lines:
        d = to_dict(l, cfg)
        line_sold = l.value if l.dispatched else max(l.value - l.pending_value, 0.0)
        line_pending = 0.0 if l.dispatched else l.pending_value
        sold, pending = sold + line_sold, pending + line_pending
        d.update({"divisionLabel": cfg.division_label(l.division), "statusPill": status_pill(cfg, l.status),
                  "value": l.value, "done": l.status in m.READY_STATUSES or not l.open,
                  "soldValue": round(line_sold, 2), "pendingValue": round(line_pending, 2)})
        rows.append(d)
    picked = chosen + ([NOT_PLANNED] if with_unplanned else [])
    label = ", ".join(([months_label(chosen)] if chosen else []) + ([NOT_PLANNED_LABEL] if with_unplanned else []))
    return {"month": picked[0], "months": picked, "currentMonth": cur, "label": label,
            "monthOptions": [{"month": ym, "label": cal.month_long(ym)} for ym in options]
                            + [{"month": NOT_PLANNED, "label": NOT_PLANNED_LABEL}],
            "rows": rows, "count": len(rows),
            "total": {"value": round(sum(r["value"] for r in rows), 2),
                      "openQty": round(sum(r["openQty"] or 0 for r in rows), 3),
                      "orderQty": round(sum(r["qty"] or 0 for r in rows), 3),
                      "sold": round(sold, 2), "pending": round(pending, 2)}}


def sales_planning_sheet(page: dict) -> tuple[str, list[str], list[list]]:
    rows = [[r.get(k) if r.get(k) is not None else "" for k, _ in SALES_PLANNING_COLUMNS] for r in page["rows"]]
    t = page["total"]
    rows.append(["Total", *[""] * 8, t["orderQty"], t["openQty"], t["value"], "", "", ""])
    return (f"Sales Planning {page['label']}"[:31], [h for _, h in SALES_PLANNING_COLUMNS], rows)


def rolling_live(loaded: Loaded, repo, scope: Scope, division, customer, start: str | None = None) -> dict:
    """The management Rolling 3-month sales plan: live planning values per department, the current month and the next two."""
    start = month_arg(start, "from") or cal.month_of(loaded.as_of)
    window = [cal.add_months(start, i) for i in range(3)]
    lines = narrow(loaded, scope, division, customer)
    out = _rolling(repo, loaded, scope, division, customer, window, lines, group="department", live=True)
    out["divisionCount"] = len(out["rows"])
    out["basis"] = "Live plan from the planning table"
    return out


def frozen_plan(loaded: Loaded, repo, scope: Scope, fy: int | None, division, customer, month: str | None) -> dict:
    """Frozen Plan & Efficiency (management, client 27 Nov 2026): the frozen target of the chosen month, pending sales till
    date, the month's frozen orders and the Total Efficiency Report with actual = SO Release Status Ready (or beyond)."""
    # The month picked in the filter bar (client, 3 Dec 2026) drives the whole page: the cards, the trend (its financial
    # year), the frozen orders and the efficiency.
    orders = frozen_orders(repo, loaded, scope, division, customer, month)
    chosen = orders["month"]
    fy = fy_arg(fy, loaded) if fy else cal.fy_of(date(int(chosen[:4]), int(chosen[5:]), 1))
    lines = narrow(loaded, scope, division, customer)
    sales = Sales(loaded, lines, scope, division, customer)
    fy_bl = baselines_for(repo, loaded, cal.months_of_fy(fy), scope, division, customer)
    pending, frozen_to_date = _pending_till_date(loaded, fy, fy_bl, sales, upto=chosen)
    from .. import config
    if invoice_ready_rule():
        efficiency = efficiency_report_ir(repo, loaded, scope, division, customer, orders["month"])
    elif config.EFFICIENCY_V2_MANAGEMENT:
        efficiency = efficiency_report(repo, loaded, scope, division, customer, fy, rule="v2")
        show = config.EFFICIENCY_MANAGEMENT_SHOW if config.EFFICIENCY_MANAGEMENT_SHOW in ("both", "qty", "value") else "both"
        efficiency["show"] = show
        efficiency["basis"] = ("Achieved = quantity dispatched since the freeze + quantity newly made ready"
                               + ("" if show == "qty" else ", x unit price") + ". Free-supply (ZFD) orders are left out.")
    else:
        efficiency = efficiency_report(repo, loaded, scope, division, customer, fy, rule="status")
        efficiency["basis"] = "Actual = frozen lines whose SO Release Status is Ready, or already dispatched"
    return {
        **base_info(loaded), "fy": fy, "fyLabel": cal.fy_label(fy),
        "filters": {"division": echo(division), "customer": echo(customer)},
        "cards": {
            "frozenTarget": {"month": orders["month"], "label": cal.month_label(orders["month"]), "frozen": orders["frozen"],
                             "value": orders["total"]["value"] if orders["frozen"] else 0.0, "lines": orders["count"]},
            "pendingToDate": {"value": pending, "target": frozen_to_date, "upto": chosen, "uptoLabel": cal.month_label(min(chosen, cal.month_of(loaded.as_of))),
                              "basis": "Frozen target minus invoiced, per frozen month of the year up to the chosen month"},
        },
        "frozenOrders": orders,
        "efficiency": efficiency,
        # Target vs achieved, moved here from Sales Overview (client, 3 Dec 2026): invoiced vs frozen target, April to March
        "salesTrend": _sales_trend(repo, loaded, scope, division, customer, fy, 4, lines, sales, frozen_only=True),
        "salesBasis": _sales_basis(customer),
    }


def frozen_plan_sheets(page: dict) -> list[tuple[str, list[str], list[list]]]:
    c = page["cards"]
    cards = [[f"Frozen Target ({c['frozenTarget']['label']})", c["frozenTarget"]["value"], "" if c["frozenTarget"]["frozen"] else "Not frozen yet"],
             ["Pending Sales Till Date", c["pendingToDate"]["value"], c["pendingToDate"]["basis"]]]
    return [("Cards", ["Card", "Value (₹)", "Note"], cards), _efficiency_sheet(page["efficiency"]), _frozen_sheet(page["frozenOrders"])]


def _efficiency_sheet(e: dict) -> tuple[str, list[str], list[list]]:
    if e.get("rule") == "invoice-ready":
        first = "Month" if e["mode"] == "month" else "Division"
        v = lambda x, k: "" if x.get(k) is None else x[k]
        # the same four figures as the screen: achieved = I - C + U (client, 4 Dec 2026)
        rows = [[x.get("label", ""), v(x, "plannedValue") if x.get("state", "frozen") == "frozen" else x["state"],
                 v(x, "actualValue"), v(x, "efficiencyValue")] for x in [*e["rows"], e["total"]]]
        return ("Efficiency", [first, "Frozen target (₹)", "Achieved (₹)", "Efficiency (%)"], rows)
    if e.get("rule") == "v2":
        first = "Month" if e["mode"] == "month" else "Division"
        v = lambda x, k: "" if x.get(k) is None else x[k]
        rows = [[x.get("label", ""), v(x, "plannedValue") if x.get("state", "frozen") == "frozen" else x["state"], v(x, "actualValue"),
                 v(x, "efficiencyValue"), v(x, "plannedQty"), v(x, "actualQty"), v(x, "efficiencyQty")] for x in [*e["rows"], e["total"]]]
        return ("Efficiency", [first, "Target value (₹)", "Achieved value (₹)", "Efficiency by value (%)", "Target qty",
                               "Achieved qty", "Efficiency by quantity (%)"], rows)
    first = "Month" if e["mode"] == "month" else "Division"
    rows = [[x.get("label", ""), x["planned"] if x["planned"] is not None else x.get("state", ""), x["actual"] if x["actual"] is not None else "",
             "" if x["efficiency"] is None else x["efficiency"], x["plannedValue"] if x["plannedValue"] is not None else "",
             x["actualValue"] if x["actualValue"] is not None else "",
             "" if x.get("efficiencyValue") is None else x["efficiencyValue"]] for x in [*e["rows"], e["total"]]]
    return ("Efficiency", [first, "Planned (lines)", "Actual (lines)", "Efficiency by lines (%)", "Planned value (₹)",
                           "Actual value (₹)", "Efficiency by value (%)"], rows)


def _frozen_sheet(fo: dict) -> tuple[str, list[str], list[list]]:
    rows = [[r.get(k) if r.get(k) is not None else "" for k, _ in FROZEN_ORDER_COLUMNS] for r in fo["rows"]]
    rows.append(["Total", *[""] * 8, fo["total"]["orderQty"], fo["total"]["openQty"], fo["total"]["value"], "", "", "", ""])
    return (f"Frozen orders {fo['label']}".strip()[:31], [h for _, h in FROZEN_ORDER_COLUMNS], rows)


def _sales_basis(customer) -> str:
    return "dispatched value (invoices are not split by customer)" if as_set(customer) else "invoiced value"


def _pending_till_date(loaded: Loaded, fy: int, fy_bl: dict, sales: "Sales", upto: str | None = None) -> tuple[float, float]:
    """Client, 26 Nov 2026: pending = frozen target - invoiced, per frozen month up to the current one, never below 0.
    `upto` (the month chosen on Frozen Plan, 3 Dec 2026) stops earlier."""
    cur_month = min(cal.month_of(loaded.as_of), upto) if upto else cal.month_of(loaded.as_of)
    frozen_to_date, pending = 0.0, 0.0
    for ym in cal.months_of_fy(fy):
        if ym > cur_month or fy_bl.get(ym) is None:
            continue
        f_target = round(sum(b.value for b in fy_bl[ym]), 2)
        a, b = _month_bounds(ym)
        sold = sales.between(a, min(b, loaded.as_of)) if a <= loaded.as_of else 0.0
        frozen_to_date += f_target
        pending += max(f_target - sold, 0.0)
    return round(pending, 2), round(frozen_to_date, 2)


def _quarter_options(loaded: Loaded, scope: Scope) -> list[dict]:
    cur_fy, cur_q = cal.fy_of(loaded.as_of), cal.quarter_of_month(loaded.as_of.month)
    fys = sorted({cal.fy_of_week(l.planned_fy, l.planned_week) for l in scoped(loaded.lines, scope)} | {cur_fy}, reverse=True)
    return [{"fy": f, "quarter": q, "label": quarter_label(f, q), "current": (f, q) == (cur_fy, cur_q)}
            for f in fys for q in (4, 3, 2, 1)]


def annual_sales_plan(lines: list[PlanLine], fy: int, invoiced_ytd: float, as_of: date) -> float:
    """Total Annual Sales Plan of the current year on the management screens: invoiced so far plus the open value of
    every open line planned this financial year (client, 1 Dec 2026: Sales Pending + Carry Forward = total open orders).
    Planned this year = a planner's week up to March, overdue ones included. A line with no planned week goes to the
    Carry Forward Plan (client, 1 Dec 2026). `as_of` is kept for the callers' signature."""
    rest = sum(l.pending_value for l in lines if not l.dispatched and not l.not_planned and l.planned_fin_year <= fy)
    return round(invoiced_ytd + rest, 2)


def _management_cards(loaded: Loaded, lines: list[PlanLine], fy: int, fy_total: float, prev_fy_plan: float,
                      target_to_date: float, invoiced: float, invoiced_before: float | None, fy_bl: dict,
                      sales: "Sales") -> dict:
    """The five cards of the management Sales Overview (design D3). All follow the Division and Customer filters."""
    as_of = loaded.as_of
    start, end = cal.fy_start(fy), cal.fy_end(fy)
    # Client, 26 Nov 2026: pending = frozen target - sales, per month, never below 0. A month that is not frozen has a
    # frozen target of 0, so it adds nothing. Pending till date sums that over the FY months up to the current one.
    cur_month = cal.month_of(as_of)
    frozen_to_date, pending = 0.0, 0.0
    for ym in cal.months_of_fy(fy):
        if ym > cur_month or fy_bl.get(ym) is None:
            continue
        f_target = round(sum(b.value for b in fy_bl[ym]), 2)
        a, b = _month_bounds(ym)
        sold = sales.between(a, min(b, as_of)) if a <= as_of else 0.0
        frozen_to_date += f_target
        pending += max(f_target - sold, 0.0)
    frozen_to_date, pending = round(frozen_to_date, 2), round(pending, 2)
    invoice_pending = round(max(fy_total - invoiced, 0.0), 2)
    # Ready: stock booked to an open order but not yet invoiced, never more than the open quantity (EBEW can hold more).
    has_ready = any(l.src.ready_qty is not None for l in lines)
    ready_value = None
    if has_ready:
        ready_value = 0.0
        for l in lines:
            if l.open and l.src.ready_qty is not None:
                open_qty = l.src.open_qty if l.src.open_qty is not None else l.src.qty
                ready_value += max(min(l.src.ready_qty, open_qty), 0.0) * l.src.unit_price
        ready_value = round(ready_value, 2)
    months = cal.months_of_fy(fy)
    cur = cal.month_of(as_of)
    month = cur if cur in months else (months[-1] if fy < cal.fy_of(as_of) else months[0])
    m_start, m_end = _month_bounds(month)
    m_target = round(sum(b.value for b in fy_bl[month]), 2) if fy_bl.get(month) is not None else 0.0  # frozen, else 0
    m_invoiced = sales.between(m_start, m_end) if m_start <= as_of else 0.0
    return {
        "annualPlan": {"value": fy_total, "label": f"1st April {fy} to 31st March {fy + 1}", "start": start.isoformat(),
                       "end": end.isoformat(), "previousFyPlan": prev_fy_plan,
                       "changePercent": round((fy_total / prev_fy_plan - 1) * 100, 1) if prev_fy_plan else None},
        "invoicedYtd": {"value": invoiced, "previous": invoiced_before,
                        "changePercent": round((invoiced / invoiced_before - 1) * 100, 1) if invoiced_before else None,
                        "against": "same period last year"},
        "pendingToDate": {"value": pending, "target": frozen_to_date, "invoiced": invoiced,
                          "basis": "Frozen target minus invoiced, per frozen month to date"},
        # Client, 26 Nov 2026: the Ready card's pending invoices = Total Annual Sales Plan - Invoiced Till Date.
        "ready": {"value": ready_value, "pending": invoice_pending, "basis": "Total sales plan minus invoiced till date",
                  "ratio": None if ready_value is None else (round(min(ready_value / invoice_pending, 1) * 100, 1) if invoice_pending else 0.0)},
        "monthTarget": {"month": month, "label": cal.month_label(month), "value": m_target, "invoiced": m_invoiced,
                        "stillOpen": max(round(m_target - m_invoiced, 2), 0.0), "frozen": fy_bl.get(month) is not None},
    }


def _efficiency_row(planned: int, actual: int, planned_value: float, actual_value: float,
                    planned_qty: float | None = None, actual_qty: float | None = None) -> dict:
    out = {"planned": planned, "actual": actual, "efficiency": round(actual / planned * 100, 1) if planned else None,
           "plannedValue": planned_value, "actualValue": actual_value,
           "efficiencyValue": round(actual_value / planned_value * 100, 1) if planned_value else None}
    if planned_qty is not None:
        out.update({"plannedQty": planned_qty, "actualQty": actual_qty,
                    "efficiencyQty": round(actual_qty / planned_qty * 100, 1) if planned_qty else None})
    return out


def _sum_rows(rows: list[dict]) -> dict:
    qty = bool(rows) and "plannedQty" in rows[0]
    return _efficiency_row(sum(r["planned"] for r in rows), sum(r["actual"] for r in rows),
                           round(sum(r["plannedValue"] for r in rows), 2), round(sum(r["actualValue"] for r in rows), 2),
                           round(sum(r["plannedQty"] for r in rows), 3) if qty else None,
                           round(sum(r["actualQty"] for r in rows), 3) if qty else None)


def efficiency_report(repo, loaded: Loaded, scope: Scope, division, customer, fy: int, rule: str = "dispatch") -> dict:
    """Total Efficiency Report (design D5): per department, over the FY's frozen months up to now. With exactly one
    department chosen it turns month-wise. Efficiency = lines done in their frozen week / lines planned; `efficiencyValue` is the same by value (actual ₹ / planned ₹)."""
    cfg, as_of = loaded.cfg, loaded.as_of
    counts = {"status": m.efficiency_counts_by_status, "v2": m.efficiency_counts_v2}.get(rule, m.efficiency_counts)
    cur = cal.month_of(as_of)
    months = [ym for ym in cal.months_of_fy(fy) if ym <= cur] if fy == cal.fy_of(as_of) else cal.months_of_fy(fy)
    by_id = loaded.by_id
    bl = baselines_for(repo, loaded, cal.months_of_fy(fy), scope, division, customer)
    chosen = as_set(division)
    if chosen and len(chosen) == 1:
        dept = next(iter(chosen))
        rows = []
        for ym in cal.months_of_fy(fy):
            b = bl[ym]
            head = {"month": ym, "label": cal.month_label(ym)}
            if b is None:
                rows.append({**head, "state": "future" if ym > cur and fy >= cal.fy_of(as_of) else "not-frozen",
                             "planned": None, "actual": None, "efficiency": None, "plannedValue": None, "actualValue": None,
                             "efficiencyValue": None, **({"plannedQty": None, "actualQty": None, "efficiencyQty": None} if rule == "v2" else {})})
            else:
                rows.append({**head, "state": "frozen", **_efficiency_row(*counts(b, by_id))})
        total = _sum_rows([r for r in rows if r["state"] == "frozen"])
        return {"mode": "month", "division": dept, "heading": f"Monthly efficiency — {cfg.division_label(dept)}",
                "rows": rows, "total": {"label": "Total", **total}, "rule": rule}
    rows = []
    for d in cfg.divisions:
        if not scope.allows(d.id) or (chosen and d.id not in chosen):
            continue
        sums = None
        for ym in months:
            if bl[ym] is None:
                continue
            got = counts([b for b in bl[ym] if b.division == d.id], by_id)
            sums = got if sums is None else tuple(x + y for x, y in zip(sums, got))
        if sums and sums[0]:
            rows.append({"divisionId": d.id, "label": d.label,
                         **_efficiency_row(*[round(x, 3) if isinstance(x, float) else x for x in sums])})
    total = _sum_rows(rows) if rows else _efficiency_row(0, 0, 0.0, 0.0, *((0.0, 0.0) if rule == "v2" else ()))
    return {"mode": "department", "division": None, "heading": "Total Efficiency Report", "rows": rows,
            "total": {"label": "Total", **total}, "rule": rule}


def _ir_row(x: dict | None) -> dict:
    if x is None:
        return {"plannedValue": None, "invoiced": None, "readyEarlier": None, "readyNotInvoiced": None, "readyAdded": None,
                "actualValue": None, "efficiencyValue": None, "readyKnown": True}
    return {"plannedValue": x["target"], "invoiced": x["invoiced"], "readyEarlier": x.get("readyEarlier"),
            "readyNotInvoiced": x.get("readyNotInvoiced"), "readyAdded": x["readyAdded"], "actualValue": x["achieved"],
            "efficiencyValue": x["pct"], "readyKnown": x["readyKnown"]}


def efficiency_report_ir(repo, loaded: Loaded, scope: Scope, division, customer, month: str) -> dict:
    """Efficiency of one frozen month, (I - C + U) / T (InvoiceReady), one row per department. It follows the
    month chosen on the page (client, 2 Dec 2026); a month that is not frozen has no rows and `frozen` False."""
    cfg = loaded.cfg
    chosen = as_set(division)
    head = {"rule": "invoice-ready", "mode": "department", "division": None, "month": month,
            "heading": f"Efficiency – {cal.month_label(month)}"}
    if filtered_baseline(repo, loaded.source, month, scope, division, customer) is None:
        return {**head, "frozen": False, "rows": [], "total": {"label": "Total", **_ir_row(None)}}
    rows, parts, frozen_total = [], [], 0.0
    for d in cfg.divisions:
        if not scope.allows(d.id) or (chosen and d.id not in chosen):
            continue
        bl = filtered_baseline(repo, loaded.source, month, scope, d.id, customer)
        if not bl:
            continue
        x = InvoiceReady(repo, loaded, scope, d.id, customer).month(month, bl)
        if x is None or not x["target"]:
            continue
        parts.append(x)
        # the whole frozen target, as the Frozen Target card shows it (T is the same without free supply)
        fv = round(sum(b.value for b in bl), 2)
        frozen_total += fv
        rows.append({"divisionId": d.id, "label": d.label, **_ir_row(x), "frozenValue": fv})
    total = sum_ir(parts) if parts else None
    return {**head, "frozen": True, "rows": rows, "total": {"label": "Total", **_ir_row(total), "frozenValue": round(frozen_total, 2) if parts else None}}


def carry_forward(lines, fy: int) -> dict:
    """Carry Forward Plan (client, 1 Dec 2026): open value of every open line planned after this financial year, and of
    every open line with no planned week. With Sales Pending it adds up to the total open orders."""
    nxt = [l for l in lines if not l.dispatched and (l.not_planned or l.planned_fin_year > fy)]
    return {"value": round(sum(l.pending_value for l in nxt), 2), "count": len(nxt), "fy": fy + 1,
            "label": f"FY {fy + 1}-{(fy + 2) % 100:02d} onwards"}


def overview(loaded: Loaded, repo: PlanningRepository, scope: Scope, fy: int | None, division: str | None,
             customer: str | None, start: str | None, quarter_in: int | None = None, management: bool = False,
             frozen_month: str | None = None) -> dict:
    """The Sales Overview. `management=True` is the management page (department-wise rolling plan, no quarter card); the
    monthly PDF calls it without and keeps the customer-wise plan and the quarter card."""
    cfg = loaded.cfg
    fy = fy_arg(fy, loaded)
    lines = narrow(loaded, scope, division, customer)
    as_of = loaded.as_of
    cur_fy, cur_q = cal.fy_of(as_of), cal.quarter_of_month(as_of.month)
    quarter = quarter_arg(quarter_in) or (cur_q if fy == cur_fy else 4)
    q_months = cal.quarter_months(fy, quarter)
    q_bl = baselines_for(repo, loaded, q_months, scope, division, customer)
    q_plan = m.quarter_plan(fy, quarter, lines, q_bl)
    sales = Sales(loaded, lines, scope, division, customer)
    q_disp = sales.quarter(fy, quarter)
    fy_bl = baselines_for(repo, loaded, cal.months_of_fy(fy), scope, division, customer)
    fy_total = m.fy_plan(fy, lines, fy_bl)
    ytd_end = as_of if fy == cur_fy else cal.fy_end(fy)
    ytd = sales.ytd(fy, ytd_end)
    prev = sales.ytd_previous(fy, ytd_end)
    if management and fy == cur_fy:
        fy_total = annual_sales_plan(lines, fy, ytd, as_of)
    risk = m.deadlines_risk(lines, as_of)
    start = month_arg(start, "from") or cal.month_of(as_of)  # the rolling window starts with the current month
    window = [cal.add_months(start, i) for i in range(3)]
    deadlines = m.current_deadlines(lines, as_of, 4)

    # ---- additive fields for the management Sales Overview (design D5)
    prev_fy_q, prev_q = (fy, quarter - 1) if quarter > 1 else (fy - 1, 4)
    prev_bl = baselines_for(repo, loaded, cal.quarter_months(prev_fy_q, prev_q), scope, division, customer)
    prev_q_plan = m.quarter_plan(prev_fy_q, prev_q, lines, prev_bl)
    prev_fy_bl = baselines_for(repo, loaded, cal.months_of_fy(fy - 1), scope, division, customer)
    prev_fy_plan = m.fy_plan(fy - 1, lines, prev_fy_bl)
    fy_months = cal.months_of_fy(fy)
    to_date = [ym for ym in fy_months if fy != cur_fy or ym <= cal.month_of(as_of)]
    target = round(sum(m.month_plan_value(ym, lines, fy_bl[ym]) for ym in to_date), 2)
    pending = [l for l in lines if l.open and l.planned_fin_year == fy]
    sales_now = Sales(loaded, lines, scope, division, customer)
    cards_v2 = _management_cards(loaded, lines, fy, fy_total, prev_fy_plan, target, ytd, prev, fy_bl, sales_now)
    rolling = _rolling(repo, loaded, scope, division, customer, window, lines, group="department" if management else "customer",
                       live=management)
    rolling["divisionCount"] = len(rolling["rows"]) if management else sum(1 for r in rolling["rows"] if r["kind"] == "subtotal")
    if not management:
        rolling["customerCount"] = sum(1 for r in rolling["rows"] if r["kind"] == "customer")
    q_label = quarter_label(fy, quarter)
    out = {
        **base_info(loaded), "fy": fy, "fyLabel": cal.fy_label(fy), "quarter": quarter, "quarterLabel": q_label,
        "filters": {"division": echo(division), "customer": echo(customer), "from": start},
        "cards": {
            "quarterTarget": {"quarter": quarter, "label": f"Q{quarter}", "plan": q_plan, "dispatched": q_disp,
                              "progress": round(min(q_disp / q_plan, 1) * 100, 1) if q_plan else 0.0,
                              "previousPlan": prev_q_plan, "changeValue": round(q_plan - prev_q_plan, 2)},
            "totalPlan": {"value": fy_total, "label": f"Fiscal Year {fy}-{fy + 1}", "previousFyPlan": prev_fy_plan,
                          "changePercent": round((fy_total / prev_fy_plan - 1) * 100, 1) if prev_fy_plan else None},
            "pendingAnnual": {"value": m.total_value(pending), "count": len(pending)},
            "dispatchedYtd": {"value": ytd, "yoyPercent": round((ytd / prev - 1) * 100, 1) if prev else None,
                              "target": target, "progress": round(min(ytd / target, 1) * 100, 1) if target else 0.0},
            "deadlinesRisk": {"count": len(risk), "value": m.total_value(risk)},
            **cards_v2,
        },
        "sparklines": _sparklines(repo, loaded, scope, division, customer, fy, lines, sales_now),
        "salesTrend": _sales_trend(repo, loaded, scope, division, customer, fy, quarter, lines, sales_now, frozen_only=management),
        "quarterOptions": _quarter_options(loaded, scope),
        "rolling": rolling,
        "deadlines": [{"week": cal.week_label(l.planned_week), "customer": l.customer_name,
                       "soLine": f"{l.src.sales_order}/{l.src.item}", "lineId": l.line_id,
                       "status": status_pill(cfg, l.status), "overdue": l.overdue, "value": l.value}
                      for l in deadlines],
        "deadlinesTotal": len(risk),
        "quarters": quarter_table(repo, loaded, scope, division, customer, fy, lines),
        "fyPlanTotal": fy_total, "currency": loaded.currency,
        "unavailableFields": list(loaded.unavailable),
    }
    if management:
        # Client, 27 Nov 2026: the live Sales Overview keeps three cards; Frozen Target, Pending Sales, the frozen orders
        # and the efficiency report are on the Frozen Plan & Efficiency page (frozen_plan).
        c = out["cards"]
        c.pop("quarterTarget")
        c["invoicePending"] = {"value": c["ready"]["pending"], "basis": "Total annual sales plan minus sales till date"}
        c["carryForward"] = carry_forward(lines, fy)
        for k in ("ready", "monthTarget", "pendingToDate"):
            c.pop(k)
        out["rolling"]["basis"] = "Live plan from the planning table"
        out["salesBasis"] = _sales_basis(customer)
    return out


def overview_sheets(page: dict) -> list[tuple[str, list[str], list[list]]]:
    """Excel sheets for the management Sales Overview: the cards, the sales trend and the live rolling plan."""
    c = page["cards"]
    cards = [["Annual Sales Plan", c["annualPlan"]["value"], c["annualPlan"]["label"]],
             ["Sales Till Date", c["invoicedYtd"]["value"], c["invoicedYtd"]["against"]],
             ["Sales Pending", c["invoicePending"]["value"], c["invoicePending"]["basis"]]]
    if "carryForward" in c:
        cf = c["carryForward"]
        cards.append(["Carry Forward Plan", cf["value"], f"{cf['label']} · {cf['count']} open lines"])
    trend = [[t["label"], "" if t["sales"] is None else t["sales"], "" if t["target"] is None else t["target"], "frozen" if t.get("frozen") else "not frozen"]
             for t in page["salesTrend"]]
    r = page["rolling"]
    months = [x["label"] for x in r["months"]]
    rolling = [[x["label"], *x["months"], x["total"]] for x in r["rows"]]
    rolling.append(["Monthly total", *r["grandTotal"]["months"], r["grandTotal"]["total"]])
    return [
        ("Cards", ["Card", "Value (₹)", "Note"], cards),
        ("Sales trend", ["Month", "Sales (Invoiced) ₹", "Target (Frozen) ₹", "Frozen?"], trend),
        ("Rolling plan (live)", ["MRP Controller / Division", *months, "Total (₹)"], rolling),
    ]


# ------------------------------------------------------------------------------------------- opening sheet
QUARTER_MONTHS = {1: "April - May - June", 2: "July - Aug - Sep", 3: "Oct - Nov - Dec", 4: "Jan - Feb - March"}


def opening(loaded: Loaded, repo: PlanningRepository, scope: Scope, division: str | None) -> dict:
    """The client's "Opening Sheet": the same blocks and labels as the spreadsheet, for the current financial year."""
    as_of = loaded.as_of
    fy, cur = cal.fy_of(as_of), cal.month_of(as_of)
    lines = narrow(loaded, scope, division)
    fy_months = cal.months_of_fy(fy)
    bl = baselines_for(repo, loaded, fy_months + [cal.add_months(cur, 1)], scope, division)
    by_id = {l.line_id: l for l in lines}
    sales = Sales(loaded, lines, scope, division)
    ir = InvoiceReady(repo, loaded, scope, division, None, lines) if invoice_ready_rule() else None

    def frozen_target(ym: str) -> dict:
        b = bl.get(ym)
        y, mo = int(ym[:4]), int(ym[5:])
        freeze_on = date(y - (mo == 1), (mo - 2) % 12 + 1, 28)  # the 28th of the month before
        return {"month": ym, "label": cal.month_label(ym), "value": m.total_value(b) if b is not None else None,
                "frozen": b is not None, "freezesOn": freeze_on.isoformat()}

    remaining = [ym for ym in fy_months if ym >= cur]
    # Employee Opening Sheet (client, 26 Nov 2026): invoiced sales of the last 6 months, the current one included (to today).
    recent = [cal.add_months(cur, -i) for i in range(5, -1, -1)]
    recent_sales = []
    for ym in recent:
        a, b = _month_bounds(ym)
        recent_sales.append({"month": ym, "label": cal.MONTH_NAMES[int(ym[5:]) - 1],
                             "value": sales.between(a, min(b, as_of)) if a <= as_of else 0.0})
    return {
        **base_info(loaded), "fy": fy, "fyLabel": cal.fy_label(fy), "division": division,
        "months": [{"month": ym, "label": cal.MONTH_NAMES[int(ym[5:]) - 1], "value": m.month_plan_value(ym, lines, bl[ym])}
                   for ym in remaining],
        "recentSales": recent_sales,
        "quarters": [{"quarter": q, "label": f"Q{q}", "months": QUARTER_MONTHS[q], "value": m.quarter_plan(fy, q, lines, bl)}
                     for q in (1, 2, 3, 4)],
        "totalSalesTillDate": sales.ytd(fy, as_of),
        "totalPendingSales": round(sum(l.pending_value for l in lines if l.planned_fin_year == fy and not l.dispatched), 2),
        "frozenTargetCurrent": frozen_target(cur),
        "frozenTargetNext": frozen_target(cal.add_months(cur, 1)),
        "delayOrders": len(m.open_delays(lines)),
        "efficiency": [{"month": ym, "label": cal.MONTH_NAMES[int(ym[5:]) - 1],
                        "value": m.efficiency(bl[ym], by_id) if bl[ym] else None, "frozen": bl[ym] is not None,
                        **_efficiency_v2(bl[ym], by_id), **_efficiency_ir(ir, ym, bl[ym])}
                       for ym in fy_months],
        "efficiencyMode": _efficiency_mode(),
        "currentMonth": cur,
        **_employee_opening_figures(loaded, lines, bl, by_id, fy, cur, fy_months, sales, ir),
        "currency": loaded.currency,
        "unavailableFields": list(loaded.unavailable),
    }


def _pct(now: float, before: float | None) -> float | None:
    return round((now - before) / before * 100, 1) if before else None


def _month_bounds(ym: str) -> tuple[date, date]:
    y, mo = int(ym[:4]), int(ym[5:])
    return date(y, mo, 1), date.fromordinal(date(y + (mo == 12), mo % 12 + 1, 1).toordinal() - 1)


def shown_efficiency(entry: dict, old_key: str = "value") -> float | None:
    """The efficiency % the screens show for one month or quarter entry (FUN-006, 9 Dec 2026), so emails and PDFs print the
    same figure: `efficiencyValue` under the invoice + ready rule ((I - C + U) / T) or v2, else the old line share."""
    if _efficiency_mode() in ("invoice-ready", "v2"):
        return entry.get("efficiencyValue")
    return entry.get(old_key)


def period_efficiency(repo, loaded: Loaded, scope: Scope, division, customer, lines, months: list[str], bl: dict) -> float | None:
    """The efficiency % of a month or a quarter as the screens compute it (used by the summary emails)."""
    mode = _efficiency_mode()
    frozen = [b for ym in months if bl.get(ym) for b in bl[ym]]
    if mode == "invoice-ready":
        x = InvoiceReady(repo, loaded, scope, division, customer, lines).months([(ym, bl.get(ym)) for ym in months])
        return x["pct"] if x else None
    if mode == "v2":
        return _efficiency_v2(frozen if any(bl.get(ym) is not None for ym in months) else None,
                              {l.line_id: l for l in lines})["efficiencyValue"]
    return m.efficiency(frozen, {l.line_id: l for l in lines})


def _efficiency_mode() -> str:
    from .. import config
    if invoice_ready_rule():
        return "invoice-ready"
    return "v2" if config.EFFICIENCY_V2_EMPLOYEE else "lines"


def _efficiency_ir(ir: "InvoiceReady | None", ym: str, baseline) -> dict:
    """Invoice + ready efficiency of one month (rule "invoice-ready"): `efficiencyValue` is the figure the screens show."""
    if ir is None:
        return {}
    x = ir.month(ym, baseline)
    if x is None:
        return {"efficiencyValue": None, "efficiencyQty": None, "invoiceReady": None}
    return {"efficiencyValue": x["pct"], "efficiencyQty": None, "invoiceReady": x}


def _efficiency_v2(baseline, by_id) -> dict:
    """The value / quantity efficiency fields added beside the old figure (openspec efficiency-by-value-and-qty)."""
    e = m.efficiency_value_qty(baseline, by_id)
    if e is None:
        return {"efficiencyValue": None, "efficiencyQty": None, "efficiencyDetail": None}
    return {"efficiencyValue": e["valuePct"], "efficiencyQty": e["qtyPct"], "efficiencyDetail": e}


def _efficiency_card(month: str, old: float | None, baseline, by_id, ir: "InvoiceReady | None" = None) -> dict:
    """Opening Sheet efficiency card. `mode` "invoice-ready": `efficiencyValue` = (I - C + U) / T (InvoiceReady);
    "v2" (EFFICIENCY_V2_EMPLOYEE on): by value and by quantity; "lines": the on-time line share in `value`."""
    return {"month": month, "value": old, "target": 100, "mode": _efficiency_mode(),
            **_efficiency_v2(baseline, by_id), **_efficiency_ir(ir, month, baseline)}


def _employee_opening_figures(loaded, lines, bl, by_id, fy: int, cur: str, fy_months: list[str], sales: "Sales",
                              ir: "InvoiceReady | None" = None) -> dict:
    """Additive figures of the Employee Opening Sheet (cards and the two charts); the old fields are untouched."""
    as_of = loaded.as_of
    first, last = _month_bounds(cur)
    sold = sales.between(first, min(as_of, last))
    prev_first, prev_last = _month_bounds(cal.add_months(cur, -1))
    prev_sold = sales.between(prev_first, prev_last)
    target = m.total_value(bl[cur]) if bl.get(cur) is not None else None
    # The client's rule: pending monthly sales = frozen target - current monthly sales, never below 0. A month that is
    # not frozen has a frozen target of 0, so its pending is 0 (client, 26 Nov 2026: no other figure stands in).
    pending = round(max((target or 0.0) - sold, 0), 2)
    pending_basis = "frozen-target-minus-sales" if target is not None else "not-frozen"
    quarter = cal.quarter_of_month(int(cur[5:]))
    q_plan = m.quarter_plan(fy, quarter, lines, bl)
    prev_plan = m.quarter_plan(fy, quarter - 1, lines, bl) if quarter > 1 else None
    ytd = sales.ytd(fy, as_of)
    prev_ytd = sales.ytd_previous(fy, as_of)
    eff = m.efficiency(bl[cur], by_id) if bl.get(cur) else None
    cards = {
        "totalSales": {"value": ytd, "from": fy_months[0], "to": cur, "changePercent": _pct(ytd, prev_ytd), "against": "last year"},
        "currentMonthly": {"month": cur, "value": sold, "changePercent": _pct(sold, prev_sold), "against": "last month"},
        "pendingMonthly": {"month": cur, "value": pending, "target": target, "basis": pending_basis,
                           "changePercent": None if target is None else _pct(sold, target), "against": "target"},
        "quarterly": {"quarter": quarter, "value": q_plan, "changePercent": _pct(q_plan, prev_plan),
                      "against": f"Q{quarter - 1}" if quarter > 1 else None},
        "frozenTarget": {"month": cur, "frozen": target is not None, "target": target, "achieved": sold,
                         "remaining": None if target is None else round(max(target - sold, 0), 2)},
        "efficiency": _efficiency_card(cur, eff, bl.get(cur), by_id, ir),
    }
    monthly = []
    for ym in fy_months:
        a, b = _month_bounds(ym)
        sold_m = sales.between(a, min(as_of, b)) if a <= as_of else 0.0
        # Client, 3 Dec 2026: Sales (Invoiced) vs Target (Frozen), as on the management Frozen Plan page but for the
        # department: a month that is not frozen has no target (never the live plan)
        monthly.append({"month": ym, "label": cal.MONTH_NAMES[int(ym[5:]) - 1], "sales": sold_m,
                        "target": round(sum(x.value for x in bl[ym]), 2) if bl[ym] is not None else None,
                        "frozen": bl[ym] is not None})
    quarterly = []
    for q in (1, 2, 3, 4):
        qm = cal.quarter_months(fy, q)
        done = [ym for ym in qm if bl.get(ym) is not None]
        rest = [ym for ym in qm if bl.get(ym) is None]
        # The quarter's target is the sum of its frozen months; the note says which months it covers
        note = None if not done or not rest else (f"Target: {', '.join(cal.MONTH_NAMES[int(x[5:]) - 1][:3] for x in done)} only; "
                                                   f"{', '.join(cal.MONTH_NAMES[int(x[5:]) - 1][:3] for x in rest)} not frozen")
        quarterly.append({"quarter": q, "label": f"Q{q}", "sales": sales.quarter(fy, q),
                          "target": round(sum(x.value for ym in done for x in bl[ym]), 2) if done else None,
                          "frozenMonths": done, "note": note})
    return {"cards": cards, "monthlySummary": monthly, "quarterlySummary": quarterly}


# -------------------------------------------------------------------------------------------------- delays
def register_lines(loaded: Loaded, scope: Scope, f: Filters, fy: int, month: str | None) -> list[PlanLine]:
    """Delayed lines of the FY up to the selected month (including greyed ones: grace and customer reasons)."""
    upto = month or cal.month_of(loaded.as_of)
    def listed(l: PlanLine) -> bool:
        if not l.is_delayed:
            return False
        if l.src.delay_from_customer_week:  # open delays always; shipped ones by the customer delivery date's FY and month
            d = l.src.customer_delivery_date
            return not l.dispatched or (cal.fy_of(d) == fy and cal.month_of(d) <= upto)
        return cal.fy_of(l.planned_week_start) == fy and l.planned_month <= upto

    lines = [l for l in scoped(loaded.lines, scope) if listed(l)]
    return apply(lines, Filters(customer=f.customer, division=f.division, reason=f.reason, status=f.status, q=f.q,
                                columns=f.columns, needs_reason=f.needs_reason,
                                exclude_customers=f.exclude_customers))


def _register_sort(lines: list[PlanLine], sort: str | None = None) -> list[PlanLine]:
    if sort:  # a column sort picked on the table (Total Price, Delay by Week ...), over every row
        return sort_lines(lines, sort)
    return sorted(lines, key=lambda l: (l.dispatched, -l.late_by_weeks, l.line_id))


def delays(loaded: Loaded, scope: Scope, f: Filters, fy: int | None, month: str | None, page: int, page_size: int,
           sort: str | None = None) -> dict:
    cfg = loaded.cfg
    fy = fy_arg(fy, loaded)
    month = month_arg(month)
    every = _register_sort(register_lines(loaded, scope, f, fy, month), sort)
    rows = [l for l in every if not l.dispatched]  # R1: the list shows open lines; the figures below use every line
    counted = [l for l in every if l.counted_delay]
    month_start = date(loaded.as_of.year, loaded.as_of.month, 1)
    top, rising = m.top_reason(counted, loaded.as_of, cfg)
    avg = m.average_delay(counted)
    cur_week = cal.week_of(loaded.as_of)
    employee = _employee_delay_figures(loaded, scope, f, fy, month, counted)
    return {
        **base_info(loaded), "fy": fy, "month": month,
        # windowLabel: the ISO week of the FY start (1 April) to the current week
        "currentWeek": cal.week_label(cur_week[1]), "windowLabel": f"W{cal.week_of(cal.fy_start(fy))[1]}-W{cur_week[1]}",
        "graceWeeks": cfg.grace_weeks,
        "kpis": {
            "openDelays": len(m.open_delays(counted)),
            "dispatchedLate": len(m.dispatched_late(counted, month_start, loaded.as_of)),
            "averageDelay": avg,
            "topReason": {"category": top, "label": category_label(cfg, top) if top else None, "rising": rising},
        },
        "distribution": distribution(counted, cfg), "employee": employee,
        "items": [to_dict(l, cfg) for l in paginate(rows, page, page_size)], "page": page, "pageSize": page_size,
        "total": len(rows), "totals": column_filters.totals(rows), "unavailableFields": list(loaded.unavailable),
    }


def _employee_delay_figures(loaded: Loaded, scope: Scope, f: Filters, fy: int, month: str | None, counted: list[PlanLine]) -> dict:
    """Extra figures of the Employee Delay Report (additive): totals the KPI cards compare against, and the customer shares."""
    cfg, as_of = loaded.cfg, loaded.as_of
    upto = month or cal.month_of(as_of)
    base = [l for l in narrow(loaded, scope, f.division, f.customer)
            if cal.fy_of(l.planned_week_start) == fy and l.planned_month <= upto]
    due = m.lines_due(base, as_of)
    open_counted = m.open_delays(counted)
    on_time = [l for l in due if l.dispatched and not l.is_delayed]
    avg = m.average_delay(counted)
    prev = m.average_delay_as_of(counted, date.fromordinal(as_of.toordinal() - 7), cfg.grace_weeks)
    by_customer = Counter(l.customer_name for l in open_counted)
    total = sum(by_customer.values())
    ranked = by_customer.most_common()
    top, rest = ranked[:4], ranked[4:]
    customers = [{"customer": name, "count": n, "share": round(n / total * 100, 1) if total else 0.0} for name, n in top]
    if rest:
        n = sum(c for _, c in rest)
        customers.append({"customer": "Others", "count": n, "share": round(n / total * 100, 1) if total else 0.0})
    return {
        "totalOrders": len(due), "delayedOrders": len(open_counted),
        "avgDelayDays": None if avg is None else round(avg * 7, 1), "avgDelayDaysPrevWeek": None if prev is None else round(prev * 7, 1),
        "onTime": len(on_time), "onTimePercent": round(len(on_time) / len(due) * 100) if due else 0,
        "affectedCustomers": len({l.customer_id for l in open_counted}), "totalCustomers": len({l.customer_id for l in base}),
        "byCustomer": customers,
    }


def delay_rows_for_csv(loaded, scope, f, fy, month, open_only: bool = False, sort: str | None = None) -> list[PlanLine]:
    """Rows of a Delays export. The page's CSV and Excel pass open_only (R1); the monthly PDF keeps every line."""
    rows = _register_sort(register_lines(loaded, scope, f, fy_arg(fy, loaded), month_arg(month)), sort)
    return [l for l in rows if not l.dispatched] if open_only else rows


DELAY_RANGES = ("fy", "quarter", "last-90-days", "last-30-days", "last-fy")
DELAY_STATUSES = ("all", "open", "late")
AGE_BUCKETS = (("1-2", "1–2 weeks", 2.0), ("3-4", "3–4 weeks", 4.0), ("over-4", "Over 4 weeks", None))


def _range_window(rng: str, fy: int, as_of: date) -> tuple[date, date]:
    """[start, end] of a Delays-by-Customer date range. 'fy' keeps today's behaviour: the FY up to the current month."""
    if rng == "fy":
        return cal.fy_start(fy), _month_end(cal.month_of(as_of)) if fy == cal.fy_of(as_of) else cal.fy_end(fy)
    if rng == "quarter":
        return m.quarter_dates(cal.fy_of(as_of), cal.quarter_of_month(as_of.month))
    if rng in ("last-90-days", "last-30-days"):
        days = 90 if rng == "last-90-days" else 30
        return date.fromordinal(as_of.toordinal() - days + 1), as_of
    prev = cal.fy_of(as_of) - 1
    return cal.fy_start(prev), cal.fy_end(prev)


def _a_year_before(d: date) -> date:
    try:
        return d.replace(year=d.year - 1)
    except ValueError:  # 29 Feb
        return d.replace(year=d.year - 1, day=28)


def _week_arg(value: str | None, as_of: date) -> int | None:
    if value in (None, "", "all"):
        return None
    text = value[1:] if value[:1] in ("W", "w") else value
    if not text.isdigit() or not 1 <= int(text) <= 53:
        raise error(422, "week must look like W18")
    return int(text)


def _in_window(l: PlanLine, start: date, end: date) -> bool:
    return start <= l.planned_week_end <= end


def _delayed(l: PlanLine) -> bool:
    """Delayed for the management lists: an open counted delay, or a counted delay that has shipped (late)."""
    return l.counted_delay


def delay_status_key(status) -> str:
    """The status filter as one key: all, open, late, or delayed (open and late together). 422 on anything else."""
    chosen = as_set(status) or frozenset()
    bad = chosen - {"open", "late", "all"}
    if bad:
        raise error(422, f"status must be open, late or all, not {', '.join(sorted(bad))}")
    chosen = chosen - {"all"}
    return "delayed" if len(chosen) == 2 else next(iter(chosen), "all")


def delay_lines_in_view(loaded: Loaded, scope: Scope, division, customer, fy: int, status: str):
    """(every line under the filters, the lines in view, start, end). In view: planned in the FY up to now, plus every
    open delay (an open delay is current, whatever its dates), then the status key keeps open delays or late ones."""
    start, end = _range_window("fy", fy, loaded.as_of)
    all_lines = narrow(loaded, scope, division, customer)
    lines = [l for l in all_lines if _in_window(l, start, end) or l.open_delay]
    if status == "open":
        lines = [l for l in lines if l.open_delay]
    elif status == "late":
        lines = [l for l in lines if l.counted_delay and l.dispatched]
    elif status == "delayed":
        lines = [l for l in lines if l.open_delay or (l.counted_delay and l.dispatched)]
    return all_lines, lines, start, end


def customer_delays(loaded: Loaded, scope: Scope, division: str | None, customer: str | None, selected: str | None,
                    fy: int | None = None, rng: str | None = None, status: str | None = None,
                    week: str | None = None) -> dict:
    """Delays by Customer. Lines in view: those whose planned week ends inside the date range, plus every open
    delay (an open delay is current, whatever its dates). `status` then keeps open delays or late dispatches only."""
    cfg = loaded.cfg
    fy = fy_arg(fy, loaded)
    rng = "fy"  # the page has no date range any more: an old link's `range` is ignored (design D6)
    status = delay_status_key(status)
    as_of = loaded.as_of
    wk = _week_arg(week, as_of)
    all_lines, lines, start, end = delay_lines_in_view(loaded, scope, division, customer, fy, status)
    open_d = m.open_delays(lines)
    late_d = m.dispatched_late(lines, start, end)
    by_customer: dict[str, list[PlanLine]] = {}
    for l in lines:
        by_customer.setdefault(l.customer_id, []).append(l)
    rows = []
    for cid, cl in by_customer.items():
        o = m.open_delays(cl)
        counted = m.counted_delays(cl)
        top, _ = m.top_reason(counted, as_of, cfg)
        rows.append({"customerId": cid, "customer": cl[0].customer_name, "division": cfg.division_label(cl[0].division),
                     "divisionId": cl[0].division, "sos": len({l.src.sales_order for l in cl}),
                     "salesPlan": m.total_value(cl), "dispatched": m.total_value(l for l in cl if l.dispatched),
                     "openDelays": len(o), "valueAtRisk": m.value_at_risk(cl),
                     "lateDispatches": len(m.dispatched_late(cl, start, end)),
                     "topReason": category_label(cfg, top) if top else None, "topReasonId": top})
    rows.sort(key=lambda r: (-r["openDelays"], -r["valueAtRisk"], r["customer"].lower()))
    focus = [l for l in lines if selected is None or l.customer_id == selected]
    stock = set(cfg.stock_customers)  # Vulcan's own stock: left out of Oldest Open Delays only (design D7)
    oldest = sorted((l for l in focus if l.open_delay and l.customer_id not in stock), key=lambda l: (-l.late_by_weeks, l.week_index, l.line_id))
    reasons = distribution(m.open_delays(focus), cfg)
    sel_name = next((l.customer_name for l in lines if l.customer_id == selected), None) if selected else None

    # ---- comparison (design D6): Total Delays as of a week ago, using today's plans
    grace = cfg.grace_weeks
    week_ago = date.fromordinal(as_of.toordinal() - 7)
    open_week_ago = [] if status == "late" else m.open_delays_on(all_lines, week_ago, grace)

    def kpi(now: float, before: float, against: str, on: date) -> dict:
        return {"value": now, "previous": before, "changePercent": _pct(now, before), "against": against,
                "comparedWith": on.isoformat()}

    names = {l.customer_id: l.customer_name for l in lines}
    buckets = []
    for d in cfg.divisions:
        mine = [l for l in open_d if l.division == d.id]
        if not mine:
            continue
        seg = {key: 0 for key, _, _ in AGE_BUCKETS}
        for l in mine:
            weeks = l.late_by_weeks
            key = next(k for k, _, hi in AGE_BUCKETS if hi is None or weeks <= hi)
            seg[key] += 1
        buckets.append({"division": d.id, "label": d.label, "total": len(mine), "segments": seg})
    cur_fy, cur_wk = cal.week_of(as_of)
    delayed = [l for l in lines if _delayed(l) and (wk is None or (l.planned_fy, l.planned_week) == (cur_fy, wk))]
    per: dict[str, int] = {}
    for l in delayed:
        per[l.customer_id] = per.get(l.customer_id, 0) + 1
    by_cust = sorted(per.items(), key=lambda kv: (-kv[1], names[kv[0]].lower()))[:5]
    return {
        **base_info(loaded), "fy": fy, "fyLabel": cal.fy_label(fy),
        "filters": {"division": echo(division), "customer": echo(customer), "range": rng, "status": "open,late" if status == "delayed" else status,
                    "week": f"W{wk}" if wk else None},
        "range": {"id": rng, "start": start.isoformat(), "end": end.isoformat()},
        "selected": selected, "selectedName": sel_name,
        "kpis": {"openDelays": len(open_d), "valueAtRisk": m.value_at_risk(lines), "dispatchedLate": len(late_d),
                 "delayRate": m.delay_rate(lines, as_of), "salesOrders": len({l.src.sales_order for l in lines})},
        "kpiChanges": {
            "totalDelays": kpi(len(open_d), len(open_week_ago), "last week", week_ago),
        },
        "customers": rows,
        "oldest": [{"lineId": l.line_id, "soLine": f"{l.src.sales_order}/{l.src.item}", "customer": l.customer_name,
                    "plannedWeek": cal.week_label(l.planned_week), "plannedMonth": cal.MONTH_NAMES[l.planned_week_start.month - 1],
                    "lateByWeeks": max(round(l.late_by_weeks), 0) if l.late_by_weeks > 0 else 0,
                    "reason": to_dict(l, cfg)["delayReasonLabel"], "reasons": to_dict(l, cfg)["delayReasonLabels"], "status": status_pill(cfg, l.status), "value": l.value,
                    "deliveryDate": l.src.customer_delivery_date.isoformat() if l.src.customer_delivery_date else None,
                    "division": cfg.division_label(l.division), "plannedFy": l.planned_fy, "plannedWeekNo": l.planned_week,
                    "plannedYm": l.planned_month, "notPlanned": l.not_planned}
                   for l in oldest],  # every open delay, shown on the page (client, 3 Dec 2026: no "full list" drawer)
        "openDelayCount": len(oldest),
        "reasons": reasons, "divisionBuckets": buckets,
        "ageBuckets": [{"id": k, "label": label} for k, label, _ in AGE_BUCKETS],
        "delayListByCustomer": [{"customerId": cid, "customer": names[cid], "count": n} for cid, n in by_cust],
        "weekOptions": [{"id": "all", "label": "All weeks"}] + [{"id": f"W{w}", "label": f"W{w}"} for w in range(cur_wk, 0, -1)],
        "currency": loaded.currency,
        "_open": oldest,  # for the Excel export; removed by the router
    }


# ---- the line-level table of Delays by Customer (design D6)
LINE_COLUMNS = (("soNumber", "SO Number"), ("lineItem", "Line Item"), ("schLine", "Sch Line"), ("customer", "Customer"),
                ("division", "Division"), ("material", "Material Code"), ("description", "Description"), ("orderQty", "Order Qty"),
                ("openQty", "Open Qty"), ("totalPrice", "Total Price"), ("deliveryDate", "Customer Delivery Date"),
                ("releaseStatus", "SO Release Status"), ("plannedWeek", "Planned Week"), ("plannedMonth", "Planned Month"),
                ("delayReason", "Delay Reason"))
LINE_PAGE_MAX = 100


def _line_open_qty(l: PlanLine) -> float:
    q = l.open_qty
    return 0.0 if q is None else q


def _line_row(l: PlanLine, cfg: PlanningConfig) -> dict:
    s = l.src
    labels = ", ".join(r.label for r in cfg.reasons_of(l.state.delay_reason))
    return {"lineId": l.line_id, "soNumber": s.sales_order, "lineItem": s.item, "schLine": s.schedule_line,
            "customer": l.customer_name, "customerId": l.customer_id, "division": cfg.division_label(l.division),
            "material": s.material, "description": s.product,
            "orderQty": s.qty, "openQty": _line_open_qty(l), "totalPrice": l.pending_value,
            "deliveryDate": s.customer_delivery_date.isoformat(), "releaseStatus": status_pill(cfg, l.status),
            "plannedWeek": cal.week_label(l.planned_week), "plannedMonth": cal.month_label(l.planned_month),
            "plannedFy": l.planned_fy, "plannedWeekNo": l.planned_week, "plannedYm": l.planned_month, "notPlanned": l.not_planned,
            "delayReason": labels or "—", "delayReasons": [r.label for r in cfg.reasons_of(l.state.delay_reason)]}


def _line_sort_key(column: str):
    """Sort key per column. Text sorts without case; week and month sort by time, not by their label."""
    return {
        "soNumber": lambda l: l.src.sales_order, "lineItem": lambda l: l.src.item, "schLine": lambda l: l.src.schedule_line,
        "customer": lambda l: l.customer_name.lower(), "division": lambda l: l.division,
        "material": lambda l: l.src.material.lower(),
        "description": lambda l: l.src.product.lower(), "orderQty": lambda l: l.src.qty,
        "openQty": _line_open_qty, "totalPrice": lambda l: l.pending_value,
        "deliveryDate": lambda l: l.src.customer_delivery_date, "releaseStatus": lambda l: l.status,
        "plannedWeek": lambda l: l.week_index, "plannedMonth": lambda l: l.planned_month,
        "delayReason": lambda l: (l.state.delay_reason or "~"),  # no reason sorts last
    }[column]


def delay_line_rows(loaded: Loaded, scope: Scope, division, customer, fy: int | None, status, week: str | None,
                    sort: str | None, direction: str | None) -> tuple[list[PlanLine], int, str, str]:
    """Every line the table shows, sorted over all of them (a stable tie-break on the line id): (lines, fy, sort, dir)."""
    fy = fy_arg(fy, loaded)
    column = sort or "soNumber"
    if column not in dict(LINE_COLUMNS):
        raise error(422, f"Cannot sort by '{column}'. Sortable: {', '.join(dict(LINE_COLUMNS))}.")
    direction = direction or "asc"
    if direction not in ("asc", "desc"):
        raise error(422, "dir must be asc or desc")
    key = delay_status_key(status)
    wk = _week_arg(week, loaded.as_of)
    _, lines, _, _ = delay_lines_in_view(loaded, scope, division, customer, fy, key)
    if wk is not None:
        cur_fy = cal.week_of(loaded.as_of)[0]
        lines = [l for l in lines if (l.planned_fy, l.planned_week) == (cur_fy, wk)]
    lines = sorted(lines, key=lambda l: l.line_id)  # the tie-break: equal keys keep this order, in either direction
    return sorted(lines, key=_line_sort_key(column), reverse=direction == "desc"), fy, column, direction


def delay_lines(loaded: Loaded, scope: Scope, division, customer, fy, status, week, sort, direction, offset: int, limit: int) -> dict:
    if offset < 0:
        raise error(422, "offset must be 0 or more")
    if not 1 <= limit <= LINE_PAGE_MAX:
        raise error(422, f"limit must be from 1 to {LINE_PAGE_MAX}")
    lines, fy, column, direction = delay_line_rows(loaded, scope, division, customer, fy, status, week, sort, direction)
    cfg = loaded.cfg
    return {**base_info(loaded), "fy": fy, "sort": column, "dir": direction, "offset": offset, "limit": limit,
            "total": len(lines), "columns": [{"id": k, "label": v} for k, v in LINE_COLUMNS],
            "rows": [_line_row(l, cfg) for l in lines[offset:offset + limit]], "currency": loaded.currency}


def line_sheet(lines: list[PlanLine], cfg: PlanningConfig) -> tuple[str, list[str], list[list]]:
    """The "Lines" sheet: every row under the filters, in the current sort (no 50-row cap)."""
    rows = []
    for l in lines:
        r = _line_row(l, cfg)
        rows.append([r["soNumber"], r["lineItem"], r["schLine"], r["customer"], r["division"], r["material"], r["description"],
                     r["orderQty"], r["openQty"], r["totalPrice"], r["deliveryDate"], r["releaseStatus"]["label"],
                     r["plannedWeek"], r["plannedMonth"], r["delayReason"]])
    return "Lines", [label for _, label in LINE_COLUMNS], rows


def customer_delays_sheets(page: dict, open_lines: list[PlanLine], cfg: PlanningConfig) -> list[tuple[str, list[str], list[list]]]:
    """Excel sheets for Delays by Customer: the customer table, every open delay in view, and the reasons."""
    customers = [[r["division"], r["customer"], r["sos"], r["salesPlan"], r["dispatched"], r["openDelays"],
                  r["valueAtRisk"], r["lateDispatches"], r["topReason"] or ""] for r in page["customers"]]
    opens = []
    for l in open_lines:
        d = to_dict(l, cfg)
        opens.append([f"{l.src.sales_order}/{l.src.item}", l.customer_name, cfg.division_label(l.division),
                      d["plannedWeekDisplay"], d["customerDeliveryDate"] or "", round(l.late_by_weeks, 1),
                      d["delayReasonLabel"] or "No reason", status_pill(cfg, l.status)["label"], l.value])
    reasons = [[r.get("label", ""), r.get("count", 0), r.get("percent", r.get("share", ""))] for r in page["reasons"]]
    return [
        ("Customers", ["Division", "Customer", "SOs", "Sales Plan (₹)", "Dispatched (₹)", "Open Delays", "Value at Risk (₹)",
                       "Late Dispatches", "Top Reason"], customers),
        ("Open delays", ["SO / Line", "Customer", "Division", "Planned Week", "Customer Delivery Date", "Weeks Late",
                         "Reason", "Status", "Value (₹)"], opens),
        ("Reasons", ["Reason", "Open delays", "Percent"], reasons),
    ]


# -------------------------------------------------------------------------------------------------- reports
def reports(loaded: Loaded, repo: PlanningRepository, scope: Scope, month: str | None, customer: str | None,
            start: str | None) -> dict:
    cfg = loaded.cfg
    as_of = loaded.as_of
    month = month_arg(month) or cal.month_of(as_of)
    lines = narrow(loaded, scope, None, customer)
    sales = Sales(loaded, lines, scope, None, customer)
    start = month_arg(start, "from") or month  # the rolling plan starts with the report month
    window = [cal.add_months(start, i) for i in range(3)]
    bl_window = baselines_for(repo, loaded, window, scope, None, customer)
    rolling = []
    for ym in window:
        plan_lines = bl_window[ym] if bl_window[ym] is not None else [l for l in lines if l.planned_month == ym]
        y, mo = int(ym[:4]), int(ym[5:])
        started = date(y, mo, 1) <= as_of
        end = date(y + (mo == 12), mo % 12 + 1, 1)
        disp = sales.between(date(y, mo, 1), date.fromordinal(end.toordinal() - 1)) if started else None
        rolling.append({"month": ym, "label": cal.month_long(ym), "lines": len(plan_lines),
                        "planValue": m.month_plan_value(ym, lines, bl_window[ym]), "dispatched": disp})
    quarter_total = {"lines": sum(r["lines"] for r in rolling), "planValue": round(sum(r["planValue"] for r in rolling), 2),
                     "dispatched": round(sum(r["dispatched"] or 0 for r in rolling), 2)}

    frozen = filtered_baseline(repo, loaded.source, month, scope, None, customer)
    by_id = {l.line_id: l for l in lines}
    weeks = sorted({(b.planned_fy, b.planned_week) for b in frozen} if frozen is not None else
                   {(l.planned_fy, l.planned_week) for l in lines if l.planned_month == month})
    cur_week = cal.week_of(as_of)
    fixed = []
    for fy_w, wk in weeks:
        if frozen is not None:
            members = [(b.value, by_id.get(b.line_id)) for b in frozen if (b.planned_fy, b.planned_week) == (fy_w, wk)]
        else:
            members = [(l.value, l) for l in lines if l.planned_month == month and (l.planned_fy, l.planned_week) == (fy_w, wk)]
        end = cal.week_end(fy_w, wk)
        fixed.append({"week": cal.week_label(wk), "plan": round(sum(v for v, _ in members), 2),
                      "dispatched": round(sum(v for v, l in members if l and l.dispatch_date and l.dispatch_date <= as_of), 2),
                      "overdue": round(sum(v for v, l in members if (l is None or not l.dispatched) and end < as_of), 2),
                      "current": (fy_w, wk) == cur_week})
    prev_month = cal.add_months(month, -1)
    q = cal.quarter_of_month(int(month[5:]))
    mfy = cal.fy_of(date(int(month[:4]), int(month[5:]), 1))
    q_bl = baselines_for(repo, loaded, cal.quarter_months(mfy, q), scope, None, customer)
    q_plan = m.quarter_plan(mfy, q, lines, q_bl)
    q_disp = sales.quarter(mfy, q)
    fy_bl = baselines_for(repo, loaded, cal.months_of_fy(mfy), scope, None, customer)
    window_end = cal.add_months(cal.month_of(as_of), 6)
    open_lines = [l for l in lines if l.open]
    backlog = [l for l in open_lines if cal.month_of(as_of) <= l.planned_month < window_end or l.overdue]
    overdue = [l for l in open_lines if l.overdue]
    fy_now = cal.fy_of(as_of)
    chart = []
    cw = cal.week_index(*cur_week)
    for idx in range(cw, cal.week_index(*cal.week_of(cal.fy_end(fy_now))) + 1):
        fy_i, wk_i = cal.week_from_index(idx)
        chart.append({"week": cal.week_label(wk_i), "weekIndex": idx, "fy": fy_i, "weekNo": wk_i, "current": idx == cw,
                      "value": round(sum(l.value for l in open_lines if l.week_index == idx), 2)})
    y, mo = int(month[:4]), int(month[5:])
    return {
        **base_info(loaded), "month": month, "monthLabel": cal.month_label(month),
        "filters": {"customer": echo(customer), "from": start},
        "note": ("Simulated data for demonstration, as of " + as_of.strftime("%d %b %Y").lstrip("0") if loaded.source == "simulated"
                 else ("SAP data (BigQuery), built " if loaded.source == "bigquery" else "SAP data, last synced ")
                 + (loaded.synced_at.strftime("%d %b %Y %H:%M UTC") if loaded.synced_at else "just now")),
        "connector": {"simulated": "SIMULATED DATA", "bigquery": "SAP DATA (BIGQUERY)"}.get(loaded.source, "SAP CONNECTOR ACTIVE"),
        "generatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "rolling": {"title": f"{cal.month_label(window[0])} - {cal.month_label(window[-1])}", "rows": rolling, "total": quarter_total},
        "fixed": {"month": month, "frozen": frozen is not None, "total": round(sum(w["plan"] for w in fixed), 2), "weeks": fixed,
                  "freezeNote": None if frozen is not None else
                  f"Not frozen yet. Freezes on {cal.freeze_date_for(month).day} {cal.LONG_MONTHS[int(prev_month[5:]) - 1]} at 11:59 PM."},
        "cards": {
            "totalValueQuarter": {"quarter": f"Q{q}", "value": q_plan, "fyTarget": m.fy_plan(mfy, lines, fy_bl)},
            "dispatchedQuarter": {"value": q_disp, "achievementPercent": m.achievement(q_disp, q_plan)},
            "pendingPlan": {"value": m.total_value(backlog)},
            "overdue": {"value": m.total_value(overdue)},
        },
        "weekly": chart, "currency": loaded.currency,
        "unavailableFields": list(loaded.unavailable),
    }
