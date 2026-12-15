"""Management layout v2 (change management-layout-v2-and-user-admin), on the simulated data (as of 24 Sep 2026)."""

import json

import pytest

from app.auth.container import set_container
from app.planning import lines as plan_lines
from app.planning.services import multi_arg
from tests.api_helpers import make_api
from tests.test_planning_api import client_for, get



@pytest.fixture(autouse=True)
def _old_efficiency_rule(monkeypatch):
    """These tests cover the rules before 2 Dec 2026 (still selectable with EFFICIENCY_RULE=v2)."""
    from app import config
    monkeypatch.setattr(config, "EFFICIENCY_RULE", "v2")

@pytest.fixture
def api():
    plan_lines.forget_seeding()
    a = make_api()
    a.add_user("boss@example.com", "management", "Bo Boss")
    yield a
    set_container(None)
    plan_lines.forget_seeding()


@pytest.fixture
def boss(api):
    return client_for(api, "boss@example.com", "management")


# ------------------------------------------------------------------------------------------- multi-value filters
def test_multi_arg_parses_repeated_and_comma_separated_values():
    assert multi_arg(None) is None and multi_arg("") is None and multi_arg([]) is None
    assert multi_arg("all") is None and multi_arg(["MMP", "all"]) is None
    assert multi_arg("MMP") == ("MMP",)
    assert multi_arg("MMP, IGS,MMP") == ("MMP", "IGS")
    assert multi_arg(["MMP", "IGS,FAB"]) == ("MMP", "IGS", "FAB")


def test_a_single_division_equals_the_old_output(boss):
    for path in ("overview", "delays/by-customer"):
        one = get(boss, path, division="GEARS").json()
        listed = boss.get(f"/api/planning/{path}", params=[("division", "GEARS")]).json()
        assert one == listed
        assert one["filters"]["division"] == "GEARS"


def test_two_divisions_give_the_union(boss):
    a = get(boss, "delays/by-customer", division="GEARS").json()
    b = get(boss, "delays/by-customer", division="MMP").json()
    both = get(boss, "delays/by-customer", division="GEARS,MMP").json()
    repeated = boss.get("/api/planning/delays/by-customer", params=[("division", "GEARS"), ("division", "MMP")]).json()
    assert both == repeated and both["filters"]["division"] == "GEARS,MMP"
    assert both["kpis"]["openDelays"] == a["kpis"]["openDelays"] + b["kpis"]["openDelays"]
    assert {r["divisionId"] for r in both["customers"]} <= {"GEARS", "MMP"}
    ov = {k: get(boss, "overview", division=k).json()["cards"]["totalPlan"]["value"] for k in ("GEARS", "MMP", "GEARS,MMP")}
    assert ov["GEARS,MMP"] == round(ov["GEARS"] + ov["MMP"], 2)


def test_two_customers_give_the_union(boss):
    rows = get(boss, "delays/by-customer").json()["customers"]
    ids = [r["customerId"] for r in rows[:2]]
    one = [get(boss, "delays/by-customer", customer=i).json()["kpis"]["openDelays"] for i in ids]
    both = get(boss, "delays/by-customer", customer=",".join(ids)).json()
    assert both["kpis"]["openDelays"] == sum(one) and {r["customerId"] for r in both["customers"]} == set(ids)


def test_open_and_late_together_keep_every_delay(boss):
    full = get(boss, "delays/by-customer").json()
    opened = get(boss, "delays/by-customer", status="open").json()
    late = get(boss, "delays/by-customer", status="late").json()
    both = get(boss, "delays/by-customer", status="open,late").json()
    assert both["filters"]["status"] == "open,late"
    assert both["kpis"]["openDelays"] == opened["kpis"]["openDelays"]
    assert both["kpis"]["dispatchedLate"] == late["kpis"]["dispatchedLate"]
    assert both["kpis"]["salesOrders"] <= full["kpis"]["salesOrders"]
    assert get(boss, "delays/by-customer", status="all").json() == full


