"""Efficiency = (I - C + U) / T (client, 4 Dec 2026); without invoice lines it falls back to invoiced + ready added (2 Dec)."""

from datetime import date, datetime, timezone
from types import SimpleNamespace as NS

import pytest

from app.auth.adapters.sqlite_store import SqliteStore
from app.planning import efficiency, pages
from app.planning.bigquery_source import BillingItem, SalesDaily, item_key
from app.planning.config import get as planning_config
from app.planning.models import LineSource, LineState, build_line
from app.planning.repository import BaselineLine, ReadyOpenLine, SqlitePlanningRepository
from app.planning.services import Scope

CFG = planning_config()


def line(so, qty, open_qty, ready, as_of, price=1e7, division="MMP", customer="C1", order_type=None, done=False):
    s = LineSource(so, "10", "1", customer, customer, division, "M", "P", qty, "ST", price, "INR", date(2026, 12, 28),
                   open_qty=open_qty, ready_qty=ready, completed=done, dispatch_date=date(2026, 12, 5) if done else None,
                   delay_from_customer_week=True, order_type=order_type)
    return build_line(s, LineState(), as_of, CFG)


def loaded(lines, as_of, invoices, items=None):
    return NS(source="bigquery", lines=lines, as_of=as_of, synced_at=datetime(2026, 12, 1, tzinfo=timezone.utc), cfg=CFG,
              sales=SalesDaily([("MMP", d, v, v) for d, v in invoices], items), by_id={l.line_id: l for l in lines})


def bill(so, day, qty, value, item="10", division="MMP", customer="C1"):
    return BillingItem(division, customer, item_key(so, item), day, qty, value, value)


class Repo:
    def __init__(self, openings=None):
        self.openings = dict(openings or {})

    def ready_open(self, source, month):
        return self.openings.get(month)

    def save_ready_open(self, source, month, lines, at):
        if month in self.openings:
            return False
        self.openings[month] = list(lines)
        return True


def frozen(line_id, open_qty, ready=0.0, price=1e7, order_type=None):
    return BaselineLine(line_id, "MMP", "C1", 2026, 50, open_qty * price, open_qty, ready, price, None, order_type)


ALL = Scope(None)


def test_the_whatsapp_case_is_100_percent():
    # Frozen A (15 Cr) + B (5 Cr) = 20 Cr. A is invoiced (15 Cr); C, not frozen, is made ready (5 Cr); B is stuck.
    d = date(2026, 12, 20)
    c = line("C", 5, 5, 5, d)
    ld = loaded([c], d, [(date(2026, 12, 10), 15e7)])
    ir = pages.InvoiceReady(Repo({"2026-12": []}), ld, ALL)
    x = ir.month("2026-12", [frozen("A/10/1", 15), frozen("B/10/1", 5)])
    assert (x["target"], x["invoiced"], x["readyAdded"], x["achieved"], x["pct"]) == (20e7, 15e7, 5e7, 20e7, 100.0)


def test_ready_in_december_invoiced_in_january_counts_once():
    jan = date(2027, 1, 10)
    c_invoiced = line("C", 5, 0, None, jan, done=True)
    ld = loaded([c_invoiced], jan, [(date(2026, 12, 10), 15e7), (date(2027, 1, 5), 5e7)])
    repo = Repo({"2026-12": [], "2027-01": [ReadyOpenLine("C/10/1", "MMP", "C1", 5, 1e7)]})
    ir = pages.InvoiceReady(repo, ld, ALL)
    dec = ir.month("2026-12", [frozen("A/10/1", 15), frozen("B/10/1", 5)])
    assert dec["achieved"] == 20e7 and dec["pct"] == 100.0  # December keeps C as ready (closing = January's opening)
    j = ir.month("2027-01", [frozen("D/10/1", 10)])
    assert (j["invoiced"], j["readyAdded"], j["achieved"]) == (5e7, -5e7, 0.0)  # C's invoice is not counted again


def test_the_target_is_the_whole_frozen_target():
    # stock already ready at the freeze stays in T (client, 4 Dec 2026: option a)
    d = date(2026, 12, 20)
    x = pages.InvoiceReady(Repo({"2026-12": []}), loaded([], d, [], []), ALL).month("2026-12", [frozen("A/10/1", 10, ready=4)])
    assert x["target"] == 10e7


