from datetime import date

import pytest
from fastapi import HTTPException

from app.auth.adapters.sqlite_store import SqliteStore
from app.planning import lines as plan_lines
from app.planning import calendar as cal
from app.planning import services as svc
from app.planning.repository import SqlitePlanningRepository

AS_OF = date(2026, 9, 24)
PLANNER = frozenset({"plan-edit", "delay-edit", "email-reports"})


@pytest.fixture
def repo():
    return SqlitePlanningRepository(SqliteStore(":memory:"))


def loaded(repo):
    return plan_lines.load("simulated", repo=repo)


def scope(divisions=None, caps=PLANNER):
    return svc.Scope(tuple(divisions) if divisions else None, frozenset(caps), "Ana Planner")


def code(exc: HTTPException):
    return exc.status_code, exc.detail if isinstance(exc.detail, str) else exc.detail["message"]


def test_scope_and_filters_cannot_widen(repo):
    ld = loaded(repo)
    mine = svc.scoped(ld.lines, scope(["MMP"]))
    assert mine and {l.division for l in mine} == {"MMP"}
    assert svc.apply(mine, svc.Filters(division="GEARS")) == []
    both = svc.scoped(ld.lines, scope(["GEARS"]))
    assert {l.division for l in both} == {"GEARS"}
    assert len(svc.scoped(ld.lines, scope(None))) == len(ld.lines)


def test_filters(repo):
    ld = loaded(repo)
    october = svc.apply(ld.lines, svc.Filters(month="2026-10"))
    assert october and all(l.planned_month == "2026-10" for l in october)
    one = svc.apply(october, svc.Filters(q="DSN-2490"))
    assert {l.src.sales_order for l in one} >= {"45000982", "45001022"} and all("DSN-2490" in l.src.design_no for l in one)
    assert all(l.overdue for l in svc.apply(ld.lines, svc.Filters(overdue=True)))
    assert svc.apply(ld.lines, svc.Filters(customer="C-1001", month="2026-10"))
    assert all(l.state.delay_reason is None for l in svc.apply(ld.lines, svc.Filters(reason="none")))
    assert all(l.state.delay_reason == "raw-material" for l in svc.apply(ld.lines, svc.Filters(reason="raw-material")))
    assert all(not l.dispatched for l in svc.apply(ld.lines, svc.Filters(status="open")))


def test_list_summary_sort_and_paging(repo):
    ld = loaded(repo)
    page = svc.list_lines(ld, scope(), svc.Filters(month="2026-10"), None, 1, 25)
    assert [i["lineId"] for i in page["items"]][:3] == ["45000982/010/1", "45001004/020/1", "45001015/010/1"]
    assert page["total"] == page["summary"]["lines"] and page["summary"]["overdue"] == 0
    p3 = svc.list_lines(ld, scope(), svc.Filters(month="2026-10"), "value:desc", 1, 25)
    values = [i["value"] for i in p3["items"]]
    assert values == sorted(values, reverse=True)
    second = svc.list_lines(ld, scope(), svc.Filters(month="2026-10"), None, 2, 25)
    assert second["items"] and second["items"][0]["lineId"] not in {i["lineId"] for i in page["items"]}


def test_bad_page_size_sort_and_page(repo):
    ld = loaded(repo)
    with pytest.raises(HTTPException) as e:
        svc.list_lines(ld, scope(), svc.Filters(), None, 1, 1000)
    assert code(e.value) == (422, "pageSize must be 25, 50 or 100")
    with pytest.raises(HTTPException):
        svc.list_lines(ld, scope(), svc.Filters(), "nope:asc", 1, 25)
    with pytest.raises(HTTPException):
        svc.list_lines(ld, scope(), svc.Filters(), None, 0, 25)


def test_csv_whole_set_header_and_injection_guard(repo):
    ld = loaded(repo)
    rows = svc.sort_lines(svc.apply(ld.lines, svc.Filters(month="2026-10")), None)
    text = svc.to_csv(ld, rows)
    lines = text.strip().splitlines()
    assert lines[0].startswith("Sales order,Line,Customer") and len(lines) == len(rows) + 1
    assert svc._safe("=SUM(A1)") == "'=SUM(A1)" and svc._safe("ok") == "ok" and svc._safe(None) == ""


# ------------------------------------------------------------------------------------------------ editing
def open_line(ld):
    return next(l for l in ld.lines if l.open and not l.locked and l.planned_month == "2026-10" and l.state.version == 0)


def test_re_plan_an_open_line(repo):
    ld = loaded(repo)
    l = open_line(ld)
    before = l.planned_week
    out = svc.edit_line(repo, ld, scope(), l.line_id, {"plannedFy": 2026, "plannedWeek": 46}, 0, "Ana Planner")
    assert out["plannedWeek"] == 46 and out["version"] == 1 and out["updatedBy"] == "Ana Planner"
    entries = repo.audit_entries("simulated", l.line_id)
    assert ("planned_week", f"W{before}", "W46") in [(e.field, e.old, e.new) for e in entries]
    again = loaded(repo)
    assert again.by_id[l.line_id].planned_week == 46  # stored, visible to the next load


