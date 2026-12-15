"""Loader parts of the value/quantity efficiency (openspec efficiency-by-value-and-qty, tasks 1.1-1.3)."""

from datetime import date

from app.planning import bigquery_source as bq


def row(sl, open_qty, ready, delivery, status="A", order_type="ZOR1", item="10"):
    return {"sales_order": "13022", "item": item, "schedule_line": sl, "customer_id": "C", "customer_name": "C",
            "department": "MPD", "material": "M", "description": "d", "unit": "ST", "order_qty": 3, "open_qty": open_qty,
            "unit_value_inr": 100, "customer_delivery_date": delivery, "dispatch_date": None,
            "sap_overall_status": status, "release_code": None, "ready_qty": ready, "order_type": order_type}


def test_order_type_is_read_and_zfd_is_free_supply():
    a, b = bq.map_rows([row("1", 1, None, date(2026, 12, 1)), row("1", 1, None, date(2026, 12, 1), order_type="ZFD3", item="20")])
    assert a.order_type == "ZOR1" and not a.free_supply
    assert b.order_type == "ZFD3" and b.free_supply
    assert "order_type" in bq.ORDER_COLUMNS


def test_item_stock_is_split_over_schedule_lines_earliest_first():
    # EBEW says the item holds 2 ready; the view repeats 2 on every schedule line
    late, early = bq.map_rows([row("2", 2, 2, date(2026, 12, 20)), row("1", 1, 2, date(2026, 12, 5))])
    assert early.ready_qty == 1 and late.ready_qty == 1


def test_stock_never_exceeds_open_qty_and_completed_lines_get_none():
    done, open_ = bq.map_rows([row("1", 0, 3, date(2026, 12, 1), status="B"), row("2", 1, 3, date(2026, 12, 9))])
    assert done.ready_qty == 0 and open_.ready_qty == 1


def test_items_without_stock_figure_keep_none():
    (a,) = bq.map_rows([row("1", 1, None, date(2026, 12, 1))])
    assert a.ready_qty is None
