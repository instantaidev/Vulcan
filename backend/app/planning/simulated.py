"""The simulated dataset (design D11): deterministic, built lazily once per process.

Contents: every row of the five client designs (demo_fixture.yaml) plus generated lines for FY 25-26 and FY 26-27,
scaled so the Sales Overview headline numbers of the designs hold exactly at the default as-of date (24 Sep 2026):

    plan per quarter  Q1 10.80  Q2 15.16  Q3 12.25  Q4 7.73  (Cr)      dispatched  Q1 10.79  Q2 10.98  (YTD 21.77)
    efficiency        Q1 99%    Q2 72%                                  last year's dispatched YTD 19.37 (+12.4%)

The dataset is built for a fixed "design date" (BUILD_AS_OF). Other DEMO_AS_OF values still work: pages derive their
numbers from the lines and the date they are given.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path

import yaml

from . import calendar as cal
from .config import get as planning_config
from .models import LineSource, LineState
from .repository import BaselineLine

FIXTURE = Path(__file__).resolve().parent / "demo_fixture.yaml"
BUILD_AS_OF = date(2026, 9, 24)
SEED = 20260924
CRORE = 10_000_000

# Anchors from the designs (rupees)
PLAN = {1: 10.80 * CRORE, 2: 15.16 * CRORE, 3: 12.25 * CRORE, 4: 7.73 * CRORE}
DISPATCHED = {1: 10.79 * CRORE, 2: 10.98 * CRORE}
PREVIOUS_YTD_DISPATCHED = 19.37 * CRORE
EFFICIENCY_TARGET = {1: 0.99, 2: 0.72}

PRODUCTS = {
    "MMP": [("Mill Liner Set", "Sets", 20, 140), ("Crusher Wear Plate", "Units", 30, 400), ("Conveyor Idler Frame", "Units", 100, 900),
            ("Chute Liner Plate", "Units", 60, 600), ("Insulated Panel V2", "Sq Ft", 400, 3000), ("Grinding Ball Charge", "Kgs", 2000, 20000),
            ("Standard Joint P4", "Units", 1000, 6000), ("Joint Connector T1", "Units", 1500, 8000), ("Pressure Vessel Shell", "Units", 2, 12),
            ("Fabricated Duct", "Meters", 100, 900), ("Support Frame", "Units", 20, 200)],
    "GEARS": [("Helical Gear Set", "Sets", 4, 40), ("Planetary Gearbox", "Units", 2, 14), ("Pinion Shaft", "Units", 10, 90),
              ("Gear Coupling", "Units", 20, 160), ("Bevel Gear", "Units", 10, 80), ("Structural Beam S1", "Meters", 200, 1500),
              ("Heavy Bracket Z2", "Units", 80, 600), ("Anchor Rod S1", "Kgs", 500, 4000), ("Steel Platform", "Units", 5, 40),
              ("Cable Tray", "Meters", 300, 2500)],
}
DIVISION_WEIGHTS = {"MMP": 0.55, "GEARS": 0.45}
REMARKS = ["Customer changed specs", "Steel delivery lag", "Weld seam rework req", "Awaiting drawing approval", "Truck unavailability",
           "Customer inspection wait", "Painting defect rework", "Fasteners delayed", "Vendor casting late", "Re-test required"]
REASON_WEIGHTS = [("design-hold", 14), ("design-change", 6), ("drawing-approval", 5), ("raw-material", 18), ("material-stock", 6),
                  ("qa-rejection", 14), ("qa-clearing", 6), ("mitigation", 9), ("logistics", 5), ("vehicle", 4), ("documentation", 3),
                  ("customer-clearance", 5), (None, 12)]
OPEN_STATUSES = [("planned", 30), ("mkt-approval", 10), ("design", 12), ("process", 10), ("qa-review", 10), ("in-production", 22),
                 ("ready", 4), ("hold", 2)]


@dataclass
class Dataset:
    lines: list[LineSource]
    states: dict[str, LineState]
    baselines: dict[str, list[BaselineLine]]  # month 'YYYY-MM' -> frozen lines
    customers: list[dict]
    by_id: dict[str, LineSource] = field(default_factory=dict)


@dataclass
class _G:  # a generated line while it is being built
    month: str
    fy: int
    week: int
    customer: dict
    product: tuple
    weight: float
    cat: str = "future"  # ontime | late | open | future
    dispatch: date | None = None
    quarter: int = 0
    src: LineSource | None = None

    @property
    def fiscal(self) -> int:
        """The financial year of the line's month (`fy` is the ISO week-year of its planned week)."""
        y, m = int(self.month[:4]), int(self.month[5:])
        return y if m >= 4 else y - 1


