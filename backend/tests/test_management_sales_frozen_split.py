"""Change management-sales-and-frozen-plan-pages (client, 27 Nov 2026), on the simulated data (as of 24 Sep 2026):
live Sales Overview, Sales Planning table, live rolling plan, frozen-only trend target, efficiency from SO release status."""

import io

import pytest

from app.auth.container import set_container
from app.planning import lines as plan_lines
from app.planning import metrics as m
from app.planning.repository import BaselineLine
from tests.api_helpers import make_api
from tests.test_planning_api import client_for, get, patch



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
    a.add_user("ana@example.com", "mmp-planner", "Ana Planner")
    yield a
    set_container(None)
    plan_lines.forget_seeding()


@pytest.fixture
def boss(api):
    return client_for(api, "boss@example.com", "management")


# ------------------------------------------------------------------------------------------- efficiency by status
class _Line:
    def __init__(self, status, open_=True):
        self.status, self.open, self.dispatch_date = status, open_, None


def _b(line_id, value):
    return BaselineLine(line_id=line_id, division="MMP", customer_id="C", planned_fy=2026, planned_week=48, value=value)


def test_ready_and_beyond_count_as_actual_in_production_does_not():
    by_id = {"a": _Line("ready"), "b": _Line("in-production"), "c": _Line("dispatched", open_=False), "d": _Line("hold")}
    baseline = [_b("a", 10.0), _b("b", 20.0), _b("c", 30.0), _b("d", 40.0), _b("gone", 5.0)]
    planned, actual, pv, av = m.efficiency_counts_by_status(baseline, by_id)
    assert (planned, actual, pv, av) == (5, 2, 105.0, 40.0)  # a and c; a line no longer in SAP is planned, not actual


def test_frozen_plan_efficiency_uses_the_status_rule(boss):
    e = get(boss, "frozen-plan").json()["efficiency"]
    assert "Ready" in e["basis"]
    loaded, repo = plan_lines.load(), plan_lines.repository()
    from app.planning import calendar as cal
    planned = actual = 0
    for ym in cal.months_of_fy(2026):
        if ym <= "2026-09" and ym in repo.freezes("simulated"):
            p, a, _, _ = m.efficiency_counts_by_status(repo.baseline("simulated", ym), loaded.by_id)
            planned, actual = planned + p, actual + a
    assert (e["total"]["planned"], e["total"]["actual"]) == (planned, actual)


# ------------------------------------------------------------------------------------------- live rolling plan
def test_rolling_plan_is_live_and_lists_every_department(boss):
    ov = get(boss, "overview").json()
    r = ov["rolling"]
    assert r["basis"] == "Live plan from the planning table"
    loaded = plan_lines.load()
    window = [x["month"] for x in r["months"]]
    for row in r["rows"]:
        # client, 1 Dec 2026: open value only, dispatched lines drop out
        live = [round(sum(l.pending_value for l in loaded.lines if l.division == row["divisionId"] and not l.not_planned
                          and not l.dispatched and l.planned_month == ym), 2) for ym in window]
        assert row["months"] == pytest.approx(live, abs=0.05)
    ctx = get(boss, "context").json()
    assert {row["divisionId"] for row in r["rows"]} == {d["id"] for d in ctx["divisions"]}  # 0-rows included
    alone = get(boss, "rolling").json()
    assert alone["rows"] == r["rows"] and alone["grandTotal"] == r["grandTotal"]


def test_a_line_moved_after_the_freeze_moves_in_the_rolling_plan(api, boss):
    ana = client_for(api, "ana@example.com")
    before = get(boss, "rolling").json()
    cur, nxt = before["months"][0]["month"], before["months"][1]["month"]
    line = next(i for i in get(ana, "lines", pageSize=100).json()["items"]
                if i["plannedMonth"] == cur and not i["locked"] and not i["notPlanned"] and i["value"] > 0)
    from app.planning import calendar as cal
    week = next(w for w in range(1, 53) if cal.planned_month(2026, w) == nxt)
    assert patch(ana, line["lineId"], expectedVersion=line["version"], plannedFy=2026, plannedWeek=week).status_code == 200
    after = get(boss, "rolling", refresh="true").json()
    total = lambda r, i: r["grandTotal"]["months"][i]
    assert round(total(after, 0), 2) == round(total(before, 0) - line["value"], 2)
    assert round(total(after, 1), 2) == round(total(before, 1) + line["value"], 2)


