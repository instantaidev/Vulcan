from datetime import date

import pytest

from app.planning import calendar as cal
from app.planning.config import load_file
from app.planning.models import LineSource, LineState, build_line, line_id, parse_line_id, to_dict

CFG = load_file()
AS_OF = date(2026, 9, 24)  # ISO W39: Mon 21 Sep - Sun 27 Sep


def src(**kw):
    base = dict(sales_order="45000982", item="010", schedule_line="1", customer_id="C1", customer_name="MPP Industries",
                division="MMP", material="M1", product="Insulated Panel V2", qty=1200, unit="Sq Ft", unit_price=1000,
                currency="INR", customer_delivery_date=date(2026, 10, 14))
    base.update(kw)
    return LineSource(**base)


def build(source=None, state=None):
    return build_line(source or src(), state, AS_OF, CFG)


def test_line_id_round_trip():
    assert line_id("45000982", "010", 1) == "45000982/010/1"
    assert parse_line_id("45000982/010/1") == ("45000982", "010", "1")
    for bad in ("a/b", "a//c", "", "a/b/c/d"):
        with pytest.raises(ValueError):
            parse_line_id(bad)


def test_defaults_without_state():
    l = build()
    assert (l.planned_fy, l.planned_week) == cal.week_of(date(2026, 10, 14)) == (2026, 42)
    assert l.status == "planned" and l.planned_month == "2026-10" and l.value == 1_200_000
    assert not l.dispatched and not l.locked and not l.overdue and l.late_by_weeks < 0


def test_dispatched_default_status():
    l = build(src(dispatch_date=date(2026, 9, 10), customer_delivery_date=date(2026, 9, 9)))
    assert l.status == "dispatched" and l.dispatched and l.locked


def test_stored_state_overrides_defaults():
    l = build(state=LineState(planned_fy=2026, planned_week=30, status="design", remarks="x", version=3))
    assert (l.planned_week, l.status) == (30, "design")


def test_late_by_weeks_and_grace():
    # planned week W38 ends Sunday 20 Sep: open at 24 Sep = 4 days late = 0.6 weeks
    l = build(state=LineState(planned_fy=2026, planned_week=38))
    assert cal.week_end(2026, 38) == date(2026, 9, 20) and l.late_by_weeks == 0.6
    assert l.is_delayed and l.within_grace and not l.counted_delay and l.overdue
    # 0.7 weeks late (5 days): within grace 1.0
    far = build_line(src(), LineState(planned_fy=2026, planned_week=38), date(2026, 9, 25), CFG)
    assert far.late_by_weeks == 0.7 and far.within_grace and not far.counted_delay
    # exactly one week: still within grace
    one = build_line(src(), LineState(planned_fy=2026, planned_week=38), date(2026, 9, 27), CFG)
    assert one.late_by_weeks == 1.0 and one.within_grace
    # beyond: counted
    two = build_line(src(), LineState(planned_fy=2026, planned_week=38), date(2026, 9, 28), CFG)
    assert two.late_by_weeks == 1.1 and not two.within_grace and two.counted_delay and two.open_delay


def test_dispatched_late_uses_the_dispatch_date():
    l = build(src(dispatch_date=date(2026, 9, 20)), LineState(planned_fy=2026, planned_week=35))  # ends Sun 30 Aug
    assert l.late_by_weeks == 3.0 and l.counted_delay and not l.open_delay and l.dispatched


def test_customer_clearance_is_never_counted():
    l = build(state=LineState(planned_fy=2026, planned_week=20, delay_reason="customer-clearance"))
    assert l.is_delayed and l.late_by_weeks > 3 and not l.counted_delay and not l.reason_counts
    assert to_dict(l, CFG)["notCounted"] == "Not counted (customer)"
    l2 = build(state=LineState(planned_fy=2026, planned_week=20, delay_reason="raw-material"))
    assert l2.counted_delay and to_dict(l2, CFG)["notCounted"] is None


def test_a_line_without_a_reason_counts():
    assert build(state=LineState(planned_fy=2026, planned_week=20)).counted_delay