@pytest.mark.parametrize("path, params, word", [
    ("overview", {"division": "NOPE"}, "NOPE"),
    ("overview", {"division": "GEARS,NOPE,ZED"}, "NOPE, ZED"),
    ("delays/by-customer", {"division": "NOPE"}, "NOPE"),
    ("delays/by-customer", {"status": "open,bogus"}, "status"),
])
def test_unknown_values_are_422_and_named(boss, path, params, word):
    r = get(boss, path, **params)
    assert r.status_code == 422 and word in str(r.json())


# ------------------------------------------------------------------------------------------- Sales Overview v2
def test_new_cards_follow_the_definitions(boss):
    ov = get(boss, "overview").json()
    c = ov["cards"]
    assert c["annualPlan"]["label"] == "1st April 2026 to 31st March 2027"
    assert (c["annualPlan"]["start"], c["annualPlan"]["end"]) == ("2026-04-01", "2027-03-31")
    assert c["annualPlan"]["value"] == ov["fyPlanTotal"] == c["totalPlan"]["value"]
    assert c["invoicedYtd"]["value"] == c["dispatchedYtd"]["value"] > 0
    # client, 27 Nov 2026: invoice pending = total annual sales plan - invoiced till date, for the whole year
    assert c["invoicePending"]["value"] == max(round(c["annualPlan"]["value"] - c["invoicedYtd"]["value"], 2), 0)
    assert not {"ready", "monthTarget", "pendingToDate", "quarterTarget"} & set(c)
    assert "frozenOrders" not in ov and "efficiency" not in ov  # on the Frozen Plan & Efficiency page
    fp = get(boss, "frozen-plan").json()
    pend, q = fp["cards"]["pendingToDate"], {x["label"]: x for x in ov["quarters"]}
    assert pend["target"] == round(q["Q1"]["plan"] + q["Q2"]["plan"], 2)  # Apr-Sep, all frozen in the simulated data
    to_date = [x for x in ov["salesTrend"] if x["month"] <= "2026-09"]
    assert pend["value"] == round(sum(max(x["target"] - x["sales"], 0) for x in to_date), 2)
    ft = fp["cards"]["frozenTarget"]
    assert ft["month"] == "2026-09" and ft["frozen"] and ft["value"] == fp["frozenOrders"]["total"]["value"] > 0


def test_ready_value_is_capped_by_the_open_quantity():
    from datetime import date
    from types import SimpleNamespace
    from app.planning import pages
    from app.planning.config import get as planning_config
    from app.planning.models import LineSource, LineState, build_line
    cfg, as_of = planning_config(), date(2026, 9, 24)

    def line(n, qty, open_qty, ready, price=10.0, dispatched=None, completed=False):
        s = LineSource(n, "10", "1", "C", "C", "MMP", "M", "P", qty, "ST", price, "INR", date(2026, 9, 28),
                       open_qty=open_qty, ready_qty=ready, completed=completed, dispatch_date=dispatched,
                       delay_from_customer_week=True)
        return build_line(s, LineState(), as_of, cfg)

    lines = [line("1", 100, 40, 90),        # ready 90 but only 40 open: counts 40 x 10 = 400
             line("2", 50, 50, 20),         # ready below open: 20 x 10 = 200
             line("3", 10, 10, None),       # no Ready Qty: nothing
             line("4", 10, 0, 10, dispatched=date(2026, 9, 1), completed=True)]  # finished: not open
    from app.planning.repository import BaselineLine
    loaded = SimpleNamespace(as_of=as_of)
    sales = SimpleNamespace(between=lambda a, b: 0.0)
    frozen = {"2026-09": [BaselineLine("x", "MMP", "C", 2026, 26, 700.0)]}  # September frozen at 700, nothing sold
    cards = pages._management_cards(loaded, lines, 2026, 1000.0, 900.0, 700.0, 0.0, None, frozen, sales)
    assert cards["ready"]["value"] == 600.0
    assert cards["pendingToDate"]["value"] == 700.0
    # the Ready bar is measured against the invoice pending: Total Annual Sales Plan (1000) - Invoiced Till Date (0)
    assert cards["ready"]["pending"] == 1000.0 and cards["ready"]["ratio"] == round(600 / 1000 * 100, 1)
    later = pages._management_cards(loaded, lines, 2026, 1000.0, 900.0, 700.0, 400.0, None, frozen, sales)
    assert later["ready"]["pending"] == 600.0 and later["ready"]["ratio"] == 100.0  # 600 ready of 600 pending
    assert pages._management_cards(loaded, [lines[2]], 2026, 1, 1, 0, 0, None, {}, sales)["ready"]["value"] is None


