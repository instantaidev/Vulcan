import csv
import io

import pytest
from fastapi.testclient import TestClient

from app import config, sap_client
from app.auth.container import set_container
from app.planning import cli as plan_cli
from app.planning import lines as plan_lines
from app.planning import sap_source
from main import app
from tests.api_helpers import HEADERS, PASSWORD, make_api
from tests.test_planning_sap_source import ITEMS

CR = 10_000_000


@pytest.fixture
def api():
    plan_lines.forget_seeding()
    a = make_api()
    a.add_user("ana@example.com", "mmp-planner", "Ana Planner")
    a.add_user("gus@example.com", "gears-planner", "Gus Planner")
    a.add_user("head@example.com", "department-admin", "Head Person")
    a.add_user("admin@example.com", "department-admin", "Ada Admin", is_admin=True)
    a.add_user("fin@example.com", "finance-controller", "Fin Controller")
    yield a
    set_container(None)
    plan_lines.forget_seeding()


def client_for(api, email, as_="employee", source=None):
    c = TestClient(app)
    body = {"email": email, "password": PASSWORD, "loginAs": as_}
    if source:
        body["dataSource"] = source
    r = c.post("/api/auth/login", json=body, headers=HEADERS)
    assert r.status_code == 200, r.text
    return c


def get(c, path, **params):
    return c.get(f"/api/planning/{path}", params=params)


def patch(c, line_id, **body):
    return c.patch(f"/api/planning/lines/{line_id}", json=body, headers=HEADERS)


@pytest.fixture
def ana(api):
    return client_for(api, "ana@example.com")


@pytest.fixture
def head(api):
    return client_for(api, "head@example.com", "management")


# --------------------------------------------------------------------------------------------- auth, scope
def test_endpoints_need_a_session(api):
    c = TestClient(app)
    for path in ("context", "overview", "lines", "delays", "delays/by-customer", "reports"):
        assert c.get(f"/api/planning/{path}").status_code == 401, path


def test_context_shape_and_scope(api, ana, head):
    ctx = get(ana, "context").json()
    assert ctx["source"] == "simulated" and ctx["asOf"] == "2026-09-24" and ctx["asOfPinned"] is True
    assert ctx["currentWeek"] == {"fy": 2026, "year": 2026, "week": 39, "label": "W39", "start": "2026-09-21", "end": "2026-09-27",
                                  "range": "21 Sep — 27 Sep"}  # ISO week, Monday to Sunday
    assert ctx["currentFy"] == 2026 and [f["label"] for f in ctx["fyList"]] == ["FY 26-27", "FY 25-26"]
    assert ctx["frozenThrough"] == "2026-09" and ctx["frozenThroughLabel"] == "Sep 26 and earlier frozen"
    assert [d["id"] for d in ctx["divisions"]] == ["MMP"] and all(c["division"] == "MMP" for c in ctx["customers"])
    assert ctx["capabilities"] == ["plan-edit", "delay-edit", "email-reports"]
    assert {"planned", "dispatched"} <= {s["id"] for s in ctx["statuses"]} and ctx["reasons"] and ctx["graceWeeks"] == 1.0
    months = {m["month"]: m["frozen"] for m in ctx["months"]["2026"]}
    assert months["2026-09"] is True and months["2026-10"] is False and len(months) == 12
    assert ctx["notifications"]["openDelaysWithoutReason"] >= 1 and ctx["dispatchTag"] == "SL10"
    wide = get(head, "context").json()
    assert {d["id"] for d in wide["divisions"]} == {"MMP", "GEARS"} and wide["capabilities"] == ["all-departments", "email-reports"]


def test_division_scope_and_filters_cannot_widen(api, ana):
    items = get(ana, "lines", pageSize=100).json()["items"]
    assert items and {i["division"] for i in items} == {"MMP"}
    assert get(ana, "lines", division="GEARS").json()["total"] == 0
    assert get(ana, "delays", division="GEARS").json()["total"] == 0
    assert get(ana, "delays/by-customer", division="GEARS").json()["customers"] == []
    over = get(ana, "overview", division="GEARS").json()
    assert over["cards"]["totalPlan"]["value"] == 0
    assert all(c["divisionId"] == "MMP" for c in get(ana, "delays/by-customer").json()["customers"])


def test_personal_scope_replaces_the_default(api):
    api.add_user("two@example.com", "department-admin", "Two Div", scope={"divisions": ["GEARS"]})
    c = client_for(api, "two@example.com", "management")
    assert {i["division"] for i in get(c, "lines", pageSize=100).json()["items"]} == {"GEARS"}


def test_other_personas_cannot_use_planning(api):
    fin = client_for(api, "fin@example.com", "management")
    for path in ("context", "lines", "overview", "delays", "reports"):
        r = get(fin, path)
        assert r.status_code == 403 and r.json()["detail"] == "Finance Controller has no planning pages.", path
    assert fin.post("/api/query/sales-plan", json={}, headers=HEADERS).status_code == 403


# ------------------------------------------------------------------------------------------- lines list
def test_lines_shape_summary_and_paging(api, ana):
    r = get(ana, "lines", month="2026-10").json()
    assert {"source", "asOf", "items", "page", "pageSize", "total", "summary", "unavailableFields"} <= set(r)
    first = r["items"][0]
    assert first["lineId"] == "45000982/010/1" and first["value"] == 2_250_000 and first["status"] == "in-production"
    assert {"plannedWeek", "plannedWeekLabel", "locked", "overdue", "version", "designNo", "repeat"} <= set(first)
    assert r["summary"]["lines"] == r["total"] and r["pageSize"] == 25 and len(r["items"]) == 25
    p2 = get(ana, "lines", month="2026-10", page=2).json()
    assert p2["items"][0]["lineId"] != first["lineId"] and p2["page"] == 2
    searched = get(ana, "lines", month="2026-10", q="DSN-2490").json()
    assert searched["total"] >= 2 and all("DSN-2490" in i["designNo"] for i in searched["items"])
    only_over = get(ana, "lines", overdue="true").json()
    assert only_over["total"] > 0 and all(i["overdue"] for i in only_over["items"])
    assert only_over["summary"]["overdue"] == only_over["total"]


