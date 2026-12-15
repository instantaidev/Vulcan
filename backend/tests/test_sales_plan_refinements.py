"""Change management-sales-plan-refinements (client meeting 1 Dec 2026)."""

from types import SimpleNamespace as NS

import pytest

from app.auth.container import set_container
from app.planning import lines as plan_lines
from app.planning import pages
from tests.api_helpers import make_api
from tests.test_planning_api import client_for, get, patch


@pytest.fixture
def api():
    plan_lines.forget_seeding()
    a = make_api()
    a.add_user("boss@example.com", "management", "Bo Boss")
    a.add_user("ana@example.com", "mmp-planner", "Ana Planner")
    yield a
    set_container(None)
    plan_lines.forget_seeding()


@pytest.fixture
def boss(api):
    return client_for(api, "boss@example.com", "management")


def _line(fy, value, dispatched=False, not_planned=False):
    return NS(planned_fin_year=fy, pending_value=value, dispatched=dispatched, not_planned=not_planned)


# ------------------------------------------------------------------------------------------------ cards
def test_carry_forward_adds_open_value_due_after_this_fy():
    lines = [_line(2027, 1e7), _line(2027, 2e7), _line(2027, 5e6, dispatched=True), _line(2027, 4e6, not_planned=True),
             _line(2028, 1e6), _line(2026, 9e7), _line(2026, 3e6, not_planned=True)]
    cf = pages.carry_forward(lines, 2026)  # next FY onwards + every unplanned line (client, 1 Dec 2026)
    assert cf == {"value": 3.8e7, "count": 5, "fy": 2027, "label": "FY 2027-28 onwards"}


def test_sales_pending_and_carry_forward_add_up_to_the_total_open_orders(boss):
    from app.planning import calendar as cal
    loaded = plan_lines.load()
    stock = set(loaded.cfg.stock_customers)
    open_total = round(sum(l.pending_value for l in loaded.lines if not l.dispatched and l.customer_id not in stock), 2)
    c = get(boss, "overview").json()["cards"]
    assert c["invoicePending"]["value"] + c["carryForward"]["value"] == pytest.approx(open_total, abs=1)
    assert c["annualPlan"]["value"] == pytest.approx(c["invoicedYtd"]["value"] + c["invoicePending"]["value"], abs=1)
    # overdue planned lines are in Sales Pending; lines with no planned week are in the Carry Forward Plan
    fy = cal.fy_of(loaded.as_of)
    this_fy = sum(l.pending_value for l in loaded.lines
                  if not l.dispatched and not l.not_planned and l.customer_id not in stock and l.planned_fin_year <= fy)
    assert c["invoicePending"]["value"] == pytest.approx(this_fy, abs=1)


def test_four_cards_follow_division_and_customer(boss):
    keys = ("annualPlan", "invoicedYtd", "invoicePending", "carryForward")
    full = get(boss, "overview").json()["cards"]
    assert all(k in full for k in keys)
    by_div = [get(boss, "overview", division=d).json()["cards"] for d in ("GEARS", "MMP")]
    both = get(boss, "overview", division="GEARS,MMP").json()["cards"]
    for k in ("annualPlan", "invoicedYtd", "carryForward"):
        assert both[k]["value"] == pytest.approx(by_div[0][k]["value"] + by_div[1][k]["value"], abs=0.05)
    assert both["carryForward"]["count"] == by_div[0]["carryForward"]["count"] + by_div[1]["carryForward"]["count"]


# ------------------------------------------------------------------------------------------------ sales planning
def test_months_label():
    assert pages.months_label(["2026-12"]) == "December 2026"
    assert pages.months_label(["2026-12", "2027-01", "2027-02"]) == "Dec 2026 – Feb 2027"
    assert pages.months_label(["2026-12", "2027-02"]) == "Dec 2026, Feb 2027"


def test_sales_planning_defaults_to_the_current_month(boss):
    sp = get(boss, "sales-planning").json()
    assert sp["months"] == ["2026-09"] and sp["label"] == "September 2026"
    assert "ready" not in sp["total"]


def test_sales_planning_takes_several_months(boss):
    from app.planning import lines as pl
    one = [get(boss, "sales-planning", month=ym).json() for ym in ("2026-09", "2026-10", "2026-11")]
    three = get(boss, "sales-planning", month="2026-09,2026-10,2026-11").json()
    repeated = boss.get("/api/planning/sales-planning", params=[("month", "2026-11"), ("month", "2026-09"), ("month", "2026-10")]).json()
    assert three["rows"] == repeated["rows"] and three["months"] == ["2026-09", "2026-10", "2026-11"]
    assert three["label"] == "Sep 2026 – Nov 2026"
    assert three["count"] == sum(x["count"] for x in one)
    assert {r["lineId"] for r in three["rows"]} == {r["lineId"] for x in one for r in x["rows"]}
    assert get(boss, "sales-planning", month=",".join(f"2026-{m:02d}" for m in range(1, 13)) + ",2027-01,2027-02,2027-03,2027-04,"
               "2027-05,2027-06,2027-07,2027-08,2027-09,2027-10,2027-11,2027-12,2028-01").status_code == 422
    assert get(boss, "sales-planning", month="2026-09,nope").status_code == 422