def test_rolling_plan_is_department_wise(boss):
    r = get(boss, "overview").json()["rolling"]
    assert all(x["kind"] == "department" for x in r["rows"]) and r["divisionCount"] == len(r["rows"])
    labels = {x["divisionId"]: x["label"] for x in r["rows"]}
    assert labels["GEARS"] == "Gears" or labels["GEARS"].startswith("Gears")
    assert all("customer" not in x for x in r["rows"])
    assert [x["divisionId"] for x in r["rows"]] == [d for d in ("MMP", "GEARS", "MPD", "IGS", "FAB", "FDR", "TRD", "BHT", "PNB", "UNC", "DAC")
                                                    if d in labels]
    assert abs(sum(x["total"] for x in r["rows"]) - r["grandTotal"]["total"]) < 0.5


def test_department_labels_have_no_controller_codes(boss):
    """Client, 15 Dec 2026: only the department name (MPD, IGS, FDR), without its SAP code (GB1, GB2, FR1)."""
    from app.planning.config import get as planning_config
    cfg, page = planning_config(), get(boss, "overview").json()
    rows = page["rolling"]["rows"]
    assert rows and all(x["label"] == cfg.division_label(x["divisionId"]) for x in rows)
    assert not any(code in json.dumps(page) for code in ("(GB1)", "(GB2)", "(FR1)"))


def _baseline_counts(division=None):
    """Planned and Ready (or dispatched) lines over the frozen months of FY 2026-27 up to September, straight from the store."""
    from app.planning import calendar as cal
    repo, loaded = plan_lines.repository(), plan_lines.load()
    by_id, planned, actual = loaded.by_id, {}, {}
    for ym in cal.months_of_fy(2026):
        if ym > "2026-09" or ym not in repo.freezes("simulated"):
            continue
        for b in repo.baseline("simulated", ym):
            planned[b.division] = planned.get(b.division, 0) + 1
            line = by_id.get(b.line_id)
            if line and (line.status in ("ready", "dispatched") or not line.open):  # SO Release Status Ready or beyond
                actual[b.division] = actual.get(b.division, 0) + 1
    return planned, actual


def test_efficiency_is_by_department_with_a_total(boss):
    e = get(boss, "frozen-plan").json()["efficiency"]
    planned, actual = _baseline_counts()
    assert e["mode"] == "department" and e["heading"] == "Total Efficiency Report"
    assert {r["divisionId"]: r["planned"] for r in e["rows"]} == planned
    assert {r["divisionId"]: r["actual"] for r in e["rows"]} == {d: actual.get(d, 0) for d in planned}
    for r in e["rows"]:
        assert r["efficiency"] == round(r["actual"] / r["planned"] * 100, 1) and r["plannedValue"] > 0
    t = e["total"]
    assert t["planned"] == sum(planned.values()) and t["actual"] == sum(actual.values())
    assert t["efficiency"] == round(t["actual"] / t["planned"] * 100, 1)


