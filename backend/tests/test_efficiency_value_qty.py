"""metrics.efficiency_value_qty (openspec efficiency-by-value-and-qty, task 3.2): the worked example of the note to Dharmesh."""

from dataclasses import replace
from datetime import date

from app.planning import metrics as m
from app.planning.config import get as planning_config
from app.planning.models import LineSource, build_line
from app.planning.repository import BaselineLine

AS_OF = date(2026, 12, 15)


def line(lid, open_today, ready_today, price, completed=False, order_type="ZOR1"):
    src = LineSource(lid, "10", "1", "C", "C", "MMP", "M", "P", 10, "ST", price, "INR", date(2026, 12, 10),
                     dispatch_date=date(2026, 12, 5) if completed else None, sap_status="C" if completed else "A",
                     completed=completed, open_qty=open_today, ready_qty=ready_today, order_type=order_type)
    return build_line(src, None, AS_OF, planning_config())


def base(lid, open_f, ready_f, price, order_type="ZOR1"):
    return BaselineLine(lid, "MMP", "C", 2026, 50, open_f * price, open_f, ready_f, price, "A", order_type)


def setup():
    lines = [line("1", 0, 0, 400_000, completed=True),  # fully dispatched
             line("2", 8, 0, 50_000),                    # 2 of 10 dispatched
             line("3", 4, 1, 100_000),                   # made ready, not dispatched
             line("4", 1, 0, 200_000)]                   # ready at freeze, then dispatched
    bl = [base("1", 1, 0, 400_000), base("2", 10, 0, 50_000), base("3", 4, 0, 100_000), base("4", 2, 1, 200_000)]
    bl = [replace(b, line_id=l.line_id) for l, b in zip(lines, bl)]
    return bl, {l.line_id: l for l in lines}


def test_worked_example_gives_35_3_by_value_and_23_5_by_quantity():
    bl, by_id = setup()
    e = m.efficiency_value_qty(bl, by_id)
    assert e["plannedValue"] == 1_700_000 and e["achievedValue"] == 600_000
    assert e["valuePct"] == 35.3 and e["qtyPct"] == 23.5 and e["plannedQty"] == 17 and e["achievedQty"] == 4


def test_free_supply_is_left_out():
    bl, by_id = setup()
    zfd = line("9", 0, 0, 0, completed=True, order_type="ZFD1")
    bl.append(BaselineLine(zfd.line_id, "MMP", "C", 2026, 50, 0, 3, 0, 0, "A", "ZFD1"))
    by_id[zfd.line_id] = zfd
    e = m.efficiency_value_qty(bl, by_id)
    assert e["qtyPct"] == 23.5 and e["freeSupplyLines"] == 1 and e["lines"] == 4


def test_line_missing_in_sap_counts_nothing_but_stays_in_the_target():
    bl, by_id = setup()
    del by_id[bl[0].line_id]
    e = m.efficiency_value_qty(bl, by_id)
    assert e["plannedValue"] == 1_700_000 and e["achievedValue"] == 200_000


def test_achievement_stays_within_zero_and_open_at_freeze():
    l = line("5", 3, 0, 100)  # open went UP (order quantity raised) and no stock: never below 0
    a = m.line_achievement(BaselineLine(l.line_id, "MMP", "C", 2026, 50, 200, 2, 0, 100, "A", "ZOR1"), l)
    assert a.raw_qty == -1 and a.achieved_qty == 0
    l = line("6", 1, 5, 100)  # big stock on a small line: never more than open at freeze
    a = m.line_achievement(BaselineLine(l.line_id, "MMP", "C", 2026, 50, 200, 2, 0, 100, "A", "ZOR1"), l)
    assert a.achieved_qty == 2


def test_month_not_frozen_is_none_and_old_baselines_are_approximate():
    assert m.efficiency_value_qty(None, {}) is None
    l = line("7", 1, 0, 100)
    e = m.efficiency_value_qty([BaselineLine(l.line_id, "MMP", "C", 2026, 50, 300.0)], {l.line_id: l})
    assert e["approximate"] and e["plannedQty"] == 3 and e["achievedQty"] == 2