def test_bad_parameters_are_readable_422(api, ana):
    r = get(ana, "lines", pageSize=1000)
    assert r.status_code == 422 and r.json()["detail"] == "pageSize must be 25, 50 or 100"
    assert get(ana, "lines", month="October").json()["detail"] == "month must look like 2026-10"
    assert get(ana, "lines", sort="nope:asc").status_code == 422
    assert get(ana, "delays", pageSize=7).status_code == 422
    assert get(ana, "delays", status="maybe").status_code == 422
    assert get(ana, "lines", format="xml").status_code == 422
    assert get(ana, "reports", month="x").status_code == 422


def test_csv_exports(api, ana):
    r = get(ana, "lines", month="2026-10", format="csv")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert 'filename="sales-plan-2026-10.csv"' in r.headers["content-disposition"]
    rows = list(csv.reader(io.StringIO(r.text)))
    total = get(ana, "lines", month="2026-10").json()["total"]
    assert rows[0][:3] == ["Sales order", "Line", "Customer"] and len(rows) == total + 1
    assert "45000982" in r.text
    d = get(ana, "delays", format="csv")
    assert d.status_code == 200 and "delays-" in d.headers["content-disposition"]
    assert get(ana, "lines", format="csv").headers["content-disposition"].endswith('sales-plan-all.csv"')


# ------------------------------------------------------------------------------------------------ overview
def test_overview_anchors_for_all_divisions(api, head):
    ov = get(head, "overview", fy=2026).json()
    q = {x["label"]: x for x in ov["quarters"]}
    assert [round(q[k]["plan"] / CR, 2) for k in ("Q1", "Q2", "Q3", "Q4")] == [10.80, 15.16, 12.25, 7.73]
    assert round(q["Q1"]["dispatched"] / CR, 2) == 10.79 and round(q["Q2"]["dispatched"] / CR, 2) == 10.98
    assert round(q["Q1"]["efficiency"]) == 99 and round(q["Q2"]["efficiency"]) == 73 and q["Q3"]["efficiency"] == 0
    cards = ov["cards"]
    assert ov["quarter"] == 2 and "quarterTarget" not in cards  # the page no longer shows the quarter card
    assert round(q["Q2"]["plan"] / CR, 2) == 15.16 and round(q["Q2"]["dispatched"] / CR, 2) == 10.98
    assert round(q["Q2"]["dispatched"] / q["Q2"]["plan"] * 100, 1) == 72.4
    # Ankit, 1 Dec 2026: the annual plan is the invoiced sales so far + the open planned value from this month to March
    assert round(cards["totalPlan"]["value"] / CR, 2) == 46.77 and cards["totalPlan"]["label"] == "Fiscal Year 2026-2027"
    assert round(cards["dispatchedYtd"]["value"] / CR, 2) == 21.77 and cards["dispatchedYtd"]["yoyPercent"] == 12.4
    assert cards["deadlinesRisk"]["count"] > 0 and ov["fyLabel"] == "FY 26-27" and round(ov["fyPlanTotal"] / CR, 2) == 46.77  # invoiced + all open value due this FY (1 Dec 2026)


def test_overview_rolling_window_and_deadlines(api, head):
    ov = get(head, "overview").json()
    assert [m["label"] for m in ov["rolling"]["months"]] == ["SEP 26", "OCT 26", "NOV 26"]  # starts with the current month
    rows = ov["rolling"]["rows"]
    assert all(r["kind"] == "department" for r in rows)  # management: one row per department, no customers
    assert all(abs(r["total"] - sum(r["months"])) < 0.01 for r in rows)
    assert abs(sum(r["total"] for r in rows) - ov["rolling"]["grandTotal"]["total"]) < 0.5
    q3 = get(head, "overview", **{"from": "2026-10"}).json()
    assert round(q3["rolling"]["grandTotal"]["total"] / CR, 2) == 12.25  # Oct-Dec is Q3
    moved = get(head, "overview", **{"from": "2026-11"}).json()
    assert [m["label"] for m in moved["rolling"]["months"]] == ["NOV 26", "DEC 26", "JAN 27"]
    assert [(d["week"], d["customer"], d["soLine"]) for d in ov["deadlines"]] == [
        ("W39", "Tata Steel Limited", "SO-48292/1"), ("W39", "JSW Steel", "SO-48310/4"),
        ("W40", "NMDC Limited", "SO-48522/2"), ("W40", "Vedanta", "SO-48601/1")]
    assert ov["deadlines"][0]["status"] == {"id": "in-production", "label": "IN PRODUCTION", "tone": "green"}
    assert ov["deadlinesTotal"] >= 4


def test_overview_filters_recalculate(api, head):
    one = get(head, "overview", division="GEARS").json()
    full = get(head, "overview").json()
    assert 0 < one["cards"]["totalPlan"]["value"] < full["cards"]["totalPlan"]["value"]
    assert {r["division"] for r in one["rolling"]["rows"]} == {"Gears"}
    cust = get(head, "overview", customer="C-1002").json()
    assert 0 < cust["cards"]["totalPlan"]["value"] < one["cards"]["totalPlan"]["value"] * 5


def test_previous_fy_has_no_year_on_year_but_whole_year_dispatched(api, head):
    ov = get(head, "overview", fy=2025).json()
    assert ov["fyLabel"] == "FY 25-26" and ov["quarter"] == 4
    assert ov["cards"]["dispatchedYtd"]["value"] > 0


# ---------------------------------------------------------------------------------------------- editing
def an_open_line(c):
    for it in get(c, "lines", month="2026-10", pageSize=100).json()["items"]:
        if not it["locked"] and it["version"] == 0:
            return it
    raise AssertionError("no editable line")


def test_replan_over_http_and_it_persists(api, ana):
    line = an_open_line(ana)
    r = patch(ana, line["lineId"], expectedVersion=0, plannedFy=2026, plannedWeek=46)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["source"] == "simulated" and out["line"]["plannedWeek"] == 46 and out["line"]["version"] == 1
    assert out["line"]["updatedBy"] == "Ana Planner"
    reloaded = [i for i in get(ana, "lines", q=line["salesOrder"]).json()["items"] if i["lineId"] == line["lineId"]][0]
    assert reloaded["plannedWeek"] == 46
    assert api.c.planning.audit_entries("simulated", line["lineId"])[0].user == "Ana Planner"
    other = client_for(api, "ana@example.com")  # a colleague session sees it too
    assert [i for i in get(other, "lines", q=line["salesOrder"]).json()["items"] if i["lineId"] == line["lineId"]][0]["plannedWeek"] == 46