def test_efficiency_turns_month_wise_for_exactly_one_division(boss):
    e = get(boss, "frozen-plan", division="GEARS").json()["efficiency"]
    planned, actual = _baseline_counts()
    assert e["mode"] == "month" and e["heading"] == "Monthly efficiency — Gears" and e["division"] == "GEARS"
    assert [r["month"] for r in e["rows"]] == [f"2026-{m:02d}" for m in range(4, 13)] + ["2027-01", "2027-02", "2027-03"]
    states = {r["month"]: r["state"] for r in e["rows"]}
    assert all(states[m] in ("frozen", "not-frozen") for m in ("2026-04", "2026-09"))
    assert all(states[m] == "future" for m in ("2026-10", "2027-03"))
    assert all(r["planned"] is None and r["efficiency"] is None for r in e["rows"] if r["state"] != "frozen")
    frozen = [r for r in e["rows"] if r["state"] == "frozen"]
    assert sum(r["planned"] for r in frozen) == planned.get("GEARS", 0) == e["total"]["planned"]
    assert e["total"]["actual"] == actual.get("GEARS", 0)


def test_efficiency_stays_department_wise_for_two_divisions_and_follows_the_customer(boss):
    two = get(boss, "frozen-plan", division="GEARS,MMP").json()["efficiency"]
    assert two["mode"] == "department" and {r["divisionId"] for r in two["rows"]} <= {"GEARS", "MMP"}
    full = get(boss, "frozen-plan").json()["efficiency"]
    cust = get(boss, "delays/by-customer").json()["customers"][0]["customerId"]
    one = get(boss, "frozen-plan", customer=cust).json()["efficiency"]
    assert one["total"]["planned"] <= full["total"]["planned"]


def test_overview_excel_has_the_live_sheets_and_the_frozen_plan_its_own(boss):
    import io
    from openpyxl import load_workbook
    r = get(boss, "overview", division="GEARS", format="xlsx")
    assert r.status_code == 200 and "sales-overview" in r.headers["content-disposition"]
    wb = load_workbook(io.BytesIO(r.content))
    assert wb.sheetnames == ["Cards", "Sales trend", "Rolling plan (live)"]
    cards = {row[0]: row[1] for row in wb["Cards"].iter_rows(min_row=2, values_only=True)}
    ov = get(boss, "overview", division="GEARS").json()
    assert cards["Annual Sales Plan"] == ov["cards"]["annualPlan"]["value"]
    assert cards["Sales Pending"] == ov["cards"]["invoicePending"]["value"]
    assert cards["Carry Forward Plan"] == ov["cards"]["carryForward"]["value"]
    assert wb["Sales trend"]["B1"].value == "Sales (Invoiced) ₹" and wb["Sales trend"]["C1"].value == "Target (Frozen) ₹"
    rolling = [row[0] for row in wb["Rolling plan (live)"].iter_rows(min_row=2, values_only=True)]
    assert rolling[-1] == "Monthly total" and len(rolling) == 2  # one department, plus the total
    assert get(boss, "overview", format="pdf").status_code == 422

    r = get(boss, "frozen-plan", division="GEARS", format="xlsx")
    assert r.status_code == 200 and "frozen-plan" in r.headers["content-disposition"]
    wb = load_workbook(io.BytesIO(r.content))
    fo = get(boss, "frozen-plan", division="GEARS").json()["frozenOrders"]
    assert wb.sheetnames == ["Cards", "Efficiency", f"Frozen orders {fo['label']}"]
    assert wb["Efficiency"]["A1"].value == "Month"  # one division: month-wise
    sheet = wb[f"Frozen orders {fo['label']}"]
    assert sheet["A1"].value == "SO Number" and sheet["E1"].value == "Division"
    frozen = list(sheet.iter_rows(min_row=2, values_only=True))
    assert len(frozen) == fo["count"] + 1 and frozen[-1][0] == "Total" and frozen[-1][11] == fo["total"]["value"]
    assert {r[4] for r in frozen[:-1]} == {"Gears"}
    assert get(boss, "frozen-plan", format="pdf").status_code == 422


# --------------------------------------------------------------------------------- Delays by Customer v2
def _all_rows(boss, **params):
    rows, offset = [], 0
    while True:
        page = get(boss, "delays/lines", offset=offset, limit=100, **params).json()
        rows += page["rows"]
        offset += 100
        if offset >= page["total"]:
            return rows, page