def test_the_formula_i_minus_c_plus_u():
    # On 1 Dec: A has 2 ready (1 Cr each), P has 3 ready. December: A invoiced 2 at a new price (2.4 Cr in all) -> C = 2.4 Cr;
    # B made ready and invoiced (2 Cr); N made ready, not invoiced (5 Cr) -> U; P invoiced 1 of its 3 and has 4 ready at the
    # end (2 left from the 1st, 2 new) -> C 1 Cr, U 2 Cr. I = 2.4 + 2 + 1 + 3 (an order with no ready stock).
    d = date(2026, 12, 20)
    n = line("N", 5, 5, 5, d)
    p = line("P", 10, 9, 4, d)
    items = [bill("0000000A", date(2026, 12, 3), 2, 2.4e7, item="000010"), bill("B", date(2026, 12, 5), 2, 2e7),
             bill("P", date(2026, 12, 6), 1, 1e7), bill("Q", date(2026, 12, 7), 3, 3e7),
             bill("A", date(2026, 11, 30), 9, 9e7)]  # November: not this month
    ld = loaded([n, p], d, [(date(2026, 12, 3), 2.4e7), (date(2026, 12, 5), 2e7), (date(2026, 12, 6), 1e7), (date(2026, 12, 7), 3e7)], items)
    repo = Repo({"2026-12": [ReadyOpenLine("A/10/1", "MMP", "C1", 2, 1e7), ReadyOpenLine("P/10/1", "MMP", "C1", 3, 1e7)]})
    x = pages.InvoiceReady(repo, ld, ALL).month("2026-12", [frozen("A/10/1", 2), frozen("N/10/1", 5), frozen("X/10/1", 13)])
    assert (x["invoiced"], x["readyEarlier"], x["readyNotInvoiced"]) == (8.4e7, 3.4e7, 7e7)
    assert x["achieved"] == 12e7 and x["target"] == 20e7 and x["pct"] == 60.0
    assert x["readyAdded"] == 4e7  # 9 Cr ready at the end - 5 Cr on the 1st, kept for reference


def test_ready_stock_that_leaves_without_an_invoice_is_ignored():
    d = date(2026, 12, 20)
    gone = line("A", 4, 4, 0, d)  # 4 ready on the 1st, none now and nothing invoiced (moved out of the order)
    x = pages.InvoiceReady(Repo({"2026-12": [ReadyOpenLine("A/10/1", "MMP", "C1", 4, 1e7)]}), loaded([gone], d, [], []), ALL) \
        .month("2026-12", [frozen("A/10/1", 4)])
    assert (x["readyEarlier"], x["readyNotInvoiced"], x["achieved"]) == (0.0, 0.0, 0.0)
    assert x["readyAdded"] == -4e7  # the old rule would have taken it off


def test_c_and_u_follow_the_department_and_customer_filters():
    d = date(2026, 12, 20)
    items = [bill("A", date(2026, 12, 3), 1, 1e7), bill("F", date(2026, 12, 3), 1, 1e7, division="FAB"),
             bill("K", date(2026, 12, 3), 1, 1e7, customer="C2")]
    repo = Repo({"2026-12": [ReadyOpenLine("A/10/1", "MMP", "C1", 1, 1e7), ReadyOpenLine("F/10/1", "FAB", "C1", 1, 1e7),
                             ReadyOpenLine("K/10/1", "MMP", "C2", 1, 1e7)]})
    ld = loaded([], d, [(date(2026, 12, 3), 2e7)], items)
    assert pages.InvoiceReady(repo, ld, ALL, division="MMP").month("2026-12", [frozen("A/10/1", 1)])["readyEarlier"] == 2e7
    assert pages.InvoiceReady(repo, ld, ALL, division="MMP", customer="C1").month("2026-12", [frozen("A/10/1", 1)])["readyEarlier"] == 1e7
    no_c2 = Scope(None, exclude_customers=frozenset({"C2"}))
    assert pages.InvoiceReady(repo, ld, no_c2).month("2026-12", [frozen("A/10/1", 1)])["readyEarlier"] == 2e7


def test_a_past_month_closes_on_the_next_opening_and_months_add_up():
    jan = date(2027, 1, 10)
    items = [bill("C", date(2027, 1, 5), 5, 5e7)]
    ld = loaded([], jan, [(date(2026, 12, 10), 15e7), (date(2027, 1, 5), 5e7)], items)
    repo = Repo({"2026-12": [], "2027-01": [ReadyOpenLine("C/10/1", "MMP", "C1", 5, 1e7)]})
    ir = pages.InvoiceReady(repo, ld, ALL)
    dec = ir.month("2026-12", [frozen("A/10/1", 15), frozen("B/10/1", 5)])
    assert (dec["readyEarlier"], dec["readyNotInvoiced"], dec["achieved"], dec["pct"]) == (0.0, 5e7, 20e7, 100.0)
    j = ir.month("2027-01", [frozen("D/10/1", 10)])
    assert (j["invoiced"], j["readyEarlier"], j["readyNotInvoiced"], j["achieved"]) == (5e7, 5e7, 0.0, 0.0)  # counted once
    both = ir.months([("2026-12", [frozen("A/10/1", 15), frozen("B/10/1", 5)]), ("2027-01", [frozen("D/10/1", 10)])])
    assert (both["target"], both["achieved"], both["readyEarlier"], both["readyNotInvoiced"], both["pct"]) == (30e7, 20e7, 5e7, 5e7, 66.7)