def test_edit_rule_errors_over_http(api, ana, head):
    line = an_open_line(ana)
    lid = line["lineId"]
    r = patch(ana, lid, expectedVersion=0, plannedFy=2026, plannedWeek=20)
    assert r.status_code == 422 and r.json()["detail"] == "Planned week must be this week or later"
    assert patch(head, lid, expectedVersion=0, plannedFy=2026, plannedWeek=33).status_code == 403
    assert patch(ana, "no/such/1", expectedVersion=0, remarks="Hold").status_code == 404
    assert patch(ana, lid, expectedVersion=0, remarks="x" * 201).json()["detail"] == "Remarks must be 200 characters or fewer"
    assert patch(ana, lid, expectedVersion=0, status="bogus").status_code == 422
    # a completed line is not listed any more (R1), but it can still be reached by its id
    from app.planning import lines as plan_lines
    done = next(l for l in plan_lines.load().lines if l.dispatched and l.division == "MMP" and l.planned_month == "2026-09")
    dispatched = {"lineId": done.line_id, "version": done.state.version}
    assert dispatched["lineId"] not in {i["lineId"] for i in get(ana, "lines", pageSize=100, month="2026-09").json()["items"]}
    r = patch(ana, dispatched["lineId"], expectedVersion=dispatched["version"], status="design")
    assert r.status_code == 422 and r.json()["detail"] == "This line is locked"
    ok = patch(ana, dispatched["lineId"], expectedVersion=dispatched["version"], delayReason="raw-material")
    assert ok.status_code == 200 and ok.json()["line"]["delayReason"] == "raw-material"
    assert patch(ana, lid, remarks="no version").status_code == 422  # expectedVersion is required


def test_other_divisions_line_is_404(api, ana):
    gears = client_for(api, "gus@example.com")
    gline = an_open_line(gears)
    assert patch(ana, gline["lineId"], expectedVersion=0, remarks="Hold").status_code == 404


def test_concurrent_edit_conflict_message(api, ana):
    colleague = client_for(api, "ana@example.com")
    line = an_open_line(ana)
    assert patch(ana, line["lineId"], expectedVersion=0, remarks="RM Pending").status_code == 200
    r = patch(colleague, line["lineId"], expectedVersion=0, remarks="Hold")
    assert r.status_code == 409
    d = r.json()["detail"]
    assert d["code"] == "version_conflict" and d["current"]["remarks"] == "RM Pending" and d["current"]["version"] == 1
    assert d["message"].startswith("Changed by Ana Planner at ") and d["message"].endswith("Review and try again.")


def test_mark_as_sent_and_reason_changes_the_delay_pages(api, ana):
    d = get(ana, "delays", pageSize=100).json()
    target = next(i for i in d["items"] if i["countedDelay"] and not i["dispatched"] and i["delayReason"] is None)
    before = d["kpis"]["openDelays"]
    r = patch(ana, target["lineId"], expectedVersion=target["version"], communicated=True)
    assert r.json()["line"]["communicatedWeek"] == "W39"
    r = patch(ana, target["lineId"], expectedVersion=1, delayReason="customer-clearance")
    assert r.json()["line"]["delayReason"] == "customer-clearance" and r.json()["line"]["notCounted"] == "Not counted (customer)"
    after = get(ana, "delays", pageSize=100).json()
    assert after["kpis"]["openDelays"] == before - 1
    row = next(i for i in after["items"] if i["lineId"] == target["lineId"])
    assert row["countedDelay"] is False and row["notCounted"] == "Not counted (customer)"  # still listed, greyed


def test_a_delay_can_have_several_reasons(api, ana):
    """Client, 3 Dec 2026: several reasons can be ticked on a line; the charts count it under each reason's category, and
    it stays a counted delay unless every reason is outside production's control."""
    d = get(ana, "delays", pageSize=100).json()
    target = next(i for i in d["items"] if i["countedDelay"] and not i["dispatched"] and i["delayReason"] is None)
    before = {x["category"]: x for x in d["distribution"]}
    r = patch(ana, target["lineId"], expectedVersion=target["version"], delayReasons=["design-hold", "raw-material"])
    line = r.json()["line"]
    assert r.status_code == 200 and line["delayReasons"] == ["design-hold", "raw-material"] and line["delayReason"] == "design-hold"
    assert line["delayReasonLabel"] == "Design hold, " + next(x["label"] for x in get(ana, "context").json()["reasons"] if x["id"] == "raw-material")
    assert line["countedDelay"] is True
    dist = get(ana, "delays", pageSize=100).json()["distribution"]
    after = {x["category"]: x for x in dist}
    cats = {x["id"]: x["category"] for x in get(ana, "context").json()["reasons"]}
    z = {"count": 0, "lines": 0}
    for cat in {cats["design-hold"], cats["raw-material"]}:  # option A: the line is split evenly, ½ in each category
        assert abs(after.get(cat, z)["count"] - before.get(cat, z)["count"] - 0.5) < 0.01
        assert after.get(cat, z)["lines"] == before.get(cat, z)["lines"] + 1  # and it is mentioned under each
    assert after["none"]["count"] == before["none"]["count"] - 1
    assert abs(sum(x["count"] for x in dist) - sum(x["count"] for x in d["distribution"])) < 0.01  # the total stays the line count
    assert abs(sum(x["share"] for x in dist) - 100) < 0.5
    # only reasons outside production's control: no longer a counted delay
    r = patch(ana, target["lineId"], expectedVersion=line["version"], delayReasons=["customer-clearance", "insufficient-customer-data"])
    assert r.json()["line"]["countedDelay"] is False
    assert patch(ana, target["lineId"], expectedVersion=r.json()["line"]["version"], delayReasons=["nope"]).status_code == 422
    r = patch(ana, target["lineId"], expectedVersion=r.json()["line"]["version"], delayReasons=[])
    assert r.json()["line"]["delayReasons"] == [] and r.json()["line"]["delayReason"] is None