def test_lines_have_the_fifteen_columns(boss):
    page = get(boss, "delays/lines").json()
    assert [c["label"] for c in page["columns"]] == [
        "SO Number", "Line Item", "Sch Line", "Customer", "Division", "Material Code", "Description", "Order Qty", "Open Qty",
        "Total Price", "Customer Delivery Date", "SO Release Status", "Planned Week", "Planned Month", "Delay Reason"]
    assert page["limit"] == 50 and page["offset"] == 0 and len(page["rows"]) == min(50, page["total"])
    row = page["rows"][0]
    assert set(row) >= {c["id"] for c in page["columns"]} and {"label", "tone"} <= set(row["releaseStatus"])


def test_sorting_covers_all_rows_not_just_one_page(boss):
    rows, page = _all_rows(boss, sort="totalPrice", dir="desc")
    assert page["total"] > 50  # more than one page, so the sort is checked across pages
    prices = [r["totalPrice"] for r in rows]
    assert prices == sorted(prices, reverse=True) and len(rows) == page["total"]
    first = get(boss, "delays/lines", sort="totalPrice", dir="desc", limit=1).json()["rows"][0]
    assert first["totalPrice"] == max(prices)  # the biggest value of every row leads, not of a page
    asc = get(boss, "delays/lines", sort="totalPrice", dir="asc").json()["rows"]
    assert [r["totalPrice"] for r in asc] == sorted(r["totalPrice"] for r in asc)


@pytest.mark.parametrize("column", ["soNumber", "lineItem", "schLine", "customer", "material", "description", "orderQty",
                                    "openQty", "totalPrice", "deliveryDate", "releaseStatus", "plannedWeek", "plannedMonth",
                                    "delayReason"])
def test_every_column_sorts_and_ties_keep_a_stable_order(boss, column):
    a, _ = _all_rows(boss, sort=column, dir="asc")
    d, _ = _all_rows(boss, sort=column, dir="desc")
    assert [r["lineId"] for r in a] == [r["lineId"] for r in _all_rows(boss, sort=column, dir="asc")[0]]
    assert sorted(r["lineId"] for r in a) == sorted(r["lineId"] for r in d)
    keys = [r[column] if column != "releaseStatus" else r[column]["label"] for r in a]
    if column in ("orderQty", "openQty", "totalPrice", "deliveryDate"):
        assert keys == sorted(keys)


def test_paging_offsets_join_up(boss):
    full = get(boss, "delays/lines", limit=100, sort="customer").json()
    first = get(boss, "delays/lines", limit=7, offset=0, sort="customer").json()["rows"]
    second = get(boss, "delays/lines", limit=7, offset=7, sort="customer").json()["rows"]
    assert [r["lineId"] for r in first + second] == [r["lineId"] for r in full["rows"][:14]]
    assert get(boss, "delays/lines", offset=full["total"]).json()["rows"] == []


@pytest.mark.parametrize("params", [{"sort": "nope"}, {"dir": "up"}, {"limit": 0}, {"limit": 101}, {"offset": -1},
                                    {"status": "bogus"}, {"week": "W99"}, {"format": "pdf"}, {"division": "NOPE"}])
def test_lines_bad_input_is_422(boss, params):
    assert get(boss, "delays/lines", **params).status_code == 422


def test_lines_status_filter(boss):
    all_rows, total_all = _all_rows(boss)
    opened, p_open = _all_rows(boss, status="open")
    late, p_late = _all_rows(boss, status="late")
    both, p_both = _all_rows(boss, status="open,late")
    assert p_open["total"] == get(boss, "delays/by-customer").json()["kpis"]["openDelays"]
    assert not {r["lineId"] for r in opened} & {r["lineId"] for r in late}
    assert p_both["total"] == p_open["total"] + p_late["total"] <= total_all["total"]
    assert {r["lineId"] for r in both} == {r["lineId"] for r in opened} | {r["lineId"] for r in late}