def test_past_week_is_refused(repo):
    ld = loaded(repo)
    l = open_line(ld)
    with pytest.raises(HTTPException) as e:
        svc.edit_line(repo, ld, scope(), l.line_id, {"plannedFy": 2026, "plannedWeek": 38}, 0, "Ana")
    assert code(e.value) == (422, "Planned week must be this week or later")
    with pytest.raises(HTTPException) as e:
        svc.edit_line(repo, ld, scope(), l.line_id, {"plannedFy": 2025, "plannedWeek": 40}, 0, "Ana")
    assert e.value.status_code == 422
    with pytest.raises(HTTPException) as e:
        svc.edit_line(repo, ld, scope(), l.line_id, {"plannedFy": 2026, "plannedWeek": 54}, 0, "Ana")
    assert e.value.status_code == 422
    assert repo.get_state("simulated", l.line_id) is None  # nothing stored


def test_locked_lines_refuse_week_and_status_but_accept_reasons_and_remarks(repo):
    ld = loaded(repo)
    dispatched = next(l for l in ld.lines if l.dispatched and l.state.version == 0)
    for change in ({"plannedFy": 2026, "plannedWeek": 30}, {"status": "design"}):
        with pytest.raises(HTTPException) as e:
            svc.edit_line(repo, ld, scope(), dispatched.line_id, change, 0, "Ana")
        assert code(e.value) == (422, "This line is locked")
    out = svc.edit_line(repo, ld, scope(), dispatched.line_id, {"delayReason": "raw-material", "remarks": "Ready"}, 0, "Ana")
    assert out["delayReason"] == "raw-material" and out["remarks"] == "Ready"
    overdue_open = next(l for l in ld.lines if l.overdue and l.state.version == 0)
    assert not overdue_open.locked  # client, 1 Dec 2026: an open line whose week has passed is not locked
    assert svc.edit_line(repo, ld, scope(), overdue_open.line_id, {"delayReason": "logistics"}, 0, "Ana")["delayReason"] == "logistics"


def test_an_overdue_open_line_moves_to_this_week_or_later_but_never_back(repo):
    ld = loaded(repo)
    l = next(x for x in ld.lines if x.overdue and x.state.version == 0)
    cur = cal.week_of(ld.as_of)
    with pytest.raises(HTTPException) as e:
        svc.edit_line(repo, ld, scope(), l.line_id, {"plannedFy": l.planned_fy, "plannedWeek": max(l.planned_week - 1, 1)}, 0, "Ana")
    assert code(e.value)[0] == 422
    out = svc.edit_line(repo, ld, scope(), l.line_id, {"plannedFy": cur[0], "plannedWeek": cur[1]}, 0, "Ana")
    assert out["plannedWeek"] == cur[1]


def test_capabilities(repo):
    ld = loaded(repo)
    l = open_line(ld)
    sales_head = scope(caps={"email-reports"})
    with pytest.raises(HTTPException) as e:
        svc.edit_line(repo, ld, sales_head, l.line_id, {"plannedFy": 2026, "plannedWeek": 33}, 0, "Head")
    assert e.value.status_code == 403
    with pytest.raises(HTTPException) as e:
        svc.edit_line(repo, ld, sales_head, l.line_id, {"remarks": "Hold"}, 0, "Head")
    assert e.value.status_code == 403
    only_plan = scope(caps={"plan-edit"})
    with pytest.raises(HTTPException) as e:
        svc.edit_line(repo, ld, only_plan, l.line_id, {"delayReason": "raw-material"}, 0, "P")
    assert e.value.status_code == 403
    assert svc.edit_line(repo, ld, only_plan, l.line_id, {"remarks": "Ready"}, 0, "P")["remarks"] == "Ready"  # remarks: either


def test_validation_messages(repo):
    ld = loaded(repo)
    l = open_line(ld)
    cases = [({"status": "nonsense"}, "Unknown status"), ({"status": "dispatched"}, "Unknown status"),
             ({"delayReason": "nope"}, "Unknown delay reason"), ({"remarks": "x" * 201}, "200 characters"),
             ({"colour": "red"}, "Cannot edit: colour"), ({"communicatedWeek": 99}, "between W1 and W53")]
    for change, fragment in cases:
        with pytest.raises(HTTPException) as e:
            svc.edit_line(repo, ld, scope(), l.line_id, change, 0, "Ana")
        assert e.value.status_code == 422 and fragment in code(e.value)[1], change


def test_unknown_or_out_of_scope_line_is_404(repo):
    ld = loaded(repo)
    l = next(l for l in ld.lines if l.division == "GEARS" and l.open and not l.locked)
    with pytest.raises(HTTPException) as e:
        svc.edit_line(repo, ld, scope(["MMP"]), l.line_id, {"remarks": "Hold"}, 0, "Ana")
    assert e.value.status_code == 404
    with pytest.raises(HTTPException) as e:
        svc.edit_line(repo, ld, scope(), "no/such/1", {"remarks": "Hold"}, 0, "Ana")
    assert e.value.status_code == 404