def test_free_supply_is_left_out_of_the_target_and_a_month_without_opening_counts_invoices_only():
    d = date(2026, 12, 20)
    ld = loaded([line("C", 5, 5, 5, d)], d, [(date(2026, 12, 10), 5e7)])
    x = pages.InvoiceReady(Repo(), ld, ALL).month("2026-12", [frozen("A/10/1", 10), frozen("Z/10/1", 10, order_type="ZFD1")])
    assert x["target"] == 10e7 and x["readyAdded"] is None and not x["readyKnown"] and x["pct"] == 50.0


def test_not_frozen_and_months_to_come():
    d = date(2026, 12, 20)
    ir = pages.InvoiceReady(Repo({"2026-12": []}), loaded([], d, []), ALL)
    assert ir.month("2026-12", None) is None
    assert ir.month("2027-01", [frozen("A/10/1", 1)])["started"] is False
    assert ir.months([("2027-01", [frozen("A/10/1", 1)])]) is None  # a month to come gives no figure yet


def test_division_and_customer_filters_apply_to_the_opening_stock():
    d = date(2026, 12, 20)
    repo = Repo({"2026-12": [ReadyOpenLine("a", "MMP", "C1", 1, 1e7), ReadyOpenLine("b", "FAB", "C1", 2, 1e7),
                             ReadyOpenLine("c", "MMP", "C2", 4, 1e7)]})
    ld = loaded([], d, [])
    assert pages.InvoiceReady(repo, ld, ALL)._ready_at_start("2026-12") == 7e7
    assert pages.InvoiceReady(repo, ld, ALL, division="MMP")._ready_at_start("2026-12") == 5e7
    assert pages.InvoiceReady(repo, ld, ALL, customer="C2")._ready_at_start("2026-12") == 4e7
    assert pages.InvoiceReady(repo, ld, Scope(None, exclude_customers=frozenset({"C2"})))._ready_at_start("2026-12") == 3e7


def test_opening_is_taken_once_capped_at_open_qty_without_free_supply():
    d = date(2026, 12, 2)
    lines = [line("A", 10, 4, 9, d), line("B", 5, 5, 2, d), line("Z", 5, 5, 5, d, order_type="ZFD1"),
             line("N", 5, 5, None, d), line("D", 5, 0, 5, d, done=True)]
    repo = SqlitePlanningRepository(SqliteStore(":memory:"))
    assert repo.ready_open("bigquery", "2026-12") is None
    ld = loaded(lines, d, [])
    assert efficiency.capture_opening(repo, ld) is True
    got = {r.line_id: r.ready_qty for r in repo.ready_open("bigquery", "2026-12")}
    assert got == {"A/10/1": 4.0, "B/10/1": 2.0}
    assert efficiency.capture_opening(repo, ld) is False  # once per month
    # an empty opening is still recorded as taken
    assert efficiency.capture_opening(repo, loaded([line("N", 5, 5, 0, date(2027, 1, 1))], date(2027, 1, 1), [])) is True
    assert repo.ready_open("bigquery", "2027-01") == []


def test_frozen_plan_reports_the_new_rule(monkeypatch):
    from app import config
    from app.auth.container import set_container
    from app.planning import lines as plan_lines
    from tests.api_helpers import make_api
    from tests.test_planning_api import client_for, get
    monkeypatch.setattr(config, "EFFICIENCY_RULE", "invoice-ready")
    plan_lines.forget_seeding()
    try:
        a = make_api()
        a.add_user("boss@example.com", "management", "Bo Boss")
        boss = client_for(a, "boss@example.com", "management")
        page = get(boss, "frozen-plan").json()
        e = page["efficiency"]
        assert e["rule"] == "invoice-ready" and e["mode"] == "department" and "basis" not in e
        assert e["month"] == page["frozenOrders"]["month"]  # follows the month chosen on the page
        months = [m["month"] for m in page["frozenOrders"]["months"]]
        done = next(ym for ym in months if get(boss, "frozen-plan", frozenMonth=ym).json()["efficiency"]["frozen"])
        e = get(boss, "frozen-plan", frozenMonth=done).json()["efficiency"]
        assert e["month"] == done and e["rows"]
        for r in [*e["rows"], e["total"]]:
            assert {"frozenValue", "plannedValue", "invoiced", "actualValue", "efficiencyValue"} <= set(r)
        # the Frozen Target column is the whole frozen target: the same as the Frozen Target card (client, 3 Dec 2026)
        card = get(boss, "frozen-plan", frozenMonth=done).json()["cards"]["frozenTarget"]["value"]
        assert abs(e["total"]["frozenValue"] - card) < 1 and abs(sum(r["frozenValue"] for r in e["rows"]) - e["total"]["frozenValue"]) < 1
        one = get(boss, "frozen-plan", frozenMonth=done, division=e["rows"][0]["divisionId"]).json()["efficiency"]
        assert [r["divisionId"] for r in one["rows"]] == [e["rows"][0]["divisionId"]]
        xlsx = get(boss, "frozen-plan", format="xlsx", frozenMonth=done)
        assert xlsx.status_code == 200
    finally:
        set_container(None)
        plan_lines.forget_seeding()