def test_month_options_are_months_with_planned_lines(boss):
    from app.planning import calendar as cal
    loaded = plan_lines.load()
    fy = cal.fy_of(loaded.as_of)
    span = set(cal.months_of_fy(fy)) | set(cal.months_of_fy(fy + 1))
    with_lines = {l.planned_month for l in loaded.lines if not l.not_planned and l.planned_month in span}
    sp = get(boss, "sales-planning").json()
    offered = [o["month"] for o in sp["monthOptions"]]
    assert offered[-1] == "none"  # then "Not planned yet" (client, 5 Dec 2026)
    offered = offered[:-1]
    assert set(offered) == with_lines | {"2026-09"} and offered == sorted(offered)
    # months after March of the current FY are offered when they hold lines (next FY)
    assert all(ym in span for ym in offered)


def test_sold_and_pending_add_up_to_the_selection(boss):
    sp = get(boss, "sales-planning", month="2026-09,2026-10").json()
    t = sp["total"]
    assert t["sold"] == pytest.approx(sum(r["soldValue"] for r in sp["rows"]), abs=0.05)
    assert t["pending"] == pytest.approx(sum(r["pendingValue"] for r in sp["rows"]), abs=0.05)
    for r in sp["rows"]:
        assert r["soldValue"] + r["pendingValue"] == pytest.approx(r["value"], abs=0.05) or r["pendingValue"] < r["value"]
    dispatched = [r for r in sp["rows"] if r["status"] == "dispatched"]
    assert all(r["pendingValue"] == 0 and r["soldValue"] == r["value"] for r in dispatched)


# ------------------------------------------------------------------------------------------------ rolling + trend
def test_rolling_plan_adds_only_open_value(boss):
    from app.planning import calendar as cal
    loaded = plan_lines.load()
    start = cal.month_of(loaded.as_of)
    window = [cal.add_months(start, i) for i in range(3)]
    r = get(boss, "rolling").json()
    expected = [round(sum(l.pending_value for l in loaded.lines
                          if l.planned_month == ym and not l.not_planned and not l.dispatched), 2) for ym in window]
    assert r["grandTotal"]["months"] == pytest.approx(expected, abs=0.1)


def test_rolling_counts_a_partly_invoiced_line_at_its_open_value():
    from app.planning.pages import _rolling
    from app.planning.services import Scope
    loaded = plan_lines.load()
    div = loaded.lines[0].division
    common = dict(planned_month="2027-01", not_planned=False, division=div, customer_name="X", customer_id="X")
    part = NS(**common, dispatched=False, pending_value=6e5, value=1e6)    # 10 units at 1 L, 4 invoiced
    done = NS(**common, dispatched=True, pending_value=0.0, value=2e6)     # fully invoiced: drops out
    out = _rolling(None, loaded, Scope(None), div, None, ["2027-01"], [part, done], group="department", live=True)
    assert out["grandTotal"]["months"] == [6e5]


def test_management_trend_covers_the_financial_year(boss):
    t = get(boss, "overview").json()["salesTrend"]
    assert [x["label"] for x in t] == ["Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec", "Jan", "Feb", "Mar"]
    assert all(x["sales"] is None for x in t if x["month"] > "2026-09")
    assert all(x["sales"] is not None for x in t if x["month"] <= "2026-09")


# ------------------------------------------------------------------------------------------------ status labels
@pytest.mark.parametrize("code,label", [("CRTD", "MARKETING PENDING"), ("MKT", "DESIGN PENDING"), ("RM", "RM RELEASED"),
                                        ("DGN", "PROCESS PENDING"), ("PRC", "PRODUCTION PENDING")])
def test_sap_release_codes_show_the_client_labels(code, label):
    from app.planning.config import get as planning_config
    cfg = planning_config()
    assert cfg.status(cfg.sap_release_status_map[code]).label == label


def test_a_planner_cannot_pick_an_old_status_but_it_still_loads(api):
    ana = client_for(api, "ana@example.com")
    line = next(i for i in get(ana, "lines", pageSize=100).json()["items"] if not i["locked"] and not i["dispatched"])
    r = patch(ana, line["lineId"], expectedVersion=line["version"], status="design")
    assert r.status_code == 422 and "design-pending" in r.text and "'design'" in r.text
    ok = patch(ana, line["lineId"], expectedVersion=line["version"], status="design-pending")
    assert ok.status_code == 200, ok.text


# ------------------------------------------------------------------------------------------------ manual refresh
# Refresh from SAP: see tests/test_data_refresh_vm.py (the VM + Pub/Sub design, 9 Dec 2026)