def test_lock_rules():
    # client, 1 Dec 2026: only completed lines lock; an open line whose week has passed can be moved forward
    assert not build(state=LineState(planned_fy=2026, planned_week=38)).locked   # week ended before W39, still open
    assert build(src(dispatch_date=date(2026, 9, 1)), LineState(planned_fy=2026, planned_week=38)).locked
    assert not build(state=LineState(planned_fy=2026, planned_week=39)).locked   # the current week
    assert not build(state=LineState(planned_fy=2026, planned_week=40)).locked


def test_overdue_requires_open_and_week_ended():
    assert build(state=LineState(planned_fy=2026, planned_week=38)).overdue
    assert not build(state=LineState(planned_fy=2026, planned_week=39)).overdue
    assert not build(src(dispatch_date=date(2026, 9, 1)), LineState(planned_fy=2026, planned_week=20)).overdue


def test_customer_slip_is_planned_minus_delivery_week():
    l = build(state=LineState(planned_fy=2026, planned_week=44))  # delivery week 42
    assert l.customer_slip_weeks == 2


def test_to_dict_shape_and_unavailable_fields():
    l = build_line(src(design_no=None, repeat=None), LineState(version=2, updated_by="Ana", remarks="hi",
                                                              communicated_fy=2026, communicated_week=39),
                   AS_OF, CFG, unavailable=("designNo", "repeat"))
    d = to_dict(l, CFG)
    assert d["lineId"] == "45000982/010/1" and d["plannedWeekLabel"] == "W42" and d["plannedMonth"] == "2026-10"
    assert d["designNo"] is None and d["unavailableFields"] == ["designNo", "repeat", "customerPo"]  # no PO on this source line
    assert d["statusLabel"] == "PLANNED" and d["version"] == 2 and d["communicatedWeek"] == "W39"
    assert d["customerDeliveryDate"] == "2026-10-14" and d["dispatchDate"] is None
    assert d["plannedWeekStart"] == "2026-10-12" and d["plannedWeekEnd"] == "2026-10-18"  # Monday to Sunday


def test_open_quantity_and_customer_po_in_dict():
    open_line = build_line(src(customer_po="PO-45872"), LineState(), AS_OF, CFG)
    d = to_dict(open_line, CFG)
    assert d["customerPo"] == "PO-45872" and "customerPo" not in d["unavailableFields"]
    assert d["openQty"] == d["qty"] and d["openQty"] > 0
    done = build_line(src(dispatch_date=date(2026, 10, 1), customer_po="PO-1"), LineState(), AS_OF, CFG)
    assert to_dict(done, CFG)["openQty"] == 0


def test_grace_label_in_dict():
    l = build_line(src(), LineState(planned_fy=2026, planned_week=38), date(2026, 9, 25), CFG)
    assert to_dict(l, CFG)["notCounted"] == "Not counted (within 1 week)"


# ------------------------------------------------- delay against the customer's delivery DATE (bigquery source)
# The client's rule (17 Nov 2026): an open order is delayed once its required delivery date is more than a week before
# today; the planned week does not matter. Completed orders keep (dispatch date - delivery date).
def delay_case(delivery_week, planned, today, dispatched=None, fy=2026):
    s = src(customer_delivery_date=cal.week_start(fy, delivery_week), delay_from_customer_week=True,
            dispatch_date=cal.week_start(fy, dispatched) if dispatched else None)
    state = LineState(planned_fy=fy, planned_week=planned)
    return build_line(s, state, cal.week_start(fy, today), CFG)


@pytest.mark.parametrize("planned,today,dispatched,delay,delayed,counted", [
    (34, 32, None, 2, True, True),    # re-planned later: only today vs the delivery date counts
    (30, 32, None, 2, True, True),    # past due
    (30, 30, None, 0, False, False),  # due this week
    (34, 30, None, 0, False, False),  # planned after the delivery date, which has not passed: not a delay yet
    (30, 31, None, 1, True, False),   # exactly one week: shown, not counted
    (28, 27, None, -3, False, False),  # delivery date still ahead
    (30, 35, 33, 3, True, True),      # shipped late: fixed once shipped
    (34, 35, 28, -2, False, False),   # shipped early
])
def test_delay_against_the_customer_delivery_date(planned, today, dispatched, delay, delayed, counted):
    l = delay_case(30, planned, today, dispatched)
    assert l.late_by_weeks == delay and l.is_delayed is delayed and l.counted_delay is counted
    if dispatched:  # shipping fixes the number: it does not grow with time
        assert delay_case(30, planned, today + 10, dispatched).late_by_weeks == delay