def test_edits_in_one_source_do_not_touch_the_other(api, monkeypatch):
    monkeypatch.setattr(config, "USE_MOCK", False)
    monkeypatch.setattr(config, "SAP_API_KEY", "k")
    monkeypatch.setattr(sap_source, "odata_get", lambda service, entity, **k: ITEMS if service == sap_source.SALES_SERVICE else [])
    sap_source.clear_cache()
    sim = client_for(api, "head@example.com", "management")
    api.add_user("planner2@example.com", "mmp-planner", "Planner Two")
    sap_planner = client_for(api, "planner2@example.com", source="sap")
    ctx = get(sap_planner, "context").json()
    assert ctx["source"] == "sap-sandbox" and ctx["asOfPinned"] is False and ctx["sourceInfo"]["syncedAt"]
    assert set(ctx["unavailableFields"]) >= {"designNo", "repeat"}
    mine = get(sap_planner, "lines").json()
    assert mine["source"] == "sap-sandbox" and [i["lineId"] for i in mine["items"]] == ["1/10/1"]  # SAP division "00" = MMP
    sap_head = client_for(api, "head@example.com", "management", "sap")
    everything = get(sap_head, "lines").json()
    assert {i["lineId"] for i in everything["items"]} == {"1/10/1", "2/20/1", "2/20/2"}
    first = everything["items"][0]
    assert first["designNo"] is None and "designNo" in first["unavailableFields"]
    assert all(i["lineId"] != "1/10/1" for i in get(sim, "lines", q="1/10/1").json()["items"])  # simulated never sees SAP rows
    r = patch(sap_planner, "1/10/1", expectedVersion=0, remarks="In Process")
    assert r.status_code == 200 and r.json()["source"] == "sap-sandbox"
    assert api.c.planning.get_state("sap", "1/10/1").remarks == "In Process" and api.c.planning.get_state("simulated", "1/10/1") is None
    sap_source.clear_cache()
    sap_client._cache.clear()


# ------------------------------------------------------------------------------------------------- delays
def test_delays_kpis_chart_register(api, ana):
    d = get(ana, "delays", pageSize=100).json()
    assert d["windowLabel"] == "W14-W39" and d["currentWeek"] == "W39" and d["graceWeeks"] == 1.0  # 1 Apr 2026 is in ISO W14
    k = d["kpis"]
    assert k["openDelays"] > 0 and k["averageDelay"] > 1 and k["topReason"]["label"] and isinstance(k["topReason"]["rising"], bool)
    assert d["distribution"] and abs(sum(x["share"] for x in d["distribution"]) - 100) < 0.5
    assert sum(x["count"] for x in d["distribution"]) >= k["openDelays"]
    items = d["items"]
    assert items == sorted(items, key=lambda i: (i["dispatched"], -i["lateByWeeks"], i["lineId"]))
    assert all(i["isDelayed"] for i in items)
    grey = [i for i in items if not i["countedDelay"]]
    assert grey and all(i["notCounted"] for i in grey)
    assert {"sapStatusLabel", "communicatedWeek", "delayReasonLabel", "remarks", "plannedWeekEnd", "dispatchDate"} <= set(items[0])


def test_delay_filters_and_the_bell_link(api, ana):
    base = get(ana, "delays", pageSize=100).json()
    none = get(ana, "delays", reason="none", status="open", pageSize=100).json()
    assert none["total"] >= 1 and all(i["delayReason"] is None and not i["dispatched"] for i in none["items"])
    ctx = get(ana, "context").json()["notifications"]["openDelaysWithoutReason"]
    assert ctx == sum(1 for i in none["items"] if i["countedDelay"])  # the bell counts the counted ones
    bell = get(ana, "delays", needsReason="true", pageSize=100).json()  # the bell's link lists exactly what it counts
    assert bell["total"] == ctx and all(i["countedDelay"] and i["delayReason"] is None and not i["dispatched"] for i in bell["items"])
    assert get(ana, "delays", needsReason="true", format="xlsx").status_code == 200
    raw = get(ana, "delays", reason="raw-material", pageSize=100).json()
    assert all(i["delayReason"] == "raw-material" for i in raw["items"]) and raw["total"] < base["total"]
    assert get(ana, "delays", status="dispatched").status_code == 422  # the list shows open lines only
    assert get(ana, "delays", status="all", pageSize=100).json()["total"] == base["total"]
    assert all(not i["dispatched"] for i in base["items"])
    assert get(ana, "delays", q="SO-4812").json()["total"] == 0  # the Siemens lines belong to Gears
    assert get(ana, "delays", month="2026-08").json()["total"] <= base["total"]


def test_design_register_rows_for_the_gears_planner(api):
    gus = client_for(api, "gus@example.com")
    d = get(gus, "delays", pageSize=100).json()
    ids = {i["lineId"] for i in d["items"]}
    assert {"SO-4812/10/1", "SO-4905/01/1"} <= ids  # the open lines; completed ones are not listed
    row = next(i for i in d["items"] if i["lineId"] == "SO-4812/10/1")
    assert (row["customerName"], row["designNo"], row["dispatchDate"], row["delayReasonLabel"], row["communicatedWeek"], row["remarks"],
            row["sapStatusLabel"]) == ("Siemens Energy", "D-882-X9", None, "Design hold", "W38", "Customer changed specs", "Shopfloor")


def test_customer_delays_page(api, head):
    page = get(head, "delays/by-customer").json()
    k = page["kpis"]
    assert k["openDelays"] > 0 and k["valueAtRisk"] > 0 and k["salesOrders"] > 50 and 0 <= k["delayRate"] <= 100
    rows = page["customers"]
    assert rows == sorted(rows, key=lambda r: (-r["openDelays"], -r["valueAtRisk"], r["customer"].lower()))
    assert {"customerId", "customer", "division", "sos", "salesPlan", "dispatched", "openDelays", "valueAtRisk", "lateDispatches", "topReason"} <= set(rows[0])
    assert len(page["oldest"]) == page["openDelayCount"] > 10 and page["oldest"][0]["soLine"] == "SO-2023-994/10" and page["oldest"][0]["lateByWeeks"] >= 20
    assert page["oldest"][0]["plannedWeek"] == "W15" and page["selected"] is None
    sel = get(head, "delays/by-customer", selected="C-4002").json()
    assert sel["selectedName"] == "L&T Ltd (Power)" and sel["kpis"] == page["kpis"] and len(sel["customers"]) == len(rows)
    assert sel["oldest"][0]["soLine"] == "SO-2023-994/10"
    assert sum(r["count"] for r in sel["reasons"]) < sum(r["count"] for r in page["reasons"])
    quiet = next(r for r in rows if r["openDelays"] == 0)
    none_sel = get(head, "delays/by-customer", selected=quiet["customerId"]).json()
    assert none_sel["reasons"] == []
    one = get(head, "delays/by-customer", customer="C-4002").json()
    assert len(one["customers"]) == 1 and one["customers"][0]["customerId"] == "C-4002"
    div = get(head, "delays/by-customer", division="GEARS").json()
    assert {r["divisionId"] for r in div["customers"]} == {"GEARS"}