def test_employee_card_uses_the_new_rule(monkeypatch):
    from app import config
    from app.auth.container import set_container
    from app.planning import lines as plan_lines
    from tests.api_helpers import make_api
    from tests.test_planning_api import client_for, get
    monkeypatch.setattr(config, "EFFICIENCY_RULE", "invoice-ready")
    plan_lines.forget_seeding()
    try:
        a = make_api()
        a.add_user("ana@example.com", "mmp-planner", "Ana Planner")
        ana = client_for(a, "ana@example.com", "mmp-planner")
        data = get(ana, "opening").json()
        card = data["cards"]["efficiency"]
        assert card["mode"] == "invoice-ready" and data["efficiencyMode"] == "invoice-ready"
        frozen_months = [e for e in data["efficiency"] if e["frozen"]]
        assert frozen_months and all("invoiceReady" in e for e in frozen_months)
    finally:
        set_container(None)
        plan_lines.forget_seeding()


def test_a_month_that_is_not_frozen_has_no_efficiency_rows():
    d = date(2026, 12, 20)
    repo = NS(freezes=lambda src: {}, baseline=lambda src, ym: [], ready_open=lambda src, ym: None)
    ld = loaded([], d, [])
    e = pages.efficiency_report_ir(repo, ld, ALL, None, None, "2026-12")
    assert e["frozen"] is False and e["rows"] == [] and e["heading"] == "Efficiency – Dec 26"


def test_sales_vs_plan_and_the_target_trend_on_the_frozen_page():
    """Sales Overview: invoiced vs the live plan, no plan before Nov 26; the invoiced vs frozen target trend moved to the
    Frozen Plan page (client, 3 Dec 2026)."""
    from app.auth.container import set_container
    from app.planning import lines as plan_lines
    from tests.api_helpers import make_api
    from tests.test_planning_api import client_for, get
    plan_lines.forget_seeding()
    try:
        a = make_api()
        a.add_user("boss@example.com", "management", "Bo Boss")
        boss = client_for(a, "boss@example.com", "management")
        d = get(boss, "sales-vs-plan").json()
        assert len(d["months"]) == 12 and d["planFrom"] == pages.PLAN_FROM_MONTH
        for m in d["months"]:
            assert (m["planned"] is None) == (m["month"] < pages.PLAN_FROM_MONTH)
        sp = get(boss, "sales-planning", month=d["months"][-1]["month"]).json()
        assert d["months"][-1]["planned"] == sp["total"]["value"]  # the Sales Planning table's total for that month
        assert get(boss, "sales-vs-plan", refresh="true").status_code == 200
        trend = get(boss, "frozen-plan").json()["salesTrend"]
        assert len(trend) == 12 and {"sales", "target", "frozen"} <= set(trend[0])
    finally:
        set_container(None)
        plan_lines.forget_seeding()


def test_the_chosen_month_drives_the_frozen_plan_page():
    """Frozen Plan (client, 3 Dec 2026): the month picked in the filter bar sets the cards, the trend's year, the orders
    and the efficiency; pending sales stops at that month."""
    from app.auth.container import set_container
    from app.planning import lines as plan_lines
    from tests.api_helpers import make_api
    from tests.test_planning_api import client_for, get
    plan_lines.forget_seeding()
    try:
        a = make_api()
        a.add_user("boss@example.com", "management", "Bo Boss")
        boss = client_for(a, "boss@example.com", "management")
        now = get(boss, "frozen-plan").json()
        months = [m["month"] for m in now["frozenOrders"]["months"]]
        older = months[-1]
        page = get(boss, "frozen-plan", frozenMonth=older).json()
        assert page["frozenOrders"]["month"] == older and page["cards"]["frozenTarget"]["month"] == older
        assert page["cards"]["pendingToDate"]["upto"] == older
        assert page["salesTrend"][0]["month"] <= older <= page["salesTrend"][-1]["month"]  # the chosen month's year
        assert page["cards"]["pendingToDate"]["value"] <= now["cards"]["pendingToDate"]["value"] or page["fy"] != now["fy"]
    finally:
        set_container(None)
        plan_lines.forget_seeding()