def test_lines_filters_division_customer_week_and_the_dash_for_no_reason(boss):
    rows, page = _all_rows(boss, division="GEARS")
    assert page["total"] < _all_rows(boss)[1]["total"] and rows
    cust = rows[0]["customerId"]
    assert {r["customerId"] for r in _all_rows(boss, division="GEARS", customer=cust)[0]} == {cust}
    reasons = {r["delayReason"] for r in _all_rows(boss)[0]}
    assert "—" in reasons and all(r for r in reasons)
    wk = get(boss, "delays/by-customer", week="W20").json()["filters"]["week"]
    assert _all_rows(boss, week=wk)[1]["total"] < _all_rows(boss)[1]["total"]


def test_lines_excel_and_the_page_export_have_every_row(boss):
    import io
    from openpyxl import load_workbook
    r = get(boss, "delays/lines", sort="customer", dir="desc", format="xlsx")
    wb = load_workbook(io.BytesIO(r.content))
    assert wb.sheetnames == ["Lines"]
    sheet = list(wb["Lines"].iter_rows(values_only=True))
    rows, page = _all_rows(boss, sort="customer", dir="desc")
    assert len(sheet) - 1 == page["total"] and sheet[0][0] == "SO Number" and sheet[1][3] == rows[0]["customer"]
    export = load_workbook(io.BytesIO(get(boss, "delays/by-customer", division="GEARS", format="xlsx").content))
    assert export.sheetnames[-1] == "Lines"
    assert export["Lines"].max_row - 1 == _all_rows(boss, division="GEARS")[1]["total"]


def test_stock_customer_is_left_out_of_oldest_open_delays_only(api, boss):
    from dataclasses import replace
    from datetime import date
    from app.planning import pages
    from app.planning.config import get as planning_config
    from app.planning.models import LineSource, LineState, build_line
    from app.planning.services import Filters, Scope
    loaded = plan_lines.load()
    cfg = loaded.cfg
    assert "0000010387" in cfg.stock_customers
    src = LineSource("9990001", "10", "1", "0000010387", "VULCAN STOCK", "MMP", "M-STOCK", "Stock item", 5, "ST", 1000.0,
                     "INR", date(2026, 4, 6), delay_from_customer_week=True)  # very late and open: would head the list
    stock = build_line(src, LineState(), loaded.as_of, cfg)
    assert stock.open_delay
    with_stock = replace(loaded, lines=[*loaded.lines, stock])
    scope = Scope(None)
    before = pages.customer_delays(loaded, scope, None, None, None)
    after = pages.customer_delays(with_stock, scope, None, None, None)
    assert [o["lineId"] for o in after["oldest"]] == [o["lineId"] for o in before["oldest"]]  # not in the list
    assert after["openDelayCount"] == before["openDelayCount"]
    assert after["kpis"]["openDelays"] == before["kpis"]["openDelays"] + 1  # but counted everywhere else
    assert any(r["customerId"] == "0000010387" for r in after["customers"])
    lines_page = pages.delay_lines(with_stock, scope, None, None, None, None, None, None, None, 0, 100)
    assert lines_page["total"] == pages.delay_lines(loaded, scope, None, None, None, None, None, None, None, 0, 100)["total"] + 1
    # the full open-delay list behind the drawer (/delays) can leave stock out on request
    f = Filters(status="open")
    g = Filters(status="open", exclude_customers=cfg.stock_customers)
    n_all = pages.delays(with_stock, scope, f, None, None, 1, 25)["total"]
    assert pages.delays(with_stock, scope, g, None, None, 1, 25)["total"] == n_all - 1