# ------------------------------------------------------------------------------------------------- reports
def test_reports_frozen_month_and_consistency(api, head):
    r = get(head, "reports").json()
    assert r["month"] == "2026-09" and r["monthLabel"] == "Sep 26" and r["connector"] == "SIMULATED DATA"
    assert r["note"] == "Simulated data for demonstration, as of 24 Sep 2026"
    fx = r["fixed"]
    assert fx["frozen"] is True and fx["freezeNote"] is None and [w["week"] for w in fx["weeks"]] == ["W36", "W37", "W38", "W39"]
    assert [w["current"] for w in fx["weeks"]] == [False, False, False, True]  # September's ISO weeks (by their Thursday)
    assert abs(fx["total"] - sum(w["plan"] for w in fx["weeks"])) < 0.01
    assert [m["label"] for m in r["rolling"]["rows"]] == ["September 2026", "October 2026", "November 2026"]
    assert r["rolling"]["rows"][0]["dispatched"] is not None  # September has started
    assert all(m["dispatched"] is None for m in r["rolling"]["rows"][1:])
    assert r["rolling"]["title"] == "Sep 26 - Nov 26" and r["rolling"]["total"]["lines"] == sum(x["lines"] for x in r["rolling"]["rows"])
    ov = get(head, "overview").json()
    q2 = {x["label"]: x for x in ov["quarters"]}["Q2"]
    assert r["cards"]["dispatchedQuarter"]["value"] == q2["dispatched"]
    assert r["cards"]["totalValueQuarter"]["value"] == q2["plan"] and r["cards"]["totalValueQuarter"]["quarter"] == "Q2"
    assert r["cards"]["dispatchedQuarter"]["achievementPercent"] == 72.4
    assert r["cards"]["pendingPlan"]["value"] > r["cards"]["overdue"]["value"] > 0
    assert r["weekly"][0]["week"] == "W39" and r["weekly"][0]["current"] is True and r["weekly"][-1]["week"] == "W13"  # to 31 Mar 2027
    assert sum(1 for w in r["weekly"] if w["current"]) == 1
    cust = get(head, "reports", customer="C-1002").json()
    cust_ov = get(head, "overview", customer="C-1002").json()
    assert cust["cards"]["dispatchedQuarter"]["value"] == {x["label"]: x for x in cust_ov["quarters"]}["Q2"]["dispatched"]


def test_reports_month_not_frozen(api, head):
    r = get(head, "reports", month="2026-10").json()
    assert r["fixed"]["frozen"] is False and r["fixed"]["freezeNote"] == "Not frozen yet. Freezes on 28 September at 11:59 PM."
    assert r["fixed"]["weeks"] and r["monthLabel"] == "Oct 26"
    assert [m["label"] for m in r["rolling"]["rows"]] == ["October 2026", "November 2026", "December 2026"]


# ------------------------------------------------------------------------------------- freeze and email
def test_freeze_requires_an_admin_and_is_idempotent(api, head, ana):
    admin = client_for(api, "admin@example.com", "management")
    assert head.post("/api/planning/freeze", json={}, headers=HEADERS).status_code == 403
    assert ana.post("/api/planning/freeze", json={}, headers=HEADERS).status_code == 403
    not_due = admin.post("/api/planning/freeze", json={}, headers=HEADERS).json()
    assert not_due["frozen"] is False
    # only weeks a user saved before the cutoff count: Ana plans a line into January 2027 (cutoff 28 Dec 2026)
    from datetime import date
    from app.planning import calendar as cal
    fy, wk = cal.week_of(date(2027, 1, 18))
    line = next(r for r in get(ana, "lines", pageSize=100).json()["items"] if not r.get("locked"))
    assert patch(ana, line["lineId"], plannedFy=fy, plannedWeek=wk, expectedVersion=line["version"]).status_code == 200
    first = admin.post("/api/planning/freeze", json={"month": "2027-01"}, headers=HEADERS).json()
    assert first["frozen"] is True and first["month"] == "2027-01" and first["lines"] > 0 and first["value"] > 0
    again = admin.post("/api/planning/freeze", json={"month": "2027-01"}, headers=HEADERS).json()
    assert again["frozen"] is False and "already frozen" in again["message"] and again["lines"] == first["lines"]
    assert get(head, "context").json()["frozen"]["2027-01"]["frozenBy"] == "Ada Admin"
    assert admin.post("/api/planning/freeze", json={"month": "nope"}, headers=HEADERS).status_code == 422


def test_freeze_due_once_the_28th_has_ended(api, monkeypatch):
    monkeypatch.setattr(config, "DEMO_AS_OF", "2026-09-28")
    admin = client_for(api, "admin@example.com", "management")
    assert admin.post("/api/planning/freeze", json={}, headers=HEADERS).json()["frozen"] is False  # still the 28th: planners may plan till 11:59 PM
    monkeypatch.setattr(config, "DEMO_AS_OF", "2026-09-29")
    admin = client_for(api, "admin@example.com", "management")
    r = admin.post("/api/planning/freeze", json={}, headers=HEADERS).json()
    assert r["frozen"] is True and r["month"] == "2026-10" and r["emailsSent"] >= 1


def test_replan_after_freeze_keeps_the_frozen_plan_in_reports(api, ana, head):
    admin = client_for(api, "admin@example.com", "management")
    admin.post("/api/planning/freeze", json={"month": "2026-10"}, headers=HEADERS)
    before = get(head, "reports", month="2026-10").json()["fixed"]
    assert before["frozen"] is True
    line = an_open_line(ana)
    assert patch(ana, line["lineId"], expectedVersion=0, plannedFy=2026, plannedWeek=45).status_code == 200
    after = get(head, "reports", month="2026-10").json()["fixed"]
    assert after["total"] == before["total"] and after["weeks"] == before["weeks"] and after["frozen"]
    q = {x["label"]: x for x in get(head, "overview").json()["quarters"]}
    assert q["Q3"]["plan"] > 0 and q["Q3"]["frozen"] is False  # only October is frozen


