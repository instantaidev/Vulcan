"""The client's rules (meeting of 17 Nov 2026): open/completed from the SAP status, pending monthly sales = frozen target
- current monthly sales, and the 28th freeze of the pending list as it stood at the cutoff."""

from datetime import date, datetime, timezone

import pytest

from app.auth.adapters.sqlite_store import SqliteStore
from app.planning import bigquery_source as bq
from app.planning import calendar as cal
from app.planning import freeze, pages
from app.planning import lines as plan_lines
from app.planning import scheduler
from app.planning.config import get as planning_config
from app.planning.models import LineSource, LineState, build_line
from app.planning.repository import SqlitePlanningRepository
from app.planning import services as svc


def row(status, dispatch, open_qty=0, delivery=date(2026, 10, 1)):
    return {"sales_order": "1", "item": "10", "schedule_line": "1", "customer_id": "C", "customer_name": "C",
            "department": "MMP", "material": "M", "description": "d", "unit": "ST", "order_qty": 2, "open_qty": open_qty,
            "unit_value_inr": 10, "customer_delivery_date": delivery, "dispatch_date": dispatch,
            "sap_overall_status": status, "release_code": None}


@pytest.fixture
def repo():
    return SqlitePlanningRepository(SqliteStore(":memory:"))


# ------------------------------------------------------------------------------------------- open / completed
def test_open_or_completed_comes_from_the_sap_status_not_the_open_qty():
    billed_but_open, completed_unbilled, done = bq.map_rows([
        row("B", date(2026, 10, 5), open_qty=1), row("C", None), row("C", date(2026, 10, 9))])
    cfg, as_of = planning_config(), date(2026, 11, 19)
    assert billed_but_open.completed is False and billed_but_open.dispatch_date is None  # SAP still says open
    assert build_line(billed_but_open, None, as_of, cfg).open
    line = build_line(completed_unbilled, None, as_of, cfg)
    assert completed_unbilled.completed is True and line.dispatched and not line.open_delay
    assert line.late_by_weeks == 0.0  # judged at its planned week (the customer week here), not growing with today
    assert build_line(done, None, as_of, cfg).dispatch_date == date(2026, 10, 9)


def test_status_b_with_nothing_open_is_complete():
    """Dharmesh, 30 Nov 2026: order lists hold status A/B lines with open qty > 0. A delivered schedule line of a status B
    item (open qty 0) is complete and drops out of every list and the freeze."""
    (src,) = bq.map_rows([row("B", date(2026, 10, 5), open_qty=0)])
    line = build_line(src, None, date(2026, 11, 19), planning_config())
    assert src.completed is True and line.dispatched and not line.open and line.dispatch_date == date(2026, 10, 5)


def test_sources_without_a_status_keep_the_dispatch_date_rule():
    src = LineSource("1", "10", "1", "C", "C", "MMP", "M", "P", 1, "ST", 1.0, "INR", date(2026, 10, 1),
                     dispatch_date=date(2026, 10, 2))
    assert src.completed is None and src.is_completed
    assert build_line(src, None, date(2026, 11, 1), planning_config()).dispatched


# ------------------------------------------------------------------------------------------- pending monthly
def test_pending_monthly_is_frozen_target_minus_current_sales(repo):
    ld = plan_lines.load("simulated", repo=repo)
    cur = cal.month_of(ld.as_of)
    assert cur in repo.freezes("simulated")  # simulated data is frozen up to the current month
    c = pages.opening(ld, repo, svc.Scope(None), None)["cards"]
    target, sold = c["frozenTarget"]["target"], c["currentMonthly"]["value"]
    assert c["pendingMonthly"]["basis"] == "frozen-target-minus-sales"
    assert c["pendingMonthly"]["value"] == round(max(target - sold, 0), 2) == c["frozenTarget"]["remaining"]


def test_pending_monthly_is_zero_when_the_month_is_not_frozen(repo, monkeypatch):
    """Client, 26 Nov 2026: pending = frozen target - sales; an unfrozen month has a frozen target of 0."""
    ld = plan_lines.load("simulated", repo=repo)
    monkeypatch.setattr(pages, "baselines_for", lambda *a, **k: {ym: None for ym in a[2]})
    c = pages.opening(ld, repo, svc.Scope(None), None)["cards"]["pendingMonthly"]
    assert c["basis"] == "not-frozen" and c["target"] is None and c["value"] == 0


# ----------------------------------------------------------------------------------------------- the freeze
def _edit(repo, ld, line, week, at: datetime):
    """Store a re-plan with a chosen timestamp (edit_line always stamps 'now')."""
    base = LineState(**line.state.__dict__)
    old_week = None if line.state.planned_week is None else f"W{line.state.planned_week}"
    audit = [("planned_week", old_week, f"W{week}")]
    if line.state.planned_fy != line.planned_fy:
        audit.append(("planned_fy", line.state.planned_fy, line.planned_fy))
    repo.apply_edit(ld.source, line.line_id, base, line.state.version, {"planned_fy": line.planned_fy, "planned_week": week},
                    audit, "Ana", at.astimezone(timezone.utc).replace(microsecond=0).isoformat())


def test_cutoff_is_1159_pm_on_the_28th_india_time():
    assert freeze.cutoff_of("2026-12") == datetime(2026, 11, 28, 23, 59, 59, 999999, tzinfo=cal.IST)
    assert freeze.cutoff_of("2026-12").astimezone(timezone.utc).isoformat() == "2026-11-28T18:29:59.999999+00:00"


