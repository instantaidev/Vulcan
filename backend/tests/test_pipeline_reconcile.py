from datetime import date

import openpyxl

from app.pipeline import reconcile as rc
from app.pipeline.settings import PipelineSettings

ENV = {"BQ_PROJECT": "p", "BQ_LOCATION": "l", "BQ_RAW_DATASET": "r", "BQ_CORE_DATASET": "c", "BQ_MART_DATASET": "m"}


def order_file(tmp_path, qty=2, open_=2, delivery=date(2026, 12, 1), value=500.0, release="PRC"):
    wb = openpyxl.Workbook()
    ws = wb.active
    for _ in range(3):
        ws.append([None] * 60)
    row = [None] * 60
    row[rc.O_MRP], row[rc.O_SO], row[rc.O_ITEM], row[rc.O_SCH] = "MMP", "0000013962", "10", "1"
    row[rc.O_QTY], row[rc.O_OPEN], row[rc.O_DELIVERY], row[rc.O_VALUE_INR], row[rc.O_RELEASE] = qty, open_, delivery, value, release
    row[rc.O_DESC], row[rc.O_CUSTOMER] = "d", "c"
    ws.append(row)
    p = tmp_path / "o.xlsx"
    wb.save(p)
    return p


def db_row(**kw):
    base = dict(sales_order="0000013962", item="000010", schedule_line="0001", order_qty=2, open_qty=2,
                customer_delivery_date=date(2026, 12, 1), open_value_inr=500.0, release_code="PRC", mrp_controller="MMP",
                description="d", customer_name="c")
    return {**base, **kw}


def test_orders_match_with_positional_columns(tmp_path):
    rep = rc.compare_orders(rc.read_orders(order_file(tmp_path)), [db_row()])
    assert rep.ok and (rep.matched, rep.total) == (1, 1) and rep.info == {}


def test_mismatch_lists_document_item_and_field_but_no_names(tmp_path):
    rep = rc.compare_orders(rc.read_orders(order_file(tmp_path)), [db_row(open_qty=1, customer_delivery_date=date(2026, 12, 2))])
    assert not rep.ok and rep.matched == 0
    assert ("0000013962/000010/0001", "open quantity") in rep.mismatches and ("0000013962/000010/0001", "delivery date") in rep.mismatches
    assert "customer" not in rc.format_report(rep).lower().replace("customer name differs", "")


def test_missing_line_and_release_difference(tmp_path):
    rep = rc.compare_orders(rc.read_orders(order_file(tmp_path)), [])
    assert rep.missing == ["0000013962/000010/0001"]
    rep = rc.compare_orders(rc.read_orders(order_file(tmp_path, release="RM")), [db_row()])
    assert rep.ok and rep.info == {"release status differs": 1}


def test_bills_are_summed_per_bill_and_tolerate_rounding():
    report = [{"doc": "0091", "so": "1", "material": "A", "basic": 100.0, "net": 99.6, "qty": 6.0}]
    db = [{"billing_doc": "0091", "sales_order": "1", "material": "A", "billed_qty": 4, "net_value_doc": 60.0, "total_basic_inr": 60.4},
          {"billing_doc": "0091", "sales_order": "1", "material": "B", "billed_qty": 2, "net_value_doc": 39.6, "total_basic_inr": 39.6}]
    assert rc.compare_billing(report, db).ok
    db[1]["billed_qty"] = 3
    assert ("0091", "quantity") in rc.compare_billing(report, db).mismatches


def test_non_numeric_ids_are_never_sent_to_the_query():
    assert rc._ids(["0000013962", "1' OR 1=1 --", "", None]) == ["0000013962"]


def test_exit_code_follows_the_result(tmp_path, monkeypatch):
    for k, v in ENV.items():
        monkeypatch.setenv(k, v)

    class WH:
        def query(self, sql):
            return [db_row()] if "fct_order_line" in sql else []

    class Args:
        orders = str(order_file(tmp_path))
        billing = str(tmp_path / "b.xlsx")

    wb = openpyxl.Workbook()
    wb.active.title = "Sheet1"
    wb.active.append(["h"]); wb.active.append(["h"])
    wb.save(Args.billing)
    assert rc.cmd_reconcile(Args, WH()) == 0