def test_email_summary_goes_to_the_console_and_is_rate_limited(api, ana, capsys):
    r = ana.post("/api/planning/email-summary", json={"kind": "quarter", "filters": {}}, headers=HEADERS)
    from app.planning.config import get as planning_config
    expected = ["ana@example.com"] + [e for e in planning_config().notify_emails if e != "ana@example.com"]  # plus the notify list
    assert r.status_code == 202 and r.json()["message"] == f"Summary sent to {', '.join(expected)}"
    out = capsys.readouterr().out
    assert "DEVELOPMENT EMAIL" in out and "Sales summary – MMP – Q2 FY 26-27" in out and "KEY FIGURES" in out and "Plan" in out and "attachment" not in out
    m = ana.post("/api/planning/email-summary", json={"kind": "month", "filters": {"month": "2026-09"}}, headers=HEADERS)
    assert m.status_code == 202 and "Sales summary – MMP – September 2026" in capsys.readouterr().out
    for _ in range(3):
        assert ana.post("/api/planning/email-summary", json={"kind": "month"}, headers=HEADERS).status_code == 202
    limited = ana.post("/api/planning/email-summary", json={"kind": "month"}, headers=HEADERS)
    assert limited.status_code == 429 and "retry-after" in limited.headers
    assert ana.post("/api/planning/email-summary", json={"kind": "year"}, headers=HEADERS).status_code in (422, 429)


def test_lines_column_filters_totals_and_scope(api, ana, head):
    base = get(ana, "lines", month="all", pageSize=100).json()
    assert base["totals"]["totalPrice"] == base["summary"]["value"] and base["totals"]["openQty"] <= base["totals"]["orderQty"]
    name = base["items"][0]["customerName"]
    r = ana.get(f"/api/planning/lines?month=all&pageSize=100&col.customer={name[:3]}")
    assert r.status_code == 200 and r.json()["total"] >= 1 and all(name[:3].lower() in i["customerName"].lower() for i in r.json()["items"])
    assert r.json()["totals"]["totalPrice"] == round(sum(i["value"] for i in r.json()["items"]), 2) or r.json()["total"] > 100
    gears = get(head, "lines", month="all", division="GEARS", pageSize=100).json()["items"][0]["customerName"]
    assert ana.get(f"/api/planning/lines?month=all&col.customer={gears}").json()["total"] == 0  # an MMP planner never sees GEARS rows
    assert ana.get("/api/planning/lines?col.salary=1").status_code == 422
    assert ana.get("/api/planning/lines?col.customer=" + "x" * 101).status_code == 422


def test_delays_accept_the_same_column_filters_and_return_totals(api, ana):
    d = get(ana, "delays", pageSize=100).json()
    assert "totals" in d and d["totals"]["totalPrice"] >= 0
    first = d["items"][0]
    r = ana.get(f"/api/planning/delays?pageSize=100&col.soNumber={first['salesOrder']}")
    assert r.status_code == 200 and r.json()["total"] >= 1 and all(i["salesOrder"] == first["salesOrder"] for i in r.json()["items"])
    assert ana.get("/api/planning/delays?col.nope=1").status_code == 422


class Outbox:
    """A fake EmailSender that keeps what it was asked to send."""

    def __init__(self):
        self.sent = []

    def send(self, to, subject, text, html, *, attachments=()):
        from app.auth.models import DeliveryResult
        self.sent.append({"to": to, "subject": subject, "text": text, "html": html, "attachments": list(attachments)})
        return DeliveryResult(True)


@pytest.fixture
def outbox(api, monkeypatch):
    # a test copy address: planning.yaml's own notify list is empty since SEC-003 (9 Dec 2026)
    import dataclasses
    from app.planning import router as planning_router
    from app.planning.config import get as real_config
    cfg = dataclasses.replace(real_config(), notify_emails=("ops@example.com",))
    monkeypatch.setattr(planning_router, "planning_config", lambda: cfg)
    box = Outbox()
    api.c.sender = box
    return box


def email(client, **body):
    return client.post("/api/planning/email-summary", json=body, headers=HEADERS)


@pytest.mark.parametrize("screen,kind,subject", [
    ("sales-summary", None, "Sales Summary – MMP – Q2 FY 26-27"), ("sales-plan", "month", "Planning Week update – MMP – September 2026"),
    ("sales-plan", "quarter", "Planning Week update – MMP – Q2 FY 26-27"), ("delays", None, "Delay – MMP – September 2026"),
    ("sales-overview", None, "Sales Overview – MMP – Q2 FY 26-27"), ("reports", None, "Reports – MMP – September 2026")])
def test_each_screen_sends_one_pdf_per_recipient_with_the_same_bytes(api, ana, outbox, screen, kind, subject):
    r = email(ana, screen=screen, **({"kind": kind} if kind else {}), filters={})
    assert r.status_code == 202, r.text
    assert len(outbox.sent) >= 2 and outbox.sent[0]["to"] == "ana@example.com"  # the user plus the notify list
    assert r.json()["message"] == f"Sent to {', '.join(m['to'] for m in outbox.sent)} with the PDF attached"
    pdfs = [m["attachments"] for m in outbox.sent]
    assert all(len(a) == 1 and a[0].content_type == "application/pdf" and a[0].data.startswith(b"%PDF") for a in pdfs)
    assert len({a[0].data for a in pdfs}) == 1 and len({a[0].filename for a in pdfs}) == 1
    assert pdfs[0][0].filename.startswith("VULCAN_") and pdfs[0][0].filename.endswith(".pdf")
    assert {m["subject"] for m in outbox.sent} == {subject}


def test_the_pdf_is_built_once_for_all_recipients(api, ana, outbox, monkeypatch):
    from app.planning import report_pdf
    calls = []
    real = report_pdf.build_pdf
    monkeypatch.setattr(report_pdf, "build_pdf", lambda *a, **k: calls.append(1) or real(*a, **k))
    assert email(ana, screen="delays", filters={}).status_code == 202
    assert len(calls) == 1 and len(outbox.sent) >= 2