def test_a_late_freeze_takes_the_plan_as_it_stood_at_the_cutoff(repo):
    ld = plan_lines.load("simulated", repo=repo)
    ld.as_of = date(2026, 9, 30)  # the server was asleep on the 28th
    cutoff = freeze.cutoff_of("2026-10")
    moved_out, moved_in = [l for l in ld.lines if l.planned_month == "2026-10" and not l.dispatched][:2]
    november = next(l for l in ld.lines if l.planned_month == "2026-11" and not l.dispatched)
    _edit(repo, ld, moved_out, 45, datetime(2026, 9, 27, 12, tzinfo=cal.IST))  # before the cutoff: counts
    _edit(repo, ld, moved_in, 45, datetime(2026, 9, 29, 9, tzinfo=cal.IST))  # after the cutoff: undone
    _edit(repo, ld, november, moved_in.planned_week, datetime(2026, 9, 29, 0, 5, tzinfo=cal.IST))  # after: undone
    ld = plan_lines.load("simulated", repo=repo)
    ld.as_of = date(2026, 9, 30)
    ids = {b.line_id for b in freeze.baseline_for(ld, "2026-10", repo, cutoff)}
    assert moved_out.line_id not in ids and moved_in.line_id in ids and november.line_id not in ids
    frozen = next(b for b in freeze.baseline_for(ld, "2026-10", repo, cutoff) if b.line_id == moved_in.line_id)
    assert (frozen.planned_fy, frozen.planned_week) == (moved_in.planned_fy, moved_in.planned_week)


def test_a_line_no_user_had_planned_at_the_cutoff_is_not_frozen(repo):
    """Client, 26 Nov 2026: the target is what users planned, never a customer delivery week standing in for a plan."""
    ld = plan_lines.load("simulated", repo=repo)
    line = next(l for l in ld.lines if l.state.planned_week is None and not l.dispatched and l.planned_month == "2026-10")
    _edit(repo, ld, line, 50, datetime(2026, 9, 29, tzinfo=cal.IST))  # planned only after the cutoff
    ld = plan_lines.load("simulated", repo=repo)
    assert ld.by_id[line.line_id].planned_week == 50
    cutoff = freeze.cutoff_of("2026-10")
    assert freeze.planned_weeks_at(repo, ld, cutoff)[line.line_id] is None
    assert all(b.line_id != line.line_id for m in ("2026-10", "2026-12") for b in freeze.baseline_for(ld, m, repo, cutoff))


def test_the_frozen_list_holds_user_planned_pending_lines_only(repo):
    ld = plan_lines.load("simulated", repo=repo)
    day = cal.freeze_date_for("2026-10")
    ids = {b.line_id for b in freeze.baseline_for(ld, "2026-10")}
    in_month = [l for l in ld.lines if l.planned_month == "2026-10"]
    assert any(l.state.planned_week is None for l in in_month)  # the data has unplanned lines in that month
    for l in in_month:
        done_before = l.dispatched and (l.dispatch_date is None or l.dispatch_date < day)
        user_planned = l.state.planned_week is not None
        assert (l.line_id in ids) is (user_planned and not done_before)


def test_year_change_with_the_same_week_number_is_audited(repo):
    ld = plan_lines.load("simulated", repo=repo)
    line = next(l for l in ld.lines if not l.locked and l.state.version == 0)
    svc.edit_line(repo, ld, svc.Scope(None, frozenset({"plan-edit"}), "Ana"), line.line_id,
                  {"plannedFy": line.planned_fy + 1, "plannedWeek": line.planned_week}, 0, "Ana")
    fields = {e.field for e in repo.audit_entries("simulated", line.line_id)}
    assert "planned_fy" in fields


# ------------------------------------------------------------------------------------------------ scheduler
def test_scheduler_freezes_once_and_never_raises(repo, monkeypatch):
    class C:
        planning, sender, auditor = repo, None, None
    ld = plan_lines.load("simulated", repo=repo)
    ld.as_of = date(2026, 10, 29)
    monkeypatch.setattr(plan_lines, "load", lambda source, repo=None: ld)
    monkeypatch.setattr(freeze, "send_freeze_emails", lambda *a, **k: 0)
    first = scheduler.run_once(C(), ["simulated"])
    assert first[0].startswith("Froze November 2026") and "2026-11" in repo.freezes("simulated")
    assert scheduler.run_once(C(), ["simulated"]) == ["November 2026 is already frozen."]
    monkeypatch.setattr(plan_lines, "load", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down")))
    assert scheduler.run_once(C(), ["simulated"])[0].startswith("failed")


def test_freeze_sources_follow_the_switch(monkeypatch):
    from app import config
    monkeypatch.setattr(config, "allowed_data_sources", lambda: ["simulated", "bigquery"])
    monkeypatch.setenv("FREEZE_SCHEDULER", "on")
    assert config.freeze_sources() == ["bigquery"]
    monkeypatch.setenv("FREEZE_SCHEDULER", "off")
    assert config.freeze_sources() == []


def test_opening_lists_the_invoiced_sales_of_the_last_six_months(repo):
    ld = plan_lines.load("simulated", repo=repo)
    page = pages.opening(ld, repo, svc.Scope(None), None)
    cur = cal.month_of(ld.as_of)
    recent = page["recentSales"]
    assert [r["month"] for r in recent] == [cal.add_months(cur, -i) for i in range(5, -1, -1)]
    sales = pages.Sales(ld, pages.narrow(ld, svc.Scope(None)), svc.Scope(None))
    a, b = pages._month_bounds(cur)
    assert recent[-1]["value"] == sales.between(a, min(b, ld.as_of))