# ------------------------------------------------------------------------------------- Reports (PDF and email only)
def test_reports_keeps_the_pdf_and_email_fields_and_loses_the_management_ones(boss):
    d = get(boss, "reports").json()
    for key in ("month", "monthLabel", "filters", "rolling", "fixed", "cards", "weekly", "currency", "unavailableFields"):
        assert key in d
    assert set(d["cards"]) == {"totalValueQuarter", "dispatchedQuarter", "pendingPlan", "overdue"}
    assert set(d["rolling"]) == {"title", "rows", "total"}
    assert set(d["rolling"]["rows"][0]) == {"month", "label", "lines", "planValue", "dispatched"}
    assert set(d["filters"]) == {"customer", "from"}
    for gone in ("managementCards", "deadlines", "deadlinesNext30", "fyPerformance", "quarterlySummary"):
        assert gone not in d


def test_reports_has_no_download_format_or_management_parameters(boss):
    assert get(boss, "reports", format="xlsx").status_code == 422
    base = get(boss, "reports").json()
    ignored = get(boss, "reports", division="GEARS", window="next-3").json()  # old links: unknown parameters are ignored
    assert ignored["rolling"] == base["rolling"] and ignored["filters"] == base["filters"]


def test_the_pdf_report_text_is_built_from_the_same_fields(api):
    from app.planning import pages, report_pdf
    from app.planning.services import Scope
    loaded, repo = plan_lines.load(), plan_lines.repository()
    q = report_pdf.parse_query("reports", "month", {}, allow_no_screen=False)
    pdf = report_pdf.build_pdf(loaded, repo, Scope(None), q)
    assert pdf.data[:4] == b"%PDF" and pages.reports(loaded, repo, Scope(None), None, None, None)["cards"]


def test_management_portal_never_sees_the_stock_customer(api, boss):
    """Client, 26 Nov 2026: Vulcan's own stock orders are left out of every management figure and list."""
    from dataclasses import replace
    from datetime import date
    from types import SimpleNamespace
    from app.planning import pages
    from app.planning.models import LineSource, LineState, build_line
    from app.planning.services import Scope
    loaded = plan_lines.load()
    src = LineSource("9990002", "10", "1", "0000010387", "VULCAN STOCK", "MMP", "M-STOCK", "Stock item", 5, "ST", 1000.0,
                     "INR", date(2026, 4, 6), delay_from_customer_week=True)
    with_stock = replace(loaded, lines=[*loaded.lines, build_line(src, LineState(), loaded.as_of, loaded.cfg)])

    def persona(*views):
        return SimpleNamespace(scope={}, capabilities=(), name="X", views=tuple(SimpleNamespace(id=v) for v in views))

    mgmt = Scope.of(persona("plan-overview", "customer-delays", "settings"))
    planner = Scope.of(persona("opening-sheet", "sales-plan", "delays"))
    assert "0000010387" in mgmt.exclude_customers and not planner.exclude_customers
    for scope, extra in ((mgmt, 0), (planner, 1)):
        base = pages.delay_lines(loaded, scope, None, None, None, None, None, None, None, 0, 100)["total"]
        assert pages.delay_lines(with_stock, scope, None, None, None, None, None, None, None, 0, 100)["total"] == base + extra
        k0 = pages.customer_delays(loaded, scope, None, None, None)["kpis"]["openDelays"]
        page = pages.customer_delays(with_stock, scope, None, None, None)
        assert page["kpis"]["openDelays"] == k0 + extra
        assert any(r["customerId"] == "0000010387" for r in page["customers"]) == bool(extra)


def test_lines_show_the_division_label(boss):
    rows = get(boss, "delays/lines", limit=100).json()["rows"]
    assert rows and all(r["division"] for r in rows)
    asc = [r["division"] for r in get(boss, "delays/lines", sort="division", limit=100).json()["rows"]]
    assert asc  # sortable without error