def test_email_pdf_follows_the_screen_filters_and_scope(api, ana, outbox):
    assert email(ana, screen="sales-plan", kind="month", filters={"division": "GEARS", "month": "2026-09"}).status_code == 202
    from pypdf import PdfReader
    import io
    text = "\n".join(p.extract_text() for p in PdfReader(io.BytesIO(outbox.sent[0]["attachments"][0].data)).pages)
    assert "Planning Week update – MMP" in text and "GEARS" not in text
    assert "Nothing to show for these filters." in text


def test_unknown_screen_and_missing_kind_are_422_and_send_nothing(api, ana, outbox):
    assert email(ana, screen="payroll", kind="month").status_code == 422
    assert email(ana, screen="sales-plan", filters={}).status_code == 422
    assert email(ana, screen="delays", kind="year").status_code == 422
    assert email(ana, screen="delays", filters={"month": "2026-99"}).status_code == 422
    assert email(ana, filters={}).status_code == 422  # no screen: kind is required
    assert outbox.sent == []


def test_no_screen_keeps_the_old_body_only_behaviour(api, ana, outbox):
    r = email(ana, kind="quarter", filters={})
    assert r.status_code == 202 and r.json()["message"].startswith("Summary sent to ")
    assert all(m["attachments"] == [] for m in outbox.sent)


def test_a_pdf_over_the_limit_is_left_out_and_the_body_says_so(api, ana, outbox, monkeypatch):
    from app.planning import router
    monkeypatch.setattr(router, "MAX_PDF_BYTES", 100)
    r = email(ana, screen="delays", filters={})
    assert r.status_code == 202 and "with the PDF attached" not in r.json()["message"]
    assert all(m["attachments"] == [] and "too large to attach" in m["html"] and "too large to attach" in m["text"] for m in outbox.sent)


def test_email_audit_records_the_screen_and_size_not_the_content(api, ana, outbox):
    assert email(ana, screen="delays", filters={}).status_code == 202
    ev = next(e for e in api.c.store.audit.list() if e.event == "planning_summary_emailed")
    assert ev.detail["screen"] == "delays" and ev.detail["attachmentBytes"] == len(outbox.sent[0]["attachments"][0].data)
    assert "%PDF" not in str(ev.detail)


def test_email_summary_needs_the_capability(api):
    api.add_user("fab@example.com", "sales-manager", "Sales Mgr")
    c = client_for(api, "fab@example.com", "management")
    r = c.post("/api/planning/email-summary", json={"kind": "month"}, headers=HEADERS)
    assert r.status_code == 403


# --------------------------------------------------------------------------------------------------- cli
def test_cli_freeze_due_and_reset_demo(api):
    lines = []
    assert plan_cli.run(["freeze-due"], container=api.c, out=lines.append) == 0
    assert lines[-1] == "Next freeze: 28 Sep 2026, 11:59 PM IST (October 2026)"
    assert plan_cli.run(["freeze", "--month", "2026-10"], container=api.c, out=lines.append) == 0
    assert "Froze October 2026" in lines[-2]
    assert "2026-10" in api.c.planning.freezes("simulated")
    assert plan_cli.run(["freeze", "--month", "2026-10"], container=api.c, out=lines.append) == 0 and "already frozen" in lines[-1]
    assert plan_cli.run(["freeze", "--month", "2026-10", "--force"], container=api.c, out=lines.append) == 0
    assert api.c.planning.freezes("simulated")["2026-10"].forced
    admin = client_for(api, "admin@example.com", "management")
    ana2 = client_for(api, "ana@example.com")
    line = an_open_line(ana2)
    patch(ana2, line["lineId"], expectedVersion=0, remarks="Hold")
    assert api.c.planning.get_states("simulated")
    assert plan_cli.run(["reset-demo"], container=api.c, out=lines.append) == 0
    assert api.c.planning.get_states("simulated") == {} and "2026-10" not in api.c.planning.freezes("simulated")
    assert "2026-09" in api.c.planning.freezes("simulated")  # the seeded baselines are back
    assert admin and plan_cli.run(["freeze", "--month", "bad"], container=api.c, out=lines.append) == 2


# ------------------------------------------------------------------------------------------------ demo mode
def test_demo_mode_serves_planning_with_the_persona_header():
    from app.auth.container import build_container
    from app.auth.settings import AuthSettings
    plan_lines.forget_seeding()
    set_container(build_container(AuthSettings(auth_mode="demo", secret="x" * 40, db_path=":memory:")))
    try:
        c = TestClient(app)
        h = {"X-Persona": "mmp-planner"}
        ctx = c.get("/api/planning/context", headers=h).json()
        assert ctx["source"] == "simulated" and [d["id"] for d in ctx["divisions"]] == ["MMP"]
        items = c.get("/api/planning/lines?month=2026-10", headers=h).json()["items"]
        r = c.patch(f"/api/planning/lines/{items[1]['lineId']}", json={"expectedVersion": 0, "remarks": "Ready"}, headers=h)
        assert r.status_code == 200 and r.json()["line"]["updatedBy"] == "Anita Desai"
        assert c.get("/api/planning/lines", headers={}).status_code == 401
        assert c.post("/api/planning/freeze", json={}, headers=h).status_code == 403  # no admin in demo mode
    finally:
        set_container(None)
        plan_lines.forget_seeding()


# ------------------------------------------------------------------------------------------- opening sheet
def test_opening_sheet_blocks(api, head):
    o = get(head, "opening").json()
    assert o["fyLabel"] == "FY 26-27" and o["currentMonth"] == "2026-09" and o["source"] == "simulated"
    assert [m["label"] for m in o["months"]] == ["Sep", "Oct", "Nov", "Dec", "Jan", "Feb", "Mar"]  # till the end of the FY
    assert [(q["label"], q["months"]) for q in o["quarters"]] == [
        ("Q1", "April - May - June"), ("Q2", "July - Aug - Sep"), ("Q3", "Oct - Nov - Dec"), ("Q4", "Jan - Feb - March")]
    assert [round(q["value"] / CR, 2) for q in o["quarters"]] == [10.80, 15.16, 12.25, 7.73]  # same numbers as the overview
    assert round(o["totalSalesTillDate"] / CR, 2) == 21.77 and o["totalPendingSales"] > 0
    cur, nxt = o["frozenTargetCurrent"], o["frozenTargetNext"]
    assert cur["frozen"] and cur["value"] > 0 and cur["month"] == "2026-09"
    assert not nxt["frozen"] and nxt["value"] is None and nxt["freezesOn"] == "2026-09-28"
    ov = get(head, "overview").json()
    sep = next(m for m in o["months"] if m["month"] == "2026-09")
    fp = get(head, "frozen-plan", frozenMonth="2026-09").json()
    assert abs(sep["value"] - fp["cards"]["frozenTarget"]["value"]) < 1  # the same frozen September target as management
    assert o["delayOrders"] == get(head, "delays").json()["kpis"]["openDelays"]
    eff = {e["month"]: e for e in o["efficiency"]}
    assert len(eff) == 12 and eff["2026-07"]["value"] is not None and eff["2026-10"]["value"] is None


