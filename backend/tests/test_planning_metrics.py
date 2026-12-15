from datetime import date, timedelta

import pytest

from app.planning import calendar as cal
from app.planning import metrics as m
from app.planning.config import load_file
from app.planning.models import LineSource, LineState, build_line
from app.planning.repository import BaselineLine

CFG = load_file()
AS_OF = date(2026, 9, 24)  # ISO W39 (old financial-year W26)


def L(week, fy=2026):
    """The ISO (year, week) of an old financial-year week (W1 = the week of 1 April), as these cases were written."""
    return cal.week_of(date(fy, 4, 1) + timedelta(days=7 * (week - 1) + 2))


def mk(n, week=26, qty=1, price=100.0, dispatch=None, status=None, reason=None, division="MMP", customer="C1", fy=2026):
    y, w = L(week, fy)
    src = LineSource(sales_order=str(1000 + n), item="10", schedule_line="1", customer_id=customer, customer_name=customer,
                     division=division, material="m", product="p", qty=qty, unit="EA", unit_price=price, currency="INR",
                     customer_delivery_date=cal.week_start(y, w), dispatch_date=dispatch)
    return build_line(src, LineState(planned_fy=y, planned_week=w, status=status, delay_reason=reason), AS_OF, CFG)


def test_month_plan_uses_the_baseline_when_frozen():
    lines = [mk(1, week=28, price=100), mk(2, week=29, price=50)]  # October
    assert m.month_plan_value("2026-10", lines, None) == 150
    baseline = [BaselineLine("x", "MMP", "C1", *L(28), 400.0)]
    assert m.month_plan_value("2026-10", lines, baseline) == 400 and m.month_plan_lines("2026-10", lines, baseline) == 1
    assert m.month_plan_value("2026-11", lines, None) == 0


def test_quarter_and_fy_plan():
    lines = [mk(1, week=28, price=100), mk(2, week=45, price=70)]  # Oct (Q3), Jan 27 (Q4): W45 starts 3 Feb? check below
    q3 = m.quarter_plan(2026, 3, lines, {})
    assert q3 == 100
    assert m.fy_plan(2026, lines, {}) == pytest.approx(sum(l.value for l in lines))
    # a frozen month replaces its live value inside the quarter
    assert m.quarter_plan(2026, 3, lines, {"2026-10": [BaselineLine("a", "MMP", "C1", *L(28), 999.0)]}) == 999


def test_dispatched_windows_and_quarter_dates():
    assert m.quarter_dates(2026, 1) == (date(2026, 4, 1), date(2026, 6, 30))
    assert m.quarter_dates(2026, 4) == (date(2027, 1, 1), date(2027, 3, 31))
    lines = [mk(1, week=10, price=100, dispatch=date(2026, 6, 30)), mk(2, week=10, price=50, dispatch=date(2026, 7, 1)),
             mk(3, week=10, price=7)]
    assert m.quarter_dispatched(2026, 1, lines) == 100 and m.quarter_dispatched(2026, 2, lines) == 50
    assert m.dispatched_ytd(lines, 2026, AS_OF) == 150
    assert m.dispatched_ytd(lines, 2026, date(2026, 6, 30)) == 100


def test_year_on_year_only_when_previous_year_has_data():
    prev = mk(1, week=10, price=80, dispatch=date(2025, 6, 1), fy=2025)
    assert m.dispatched_ytd_previous([prev], 2026, AS_OF) == 80
    assert m.dispatched_ytd_previous([], 2026, AS_OF) is None
    assert m.dispatched_ytd_previous([], 2026, date(2028, 2, 29)) is None  # 29 Feb does not crash


def test_achievement():
    assert m.achievement(10.98, 15.16) == 72.4 and m.achievement(5, 0) == 0.0


def test_efficiency_against_the_baseline_20_lines_16_on_time():
    lines, baseline = [], []
    for i in range(20):
        frozen_week = 20                                   # W20 ends 2026-08-18... all frozen into W20
        end = cal.week_end(*L(frozen_week))
        if i < 16:
            l = mk(i, week=frozen_week, dispatch=end)      # shipped on the last day of the frozen week
        elif i < 18:
            l = mk(i, week=26, dispatch=date(2026, 9, 1))  # shipped late, and re-planned to W26 after the freeze
        else:
            l = mk(i, week=26)                             # still open, re-planned
        lines.append(l)
        baseline.append(BaselineLine(l.line_id, "MMP", "C1", *L(frozen_week), l.value))
    assert m.efficiency(baseline, {l.line_id: l for l in lines}) == 80.0