def test_concurrent_edit_gets_409_with_the_current_line(repo):
    ld = loaded(repo)
    l = open_line(ld)
    first = svc.edit_line(repo, ld, scope(), l.line_id, {"remarks": "RM Pending"}, 0, "Ana")
    with pytest.raises(HTTPException) as e:
        svc.edit_line(repo, ld, scope(), l.line_id, {"remarks": "Hold"}, 0, "Raj")  # stale: both loaded version 0
    assert e.value.status_code == 409
    d = e.value.detail
    assert d["code"] == "version_conflict" and d["current"]["remarks"] == "RM Pending" and d["current"]["version"] == 1
    assert d["message"].startswith("Changed by Ana at ") and d["message"].endswith("Review and try again.")
    # reloading and saving works
    fresh = loaded(repo)
    assert svc.edit_line(repo, fresh, scope(), l.line_id, {"remarks": "Hold"}, 1, "Raj")["version"] == 2
    assert first["version"] == 1


def test_no_change_does_not_bump_the_version(repo):
    ld = loaded(repo)
    l = open_line(ld)
    out = svc.edit_line(repo, ld, scope(), l.line_id, {"status": l.status, "remarks": l.state.remarks}, 0, "Ana")
    assert out["version"] == 0 and repo.audit_entries("simulated", l.line_id) == []


def test_mark_as_sent_stores_the_current_week(repo):
    ld = loaded(repo)
    l = next(l for l in ld.lines if l.open_delay and l.state.communicated_week is None)
    out = svc.edit_line(repo, ld, scope(), l.line_id, {"communicated": True}, 0, "Ana")
    assert out["communicatedWeek"] == "W39"  # ISO week of 24 Sep 2026


def test_edits_are_per_source(repo):
    ld = loaded(repo)
    l = open_line(ld)
    svc.edit_line(repo, ld, scope(), l.line_id, {"remarks": "Under Painting"}, 0, "Ana")
    assert repo.get_state("sap", l.line_id) is None and repo.get_state("simulated", l.line_id).remarks == "Under Painting"


def test_clearing_a_reason(repo):
    ld = loaded(repo)
    l = next(l for l in ld.lines if l.state.delay_reason and not l.dispatched and l.state.version == 0)
    out = svc.edit_line(repo, ld, scope(), l.line_id, {"delayReason": None}, 0, "Ana")
    assert out["delayReason"] is None


def test_choosing_the_default_week_on_an_unplanned_line_stores_a_plan():
    from datetime import date
    from app.planning.config import get as planning_config
    from app.planning.models import LineSource, LineState, build_line
    from app.planning.services import check_edit
    cfg, as_of = planning_config(), date(2026, 9, 24)
    src = LineSource("1", "10", "1", "C", "C", "MMP", "M", "P", 1, "EA", 1.0, "INR", date(2026, 10, 20), delay_from_customer_week=True)
    line = build_line(src, LineState(), as_of, cfg)
    new = check_edit(line, {"plannedFy": line.planned_fy, "plannedWeek": line.planned_week}, frozenset({"plan-edit"}), cfg, as_of)
    assert (new["planned_fy"], new["planned_week"]) == (line.planned_fy, line.planned_week)


def test_first_plan_on_a_past_due_line_must_still_be_this_week_or_later():
    from datetime import date
    import pytest
    from fastapi import HTTPException
    from app.planning import calendar as cal
    from app.planning.config import get as planning_config
    from app.planning.models import LineSource, LineState, build_line
    from app.planning.services import check_edit
    cfg, as_of = planning_config(), date(2026, 9, 24)
    src = LineSource("1", "10", "1", "C", "C", "MMP", "M", "P", 1, "EA", 1.0, "INR", date(2026, 8, 3), delay_from_customer_week=True)
    line = build_line(src, LineState(), as_of, cfg)
    fy, week = cal.week_of(as_of)
    caps = frozenset({"plan-edit"})
    assert check_edit(line, {"plannedFy": fy, "plannedWeek": week}, caps, cfg, as_of)["planned_week"] == week
    with pytest.raises(HTTPException) as err:
        check_edit(line, {"plannedFy": fy, "plannedWeek": week - 1}, caps, cfg, as_of)
    assert err.value.status_code == 422


def test_lines_sort_by_customer_delivery_date_both_ways():
    from app.planning import lines as plan_lines
    from app.planning import services as svc
    ld = plan_lines.load("simulated")
    asc = svc.sort_lines(ld.lines, "deliveryDate:asc")
    desc = svc.sort_lines(ld.lines, "deliveryDate:desc")
    dates = [l.src.customer_delivery_date for l in asc]
    assert dates == sorted(dates) and dates[0] < dates[-1]
    assert [l.src.customer_delivery_date for l in desc] == sorted(dates, reverse=True)