def test_opening_sheet_per_department(api, head, ana):
    mmp = get(head, "opening", division="MMP").json()
    assert mmp["division"] == "MMP"
    assert get(ana, "opening").json()["totalPendingSales"] == mmp["totalPendingSales"]  # the MMP planner sees only MMP
    assert get(ana, "opening", division="GEARS").json()["totalPendingSales"] == 0  # a filter cannot widen the scope


def test_delays_carry_the_employee_report_figures(api, ana):
    e = get(ana, "delays", pageSize=100).json()["employee"]
    assert e["delayedOrders"] <= e["totalOrders"] and e["affectedCustomers"] <= e["totalCustomers"]
    assert e["onTime"] + e["delayedOrders"] <= e["totalOrders"] and 0 <= e["onTimePercent"] <= 100
    shares = e["byCustomer"]
    assert len(shares) <= 5 and sum(c["count"] for c in shares) == e["delayedOrders"]
    assert abs(sum(c["share"] for c in shares) - 100) < 0.5 or not shares
    assert [c["count"] for c in shares[:4]] == sorted((c["count"] for c in shares[:4]), reverse=True)


def test_opening_has_the_employee_cards_and_charts_and_keeps_the_old_fields(api, ana, head):
    d = get(ana, "opening").json()
    for old in ("months", "quarters", "totalSalesTillDate", "totalPendingSales", "frozenTargetCurrent", "delayOrders", "efficiency"):
        assert old in d
    c = d["cards"]
    assert c["totalSales"]["value"] == d["totalSalesTillDate"] and c["frozenTarget"]["month"] == d["currentMonth"]
    ft = c["frozenTarget"]
    assert ft["frozen"] == d["frozenTargetCurrent"]["frozen"]
    if ft["frozen"]:
        assert ft["remaining"] == round(max(ft["target"] - ft["achieved"], 0), 2) and c["pendingMonthly"]["target"] == ft["target"]
    assert c["currentMonthly"]["value"] == ft["achieved"] and c["efficiency"]["target"] == 100
    assert [x["label"] for x in d["monthlySummary"]] == ["Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec", "Jan", "Feb", "Mar"]
    assert [x["label"] for x in d["quarterlySummary"]] == ["Q1", "Q2", "Q3", "Q4"]
    assert all(x["sales"] >= 0 and (x["target"] is None or x["target"] >= 0) for x in d["monthlySummary"] + d["quarterlySummary"])
    # Target (Frozen) only (client, 3 Dec 2026): a month that is not frozen has no target; a quarter sums its frozen months
    assert all((x["target"] is None) == (not x["frozen"]) for x in d["monthlySummary"])
    by_month = {x["month"]: x for x in d["monthlySummary"]}
    for q in d["quarterlySummary"]:
        frozen_sum = sum(by_month[ym]["target"] for ym in q["frozenMonths"])
        assert (q["target"] is None) if not q["frozenMonths"] else q["target"] == round(frozen_sum, 2)
    assert d["monthlySummary"][-1]["sales"] == 0  # March has not started on the pinned date
    # an MMP planner's figures are a part of the all-department figures
    allv = get(head, "opening").json()
    assert d["cards"]["totalSales"]["value"] <= allv["cards"]["totalSales"]["value"]
    assert round(sum(x["sales"] for x in d["quarterlySummary"]), 2) == round(c["totalSales"]["value"], 2)


def _sheet(response):
    import io
    from openpyxl import load_workbook
    assert response.headers["content-type"].startswith("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    return list(load_workbook(io.BytesIO(response.content)).active.values)


def test_lines_export_to_excel_has_the_table_columns_filters_and_scope(api, ana):
    r = ana.get("/api/planning/lines?format=xlsx&month=all")
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"] and ".xlsx" in r.headers["content-disposition"]
    rows = _sheet(r)
    assert rows[0] == ("SO Number", "Line Item", "Sch Line", "Customer", "Material Code", "Description", "Customer PO Number",
                       "SO Release Status", "Order Qty", "Open Qty", "Total Price (₹)", "Customer Delivery Date", "Planned Week",
                       "Planned Month", "Remarks")
    total = get(ana, "lines", month="all", pageSize=25).json()["total"]
    assert len(rows) - 1 == total and isinstance(rows[1][8], (int, float)) and rows[1][6].startswith("PO-")
    name = rows[1][3]
    filtered = _sheet(ana.get(f"/api/planning/lines?format=xlsx&month=all&col.customer={name}"))
    assert 1 < len(filtered) <= len(rows) and all(r_[3] == name for r_ in filtered[1:])
    assert ana.get("/api/planning/lines?format=pdf").status_code == 422
    assert ana.get("/api/planning/lines?format=xlsx&col.salary=1").status_code == 422


def test_delay_export_to_excel_follows_filters_and_scope(api, ana):
    rows = _sheet(ana.get("/api/planning/delays?format=xlsx"))
    assert rows[0][:4] == ("SO Number", "Line Item", "Sch Line", "Customer") and rows[0][-1] == "Reason for Delay"
    assert len(rows) - 1 == get(ana, "delays", pageSize=25).json()["total"]
    first = rows[1][0]
    one = _sheet(ana.get(f"/api/planning/delays?format=xlsx&col.soNumber={first}"))
    assert all(r_[0] == first for r_ in one[1:]) and len(one) >= 2


def test_excel_cells_never_start_a_formula():
    from app.planning import xlsx_export as x
    assert x._text("=SUM(A1)") == "'=SUM(A1)" and x._text("+1") == "'+1" and x._text("plain") == "plain" and x._text(5) == 5