def test_an_open_order_counts_from_the_eighth_day():
    delivery = date(2026, 11, 2)
    s = src(customer_delivery_date=delivery, delay_from_customer_week=True)
    assert not build_line(s, LineState(), date(2026, 11, 9), CFG).counted_delay  # 7 days late
    assert build_line(s, LineState(), date(2026, 11, 10), CFG).counted_delay  # 8 days late


def test_delay_across_a_financial_year_boundary():
    s = src(customer_delivery_date=date(2027, 3, 25), delay_from_customer_week=True)
    l = build_line(s, LineState(planned_fy=2027, planned_week=3), date(2027, 4, 22), CFG)
    assert l.late_by_weeks == 4.0 and l.counted_delay


def test_without_the_flag_the_old_formula_is_unchanged():
    s = src(customer_delivery_date=cal.week_start(2026, 20))
    off = build_line(s, LineState(planned_fy=2026, planned_week=22), AS_OF, CFG)
    assert off.late_by_weeks == round((AS_OF - cal.week_end(2026, 22)).days / 7, 1)
    assert off.is_delayed and off.counted_delay


def test_register_lists_future_planned_and_old_open_delays_for_flagged_lines():
    from app.planning import pages
    from app.planning.lines import Loaded
    from app.planning.services import Filters, Scope
    asof = date(2026, 11, 9)
    wk = cal.week_of(asof)[1]
    old = src(sales_order="1", customer_delivery_date=date(2024, 3, 1), delay_from_customer_week=True)
    future = src(sales_order="2", customer_delivery_date=cal.week_start(2026, wk - 3), delay_from_customer_week=True)
    fut_state = LineState(planned_fy=2027, planned_week=20)  # May 2027: a later financial year's month
    lines = [build_line(old, None, asof, CFG), build_line(future, fut_state, asof, CFG)]
    loaded = Loaded("bigquery", lines, asof, None, (), CFG)
    got = pages.register_lines(loaded, Scope(None), Filters(), cal.fy_of(asof), None)
    assert {l.src.sales_order for l in got} == {"1", "2"}


def test_real_data_line_without_a_plan_shows_not_planned_and_years():
    line = build_line(src(delay_from_customer_week=True), LineState(), AS_OF, CFG)
    d = to_dict(line, CFG)
    assert d["notPlanned"] is True and d["plannedWeekDisplay"] == "Not planned"
    assert d["customerDeliveryWeekDisplay"] == "W42 2026"  # ISO week with its calendar year


def test_entered_plan_shows_week_with_its_year():
    d = to_dict(build_line(src(delay_from_customer_week=True), LineState(planned_fy=2026, planned_week=39), AS_OF, CFG), CFG)
    assert d["notPlanned"] is False and d["plannedWeekDisplay"] == "W39 2026"


def test_simulated_lines_are_never_marked_not_planned():
    assert to_dict(build_line(src(), LineState(), AS_OF, CFG), CFG)["notPlanned"] is False


PAST = dict(delay_from_customer_week=True, customer_delivery_date=date(2026, 8, 3))


def test_unplanned_past_due_real_line_is_open_to_a_first_plan():
    assert build_line(src(**PAST), LineState(), AS_OF, CFG).locked is False


def test_planned_real_line_stays_movable_after_its_week_has_passed():
    assert build_line(src(**PAST), LineState(planned_fy=2026, planned_week=20), AS_OF, CFG).locked is False


def test_shipped_real_line_without_a_plan_stays_locked():
    assert build_line(src(dispatch_date=date(2026, 8, 5), **PAST), LineState(), AS_OF, CFG).locked is True


def test_simulated_past_open_line_can_be_planned():
    assert build_line(src(customer_delivery_date=date(2026, 8, 3)), LineState(), AS_OF, CFG).locked is False
