"""Management portal endpoints (change management-portal-redesign), on the simulated data (as of 24 Sep 2026)."""

import pytest

from app.auth.container import set_container
from app.planning import lines as plan_lines
from tests.api_helpers import make_api
from tests.test_planning_api import client_for, get

CR = 10_000_000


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


# ------------------------------------------------------------------------------------------- Sales Overview
def test_overview_old_fields_still_there_and_the_removed_ones_are_gone(boss):
    ov = get(boss, "overview").json()
    c = ov["cards"]
    assert c["totalPlan"]["changePercent"] is None or isinstance(c["totalPlan"]["changePercent"], float)
    assert c["pendingAnnual"]["value"] > 0 and 0 <= c["dispatchedYtd"]["progress"] <= 100
    assert all(len(v) == 6 for v in ov["sparklines"].values())
    assert "quarterTarget" not in c and "deadlinesNext2Weeks" not in c and "topCustomers" not in ov


def test_overview_year_row_and_started_flags(boss):
    ov = get(boss, "overview").json()
    year = ov["quarters"][-1]
    assert year["label"] == "Year" and year["plan"] == round(sum(x["plan"] for x in ov["quarters"][:4]), 2)
    assert [x["started"] for x in ov["quarters"][:4]] == [True, True, False, False]


def test_sales_trend_covers_the_financial_year(boss):
    # client, 1 Dec 2026: the management trend shows April to March, whatever the quarter
    fy = ["Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec", "Jan", "Feb", "Mar"]
    assert [m["label"] for m in get(boss, "overview").json()["salesTrend"]] == fy
    q1 = get(boss, "overview", quarter=1).json()
    assert [m["label"] for m in q1["salesTrend"]] == fy and q1["quarter"] == 1
    assert get(boss, "overview", quarter=5).status_code == 422


def test_quarter_options_and_division_count(boss):
    ov = get(boss, "overview").json()
    assert any(o["current"] and o["quarter"] == 2 for o in ov["quarterOptions"])
    assert ov["quarterOptions"][0]["label"].startswith("Q4 FY")
    assert ov["rolling"]["divisionCount"] == len(ov["rolling"]["rows"])


def test_division_and_customer_narrow_every_overview_field(boss):
    full, one = get(boss, "overview").json(), get(boss, "overview", division="GEARS").json()
    assert one["cards"]["pendingAnnual"]["value"] < full["cards"]["pendingAnnual"]["value"]
    assert one["cards"]["annualPlan"]["value"] < full["cards"]["annualPlan"]["value"]
    assert [r["divisionId"] for r in one["rolling"]["rows"]] == ["GEARS"]
    assert sum(m["target"] or 0 for m in one["salesTrend"]) < sum(m["target"] or 0 for m in full["salesTrend"])


# --------------------------------------------------------------------------------------- Delays by Customer
def test_delays_by_customer_defaults_and_new_fields(boss):
    d = get(boss, "delays/by-customer").json()
    assert d["filters"]["range"] == "fy" and d["filters"]["status"] == "all"
    assert d["range"]["start"] == "2026-04-01" and d["range"]["end"] == "2026-09-30"
    k = d["kpiChanges"]
    assert k["totalDelays"]["value"] == d["kpis"]["openDelays"] and k["totalDelays"]["against"] == "last week"
    assert list(k) == ["totalDelays"] and "customerShares" not in d  # the client dropped the other cards and the customer graph
    assert len(d["oldest"]) == d["openDelayCount"] == d["kpis"]["openDelays"]  # every open delay (client, 3 Dec 2026)
    for b in d["divisionBuckets"]:
        assert sum(b["segments"].values()) == b["total"]
    assert d["weekOptions"][0] == {"id": "all", "label": "All weeks"} and d["weekOptions"][1]["id"] == "W39"
    assert len(d["delayListByCustomer"]) <= 5 and "_open" not in d