def test_efficiency_edge_cases():
    assert m.efficiency([], {}) is None
    b = [BaselineLine("gone/1/1", "MMP", "C1", *L(20), 10.0)]
    assert m.efficiency(b, {}) == 0.0  # a vanished line is not on time


def test_overdue_and_deadlines_risk():
    lines = [mk(1, week=25), mk(2, week=26), mk(3, week=27), mk(4, week=28), mk(5, week=25, dispatch=date(2026, 9, 20)),
             mk(6, week=27, status="ready"), mk(7, week=24, price=500)]
    assert {l.line_id for l in m.overdue_lines(lines)} == {"1001/10/1", "1007/10/1"}
    risk = m.deadlines_risk(lines, AS_OF)  # planned week <= 27, open, not ready
    assert [l.line_id for l in risk] == ["1007/10/1", "1001/10/1", "1002/10/1", "1003/10/1"]


def test_grace_and_clearance_exclusions():
    lines = [mk(1, week=25),  # 0.3 weeks late: within grace
             mk(2, week=20),  # counted
             mk(3, week=20, reason="customer-clearance"),  # not a production delay
             mk(4, week=20, reason="raw-material"),
             mk(5, week=24, dispatch=date(2026, 9, 1), reason="qa-rejection")]  # dispatched, was 3 weeks late? ends 15 Sep: shipped early
    counted = {l.line_id for l in m.counted_delays(lines)}
    assert counted == {"1002/10/1", "1004/10/1"}
    assert {l.line_id for l in m.open_delays(lines)} == counted
    assert m.value_at_risk(lines) == 200


def test_dispatched_late_period():
    late = mk(1, week=20, dispatch=date(2026, 9, 10), reason="raw-material")
    on_time = mk(2, week=20, dispatch=date(2026, 6, 1))
    outside = mk(3, week=10, dispatch=date(2026, 8, 1))
    got = m.dispatched_late([late, on_time, outside], date(2026, 9, 1), date(2026, 9, 30))
    assert [l.line_id for l in got] == ["1001/10/1"]


def test_delay_rate_and_average():
    lines = [mk(1, week=20), mk(2, week=20, dispatch=date(2026, 6, 1)), mk(3, week=26), mk(4, week=30), mk(5, week=22)]
    due = m.lines_due(lines, AS_OF)
    assert len(due) == 4 and m.delay_rate(lines, AS_OF) == 50.0  # lines 1 and 5 are counted delays of 4 due
    assert m.average_delay(lines) == round((lines[0].late_by_weeks + lines[4].late_by_weeks) / 2, 1)
    assert m.average_delay([mk(9, week=30)]) is None and m.delay_rate([], AS_OF) == 0.0


def test_top_reason_and_trend():
    # older delays (W20-21) are mostly design, recent ones (W23-25) mostly raw material, so raw material is rising
    lines = [mk(i, week=20, reason="design-hold") for i in range(1, 5)] + [mk(i, week=23, reason="raw-material") for i in range(10, 17)]
    cat, rising = m.top_reason(lines, AS_OF, CFG)
    assert cat == "raw-material" and rising is True
    older = [mk(i, week=20, reason="raw-material") for i in range(1, 8)] + [mk(i, week=24, reason="design-hold") for i in range(10, 13)]
    cat, rising = m.top_reason(older, AS_OF, CFG)
    assert cat == "raw-material" and rising is False
    assert m.top_reason([mk(1, week=20)], AS_OF, CFG) == (None, False)  # no reason set yet
    assert m.reason_counts([mk(1, week=20), mk(2, week=20, reason="logistics")], CFG) == {"none": 1, "mitigation": 1}


def test_average_delay_as_of_looks_back_a_week():
    from datetime import date
    from app.planning import lines as plan_lines
    from app.planning.repository import SqlitePlanningRepository
    from app.auth.adapters.sqlite_store import SqliteStore
    ld = plan_lines.load("simulated", repo=SqlitePlanningRepository(SqliteStore(":memory:")))
    counted = m.counted_delays([l for l in ld.lines if l.is_delayed])
    now = m.average_delay_as_of(counted, ld.as_of, ld.cfg.grace_weeks)
    before = m.average_delay_as_of(counted, date.fromordinal(ld.as_of.toordinal() - 7), ld.cfg.grace_weeks)
    assert now is not None and before is not None and before <= now