def _pick(rng: random.Random, weighted):
    total = sum(w for _, w in weighted)
    r = rng.random() * total
    for item, w in weighted:
        r -= w
        if r <= 0:
            return item
    return weighted[-1][0]


def _legacy_start(fy: int, week: int) -> date:
    """Start date of a week numbered the old way (financial-year weeks: W1 starts 1 April), as the fixture is written."""
    return date(fy, 4, 1) + timedelta(days=7 * (week - 1))


def _legacy_week(fy: int, week: int) -> tuple[int, int]:
    """The ISO week holding most of an old financial-year week (its Thursday... or start + 2 days)."""
    return cal.week_of(_legacy_start(fy, week) + timedelta(days=2))


def _old_week(g) -> int:
    """The old financial-year week number of a generated line's planned week (the design's thresholds use them)."""
    return (cal.week_start(g.fy, g.week) - date(cal.fy_of(cal.week_start(g.fy, g.week)), 4, 1)).days // 7 + 1


def _weeks_starting_in(month: str) -> list[tuple[int, int]]:
    """The planned weeks (ISO year, week) that belong to `month`."""
    y = int(month[:4])
    return [(yr, wk) for yr in (y - 1, y, y + 1) for wk in range(1, cal.weeks_in_year(yr) + 1)
            if cal.planned_month(yr, wk) == month]


def _qty(rng, product):
    lo, hi = product[2], product[3]
    return int(round(rng.uniform(lo, hi) / 5) * 5) or lo