def test_delays_status_filters_and_the_removed_range(boss):
    full = get(boss, "delays/by-customer").json()
    opened = get(boss, "delays/by-customer", status="open").json()
    assert opened["kpis"]["dispatchedLate"] == 0 and opened["kpis"]["openDelays"] == full["kpis"]["openDelays"]
    assert all(r["lateDispatches"] == 0 for r in opened["customers"])
    late = get(boss, "delays/by-customer", status="late").json()
    assert late["kpis"]["openDelays"] == 0 and late["oldest"] == []
    # the date range is gone: an old link's `range` is ignored and the page always covers the financial year
    assert get(boss, "delays/by-customer", range="last-30-days").json() == full
    assert get(boss, "delays/by-customer", range="x").json() == full
    assert full["kpiChanges"]["totalDelays"]["comparedWith"] == "2026-09-17"  # a week before the as-of date
    for bad in ({"status": "x"}, {"week": "W99"}, {"format": "pdf"}):
        assert get(boss, "delays/by-customer", **bad).status_code == 422


def test_delay_list_by_customer_week_filter(boss):
    all_weeks = get(boss, "delays/by-customer").json()["delayListByCustomer"]
    w = get(boss, "delays/by-customer", week="W20").json()
    assert w["filters"]["week"] == "W20"
    assert sum(r["count"] for r in w["delayListByCustomer"]) <= sum(r["count"] for r in all_weeks)


def test_open_delays_as_of_a_week_ago():
    from datetime import date
    from app.planning import metrics as m
    from app.planning.config import get as planning_config
    from app.planning.models import LineSource, LineState, build_line
    cfg = planning_config()
    s = LineSource("1", "10", "1", "C", "C", "MMP", "M", "P", 1, "ST", 1.0, "INR", date(2026, 9, 1),
                   dispatch_date=date(2026, 9, 20), completed=True, delay_from_customer_week=True)
    line = build_line(s, LineState(), date(2026, 9, 24), cfg)
    assert not line.open_delay  # completed now
    assert m.open_delay_on(line, date(2026, 9, 17), cfg.grace_weeks)  # 16 days late and still open then
    assert not m.open_delay_on(line, date(2026, 9, 7), cfg.grace_weeks)  # 6 days late: within the grace


def test_delays_by_customer_excel_follows_the_filters(boss):
    import io
    from openpyxl import load_workbook
    r = get(boss, "delays/by-customer", division="GEARS", format="xlsx")
    assert r.status_code == 200 and "delays-by-customer-fy.xlsx" in r.headers["content-disposition"]
    wb = load_workbook(io.BytesIO(r.content))
    assert wb.sheetnames == ["Customers", "Open delays", "Reasons", "Lines"]
    assert {row[0] for row in wb["Customers"].iter_rows(min_row=2, values_only=True)} <= {"Gears"}
    page = get(boss, "delays/by-customer", division="GEARS").json()
    assert wb["Open delays"].max_row - 1 == page["openDelayCount"]



# --------------------------------------------------------------------------------------------------- search
def test_search_finds_customers_and_lines_in_scope(api, boss):
    r = get(boss, "search", q="SO-2023").json()
    assert r["lines"] and all(l["soLine"].startswith("SO-2023") for l in r["lines"]) and len(r["lines"]) <= 8
    name = get(boss, "context").json()["customers"][0]["name"]
    found = get(boss, "search", q=name[:4]).json()["customers"]
    assert any(c["name"] == name for c in found) and len(found) <= 8
    ana = client_for(api, "ana@example.com")
    mine = get(ana, "search", q="SO").json()
    assert mine["lines"] and {l["division"] for l in mine["lines"]} == {"MMP"}
    assert {c["division"] for c in get(ana, "search", q="Ltd").json()["customers"]} <= {"MMP"}


def test_search_limits_and_plain_text(boss):
    assert get(boss, "search", q="S").status_code == 422
    assert get(boss, "search", q="x" * 51).status_code == 422
    assert get(boss, "search").status_code == 422
    r = get(boss, "search", q="' OR 1=1 --").json()
    assert r == {"q": "' OR 1=1 --", "customers": [], "lines": []}
    assert get(boss, "search", q=".*").json()["lines"] == []