def test_unfrozen_months_count_as_a_zero_target_on_the_management_cards():
    """Client, 26 Nov 2026: pending = frozen target - sales; a month without a freeze has a target of 0."""
    from datetime import date
    from types import SimpleNamespace
    from app.planning import pages
    loaded = SimpleNamespace(as_of=date(2026, 11, 26))
    sales = SimpleNamespace(between=lambda a, b: 5_00_000.0)
    cards = pages._management_cards(loaded, [], 2026, 1.0, 1.0, 9_99_99_999.0, 50_00_000.0, None, {}, sales)
    assert cards["pendingToDate"]["value"] == 0 and cards["pendingToDate"]["target"] == 0
    mt = cards["monthTarget"]
    assert mt["month"] == "2026-11" and mt["value"] == 0 and mt["stillOpen"] == 0 and mt["frozen"] is False


# ------------------------------------------------------------------ client feedback, Nov 2026: value efficiency, trend table
def test_cards_are_named_for_the_client_order(boss):
    assert {"annualPlan", "invoicedYtd", "invoicePending"} <= set(get(boss, "overview").json()["cards"])
    assert set(get(boss, "frozen-plan").json()["cards"]) == {"frozenTarget", "pendingToDate"}


def test_efficiency_by_value_is_actual_over_planned_value(boss):
    e = get(boss, "frozen-plan").json()["efficiency"]
    assert e["rows"]
    for r in e["rows"]:
        assert r["efficiencyValue"] == round(r["actualValue"] / r["plannedValue"] * 100, 1)
    t = e["total"]
    assert t["efficiencyValue"] == round(t["actualValue"] / t["plannedValue"] * 100, 1)
    month = get(boss, "frozen-plan", division="GEARS").json()["efficiency"]
    assert all(r["efficiencyValue"] is None for r in month["rows"] if r["state"] != "frozen")


def test_frozen_orders_list_the_current_months_frozen_lines(boss):
    """Client, 27 Nov 2026: management sees the frozen orders with the planner's columns, all divisions together."""
    page = get(boss, "frozen-plan").json()
    fo, card = page["frozenOrders"], page["cards"]["frozenTarget"]
    assert fo["month"] == page["asOf"][:7] and fo["frozen"]  # simulated data is frozen up to the current month
    assert fo["rows"] and fo["count"] == len(fo["rows"])
    assert round(fo["total"]["value"], 2) == round(card["value"], 2)  # the table adds up to the Frozen Target card
    assert len({r["division"] for r in fo["rows"]}) > 1  # every division together
    r = fo["rows"][0]
    assert {"salesOrder", "item", "scheduleLine", "customerName", "divisionLabel", "material", "product", "statusLabel", "qty",
            "openQty", "frozenValue", "customerDeliveryDate", "plannedWeekDisplay", "plannedMonth", "remarks"} <= set(r)
    assert all(x["plannedMonth"] == fo["month"] for x in fo["rows"])
    dates = [x["customerDeliveryDate"] for x in fo["rows"]]
    assert dates == sorted(dates)


def test_frozen_orders_follow_the_division_filter_and_month(boss):
    full = get(boss, "frozen-plan").json()["frozenOrders"]
    one = get(boss, "frozen-plan", division="GEARS").json()["frozenOrders"]
    assert one["rows"] and {r["division"] for r in one["rows"]} == {"GEARS"}
    assert [r["lineId"] for r in one["rows"]] == [r["lineId"] for r in full["rows"] if r["division"] == "GEARS"]
    other = next(m["month"] for m in full["months"] if m["month"] != full["month"])
    prev = get(boss, "frozen-plan", frozenMonth=other).json()["frozenOrders"]
    assert prev["month"] == other and all(r["plannedMonth"] == other for r in prev["rows"])
    assert get(boss, "frozen-plan", frozenMonth="1999-01").json()["frozenOrders"]["month"] == full["month"]  # unknown: current


def test_an_unfrozen_month_has_no_frozen_orders(boss, monkeypatch):
    from app.planning import pages
    monkeypatch.setattr(pages, "filtered_baseline", lambda *a, **k: None)
    fo = get(boss, "frozen-plan").json()["frozenOrders"]
    assert fo["frozen"] is False and fo["rows"] == [] and fo["total"]["value"] == 0