def _fixture():
    return yaml.safe_load(FIXTURE.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def dataset() -> Dataset:
    from .metrics import quarter_dates  # local import: metrics imports models, not this module

    rng = random.Random(SEED)
    fx = _fixture()
    customers = fx["customers"]
    by_name = {c["name"]: c for c in customers}
    by_div: dict[str, list[dict]] = {}
    for c in customers:
        by_div.setdefault(c["division"], []).append(c)

    def customer_for_division():
        div = _pick(rng, list(DIVISION_WEIGHTS.items()))
        return rng.choice(by_div[div])

    # ------------------------------------------------------------------ 1. which lines exist, per month
    counts = {ym: 50 for ym in cal.months_of_fy(2025)}
    counts.update({"2026-04": 62, "2026-05": 64, "2026-06": 64, "2026-07": 66, "2026-08": 68, "2026-09": 51,
                   "2026-10": 70, "2026-11": 60, "2026-12": 52, "2027-01": 40, "2027-02": 36, "2027-03": 34})
    gens: list[_G] = []
    for ym, n in counts.items():
        weeks = _weeks_starting_in(ym)
        for _ in range(n):
            fy, wk = rng.choice(weeks)
            cust = customer_for_division()
            product = rng.choice(PRODUCTS[cust["division"]])
            g = _G(ym, fy, wk, cust, product, rng.lognormvariate(0, 0.55))
            g.quarter = cal.quarter_of_month(int(ym[5:]))
            gens.append(g)

    # ------------------------------------------------- 2. what happened to each line before the design date
    def dispatch_between(lo: date, hi: date) -> date:
        if hi <= lo:
            return lo
        return lo + timedelta(days=rng.randint(0, (hi - lo).days))

    def in_month(g: _G, cap: date | None = None) -> tuple[date, date]:
        """The days of the line's planned week that fall in its own month (and up to `cap`): an on-time shipment
        stays in the month, and so in the quarter, the line was planned for (ISO weeks straddle month ends)."""
        y, m = int(g.month[:4]), int(g.month[5:])
        m_start = date(y, m, 1)
        m_end = date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1)
        hi = min(cal.week_end(g.fy, g.week), m_end)
        return max(cal.week_start(g.fy, g.week), m_start), min(hi, cap) if cap else hi

    def assign_history(group: list[_G], on_time_quota: int, late_share: float, cap: date):
        """Mark lines ontime / late / open so that exactly `on_time_quota` are on time (a week that has not started
        by `cap` can only be open)."""
        forced = [g for g in group if cal.week_start(g.fy, g.week) > cap]
        free = [g for g in group if g not in forced]
        rng.shuffle(free)
        for g in free[:on_time_quota]:
            g.cat = "ontime"
            g.dispatch = dispatch_between(*in_month(g, cap))
        rest = free[on_time_quota:]
        n_late = int(round(len(rest) * late_share))
        for i, g in enumerate(rest):
            e = cal.week_end(g.fy, g.week)
            if i < n_late and e < cap:
                g.cat = "late"
                g.dispatch = dispatch_between(e + timedelta(days=1), min(cap, e + timedelta(days=45)))
            else:
                g.cat = "open"
        for g in forced:
            g.cat = "open"

    q1 = [g for g in gens if g.fiscal == 2026 and g.quarter == 1]
    q2 = [g for g in gens if g.fiscal == 2026 and g.quarter == 2]
    assign_history(q1, 188, 0.5, date(2026, 6, 30))
    # Q2 baseline = generated + fixture (delay register 16 + deadlines 4, none shipped on time): 205 lines, 72% on time
    q2_total = len(q2) + len(fx["delay_register"]) + len(fx["deadlines"])
    assign_history(q2, round(q2_total * EFFICIENCY_TARGET[2]), 0.4, BUILD_AS_OF)
    for g in gens:
        if g.fiscal == 2025:  # last year: nearly everything shipped, 8% late
            e, s = cal.week_end(g.fy, g.week), cal.week_start(g.fy, g.week)
            # a line in the last week of the year ships on time: a late shipment would fall into this year's Q1
            if rng.random() < 0.92 or e >= date(2026, 3, 31):
                g.cat, g.dispatch = "ontime", dispatch_between(*in_month(g))
            else:
                g.cat, g.dispatch = "late", dispatch_between(e + timedelta(days=1), min(e + timedelta(days=40), date(2026, 3, 31)))

    # ------------------------------------------------------------------ 3. fixture lines (values stay as designed)
    fixed: list[LineSource] = []
    fixed_state: dict[str, LineState] = {}

    def add_fixed(so, item, sl, cust_name, product, qty, unit, value, delivery, dispatch=None, design=None, repeat=None,
                  status=None, remarks="", reason=None, comm=None):
        c = by_name[cust_name]
        src = LineSource(sales_order=str(so), item=str(item), schedule_line=str(sl), customer_id=c["id"],
                         customer_name=c["name"], division=c["division"], material="MAT-" + str(so)[-4:], product=product,
                         qty=qty, unit=unit, unit_price=round(value / qty, 2), currency="INR",
                         customer_delivery_date=delivery, dispatch_date=dispatch, sap_status="C" if dispatch else "A",
                         design_no=design, repeat=repeat, customer_po="PO-" + str(so)[-5:].rjust(5, "0"))
        fixed.append(src)
        fixed_state[src.line_id] = LineState(status=status, remarks=remarks or "", delay_reason=reason,
                                             communicated_fy=_legacy_week(2026, comm)[0] if comm else None,
                                             communicated_week=_legacy_week(2026, comm)[1] if comm else None)

    for r in fx["sales_plan"]:
        add_fixed(r["so"], r["item"], r["sl"], r["customer"], r["product"], r["qty"], r["unit"], r["value"],
                  _legacy_start(2026, r["week"]) + timedelta(days=2), design=r["design"], repeat=r["repeat"],
                  status=r["status"], remarks=r["remarks"])
    for r in fx["deadlines"]:
        add_fixed(r["so"], r["item"], 1, r["customer"], r["product"], r["qty"], r["unit"], r["value"],
                  _legacy_start(2026, r["week"]) + timedelta(days=1), status=r["status"], design="DSN-" + r["so"][-5:])
    for r in fx["delay_register"]:
        planned = date.fromisoformat(r["planned"])
        fy, wk = cal.week_of(planned)
        dispatched = date.fromisoformat(r["dispatched"]) if r.get("dispatched") else None
        if dispatched and dispatched > BUILD_AS_OF:  # the design shows dates after its own "today": clip them
            dispatched = BUILD_AS_OF
        add_fixed(r["so"], r["item"], 1, r["customer"], "Fabricated Assembly " + r["design"], 100, "Units", r["value"],
                  cal.week_start(fy, wk) + timedelta(days=1), dispatch=dispatched, design=r["design"],
                  status=None if dispatched else r["status"], remarks=r["remarks"], reason=r["reason"], comm=r["comm"])
    oo = fx["oldest_open"]
    post_freeze: set[str] = set()  # lines added to a sales order after its month was frozen: not in any baseline
    for r in oo["rows"]:
        post_freeze.add(f'{r["so"]}/{r["item"]}/1')
        add_fixed(r["so"], r["item"], 1, oo["customer"], "Turbine Casing Component", 50, "Units", r["value"],
                  _legacy_start(2026, r["week"]) + timedelta(days=1), status=r["status"], reason=r["reason"],
                  design="TC-" + r["so"][-3:])

    fixed_in_month: dict[str, list[LineSource]] = {}
    for src in fixed:
        if src.line_id in post_freeze:
            continue
        fixed_in_month.setdefault(cal.planned_month(*cal.week_of(src.customer_delivery_date)), []).append(src)

    # ------------------------------------------- 4. scale the generated values to the anchors (weights -> rupees)
    def fixed_sum(months, pred=lambda s: True):
        return sum(s.value for m in months for s in fixed_in_month.get(m, []) if pred(s))

    k: dict[int, float] = {}
    f_open: dict[int, float] = {}
    for q in (1, 2):
        months = cal.quarter_months(2026, q)
        grp = [g for g in gens if g.fiscal == 2026 and g.quarter == q]
        lo, hi = quarter_dates(2026, q)
        F_p = fixed_sum(months)
        F_d = fixed_sum(months, lambda s: s.dispatch_date is not None and lo <= s.dispatch_date <= hi)
        A = sum(g.weight for g in grp if g.cat in ("ontime", "late"))
        B = sum(g.weight for g in grp if g.cat == "open")
        k[q] = (DISPATCHED[q] - F_d) / A
        f_open[q] = max(((PLAN[q] - F_p) / k[q] - A) / B, 0.01) if B else 1.0
    for q in (3, 4):
        grp = [g for g in gens if g.fiscal == 2026 and g.quarter == q]
        k[q] = (PLAN[q] - fixed_sum(cal.quarter_months(2026, q))) / sum(g.weight for g in grp)
        f_open[q] = 1.0
    window_w = sum(g.weight for g in gens if g.fiscal == 2025 and g.dispatch and date(2025, 4, 1) <= g.dispatch <= date(2025, 9, 24))
    k_prev = PREVIOUS_YTD_DISPATCHED / window_w

    # ----------------------------------------------------------------------- 5. build the generated LineSources
    so_counter = 45002000
    lines: list[LineSource] = []
    ordered = sorted(gens, key=lambda g: (g.month, g.week))
    for g in ordered:
        so_counter += rng.randint(1, 9)
        scale = k_prev if g.fiscal == 2025 else k[g.quarter] * (f_open[g.quarter] if g.cat == "open" else 1.0)
        qty = _qty(rng, g.product)
        value = max(g.weight * scale, 1000.0)
        wk_start, wk_end = cal.week_start(g.fy, g.week), cal.week_end(g.fy, g.week)
        delivery = wk_start + timedelta(days=rng.randint(0, (wk_end - wk_start).days))
        g.src = LineSource(
            sales_order=str(so_counter), item=f"{rng.choice([1, 2, 3, 4]) * 10:03d}", schedule_line="1",
            customer_id=g.customer["id"], customer_name=g.customer["name"], division=g.customer["division"],
            material=f"MAT-{rng.randint(1000, 9999)}", product=g.product[0], qty=qty, unit=g.product[1],
            unit_price=round(value / qty, 2), currency="INR", customer_delivery_date=delivery, dispatch_date=g.dispatch,
            sap_status="C" if g.dispatch else "A", design_no=f"DSN-{rng.randint(1000, 4999)}-{rng.choice('ABCDEFXYZ')}",
            repeat=rng.choice(["R", "N", "N"]), customer_po=f"PO-{rng.randint(40000, 49999)}")
        lines.append(g.src)

    # ---------------------------------------------------------------- 6. planning state (what planners set)
    states: dict[str, LineState] = {}
    for g in ordered:
        st = LineState()
        history = g.fiscal == 2026 and g.quarter in (1, 2) and g.cat in ("late", "open")
        if g.cat == "open":
            st.status = _pick(rng, [(s, w) for s, w in OPEN_STATUSES if s != "planned"])
        elif g.cat == "future":
            st.status = _pick(rng, OPEN_STATUSES)
            if rng.random() < 0.08:
                st.remarks = rng.choice(["Pending client", "Rush order", "Critical batch", "Awaiting approval"])
        cur_idx = cal.week_index(*cal.week_of(BUILD_AS_OF))
        if g.cat in ("open", "future") and cur_idx <= cal.week_index(g.fy, g.week) <= cur_idx + 1:
            st.status = "ready"  # the current and next week's generated lines are staged: the design's four deadlines stay on top
        if history:
            if rng.random() < 0.45:
                st.remarks = rng.choice(REMARKS)
            st.delay_reason = _pick(rng, REASON_WEIGHTS)
            if st.delay_reason and rng.random() < 0.55:
                st.communicated_fy, st.communicated_week = _legacy_week(2026, rng.randint(min(max(_old_week(g), 18), 26), 26))
            if rng.random() < 0.4:  # re-planned after the freeze: the baseline keeps the frozen week
                target = g.dispatch or BUILD_AS_OF + timedelta(days=rng.randint(7, 35))
                st.planned_fy, st.planned_week = cal.week_of(target)
                if cal.week_index(st.planned_fy, st.planned_week) <= cal.week_index(*_legacy_week(2026, 27)):
                    st.status = "ready"
        elif g.cat == "ontime" and g.fiscal == 2026 and rng.random() < 0.05:
            st.remarks = rng.choice(["Dispatched with partial documents", "Customer collected", "Express freight"])
        if st != LineState():
            states[g.src.line_id] = st
    # a few old open delays with no reason yet, so the notification bell has something to show: two per department.
    # A re-planned line is no longer late; if a department has too few others, its oldest re-planned ones go back to
    # their original week (before the Q3/Q4 trim below, so the quarter plans still match).
    stale = [g for g in ordered if g.cat == "open" and g.fiscal == 2026 and g.quarter in (1, 2)
             and cal.week_end(g.fy, g.week) < BUILD_AS_OF - timedelta(days=14)]
    for div in DIVISION_WEIGHTS:
        mine = [g for g in stale if g.src.division == div]
        kept = [g for g in mine if states.get(g.src.line_id, LineState()).planned_week is None]
        moved = [g for g in mine if g not in kept]
        for g in (kept + moved)[:2]:
            st = states.setdefault(g.src.line_id, LineState())
            st.planned_fy = st.planned_week = None
            st.delay_reason = None
            if st.status == "ready":
                st.status = "in-production"

    lines.extend(fixed)
    states.update(fixed_state)

    # Lines re-planned from September into October move the CURRENT plan of Q3 (not the frozen one): trim the
    # generated Q3/Q4 lines so the quarter plans still equal the design's numbers.
    def current_month(src: LineSource) -> str:
        st = states.get(src.line_id)
        if st and st.planned_week:
            return cal.planned_month(st.planned_fy, st.planned_week)
        return cal.planned_month(*cal.week_of(src.customer_delivery_date))

    for q in (3, 4):
        months = set(cal.quarter_months(2026, q))
        mine = [g for g in ordered if g.fiscal == 2026 and g.quarter == q]
        mine_ids = {g.src.line_id for g in mine}
        total = sum(l.value for l in lines if current_month(l) in months)
        generated = sum(l.value for l in lines if l.line_id in mine_ids and current_month(l) in months)
        if generated:
            ratio = (generated - (total - PLAN[q])) / generated
            for g in mine:
                g.src.unit_price = round(g.src.unit_price * ratio, 2)

    # -------------------------------------------------------------------------------- 7. baselines (frozen months)
    baselines: dict[str, list[BaselineLine]] = {}
    for src in lines:
        if src.line_id in post_freeze:
            continue
        fy, wk = cal.week_of(src.customer_delivery_date)  # the week planned when the month was frozen
        ym = cal.planned_month(fy, wk)
        if ym <= "2026-09":
            baselines.setdefault(ym, []).append(BaselineLine(src.line_id, src.division, src.customer_id, fy, wk, src.value))
    ds = Dataset(lines=lines, states=states, baselines=baselines, customers=customers)
    ds.by_id = {l.line_id: l for l in lines}
    return ds


def freeze_timestamp(month: str) -> str:
    return f"{cal.freeze_date_for(month).isoformat()}T06:00:00"


def seed_repository(repo, source: str = "simulated") -> bool:
    """Write the pre-frozen baselines (Apr 2025 - Sep 2026) the first time. Returns True when it seeded."""
    if repo.freezes(source):
        return False
    for month, month_lines in sorted(dataset().baselines.items()):
        repo.freeze(source, month, month_lines, freeze_timestamp(month), "system")
    return True