# ------------------------------------------------------------------------------------------- sales trend
def test_trend_target_is_frozen_only(boss):
    trend = get(boss, "overview").json()["salesTrend"]
    repo = plan_lines.repository()
    for t in trend:
        frozen = t["month"] in repo.freezes("simulated")
        assert t["frozen"] == frozen
        if frozen:
            assert t["target"] == round(sum(b.value for b in repo.baseline("simulated", t["month"])), 2)
        else:
            assert t["target"] is None


# ------------------------------------------------------------------------------------------- sales planning table
def test_sales_planning_lists_the_live_lines_of_the_month(boss):
    sp = get(boss, "sales-planning").json()
    assert sp["month"] == "2026-09" and sp["label"] == "September 2026"
    loaded = plan_lines.load()
    expected = {l.line_id for l in loaded.lines if not l.not_planned and l.planned_month == "2026-09"}
    assert {r["lineId"] for r in sp["rows"]} == expected and sp["count"] == len(expected)
    assert sp["total"]["value"] == round(sum(r["value"] for r in sp["rows"]), 2)
    r = sp["rows"][0]
    assert {"salesOrder", "divisionLabel", "statusLabel", "plannedWeekDisplay", "remarks", "value", "customerDeliveryDate"} <= set(r)
    assert sp["months"] == ["2026-09"]
    assert {"2026-09", "2026-10", "2026-12"} <= {x["month"] for x in sp["monthOptions"]}


def test_sales_planning_month_division_refresh_and_export(boss):
    from openpyxl import load_workbook
    oct_ = get(boss, "sales-planning", month="2026-10", division="GEARS").json()
    assert oct_["label"] == "October 2026" and oct_["rows"] and {r["division"] for r in oct_["rows"]} == {"GEARS"}
    assert get(boss, "sales-planning", month="2026-10", division="GEARS", refresh="true").json()["rows"] == oct_["rows"]
    assert get(boss, "sales-planning", month="2026-13").status_code == 422
    x = get(boss, "sales-planning", month="2026-10", division="GEARS", format="xlsx")
    assert x.status_code == 200 and "sales-planning-2026-10" in x.headers["content-disposition"]
    rows = list(load_workbook(io.BytesIO(x.content)).active.iter_rows(values_only=True))
    assert rows[0][0] == "SO Number" and rows[-1][0] == "Total" and len(rows) == oct_["count"] + 2
    assert rows[-1][11] == oct_["total"]["value"]
    # Not planned yet (client, 5 Dec 2026): offered, accepted alone or with months, named in the export
    none = get(boss, "sales-planning", month="2026-10,none").json()
    assert none["months"] == ["2026-10", "none"] and none["monthOptions"][-1]["month"] == "none"
    assert get(boss, "sales-planning", month="nonesuch").status_code == 422
    x = get(boss, "sales-planning", month="none", format="xlsx")
    assert x.status_code == 200 and "sales-planning-not-planned" in x.headers["content-disposition"]


def test_a_planner_change_shows_in_sales_planning(api, boss):
    ana = client_for(api, "ana@example.com")
    line = next(i for i in get(ana, "lines", pageSize=100).json()["items"] if i["plannedMonth"] == "2026-10" and not i["locked"])
    assert patch(ana, line["lineId"], expectedVersion=line["version"], remarks="Ready").status_code == 200
    row = next(r for r in get(boss, "sales-planning", month="2026-10", refresh="true").json()["rows"] if r["lineId"] == line["lineId"])
    assert row["remarks"] == "Ready"
