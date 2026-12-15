"""BigQuery source with a fake client: no network, no credentials."""

from datetime import date, datetime, timezone

import pytest
from fastapi import HTTPException

from app import config, data_source
from app.planning import bigquery_source as bq
from app.planning import lines as pl
from app.planning import config as pc

T1 = datetime(2026, 11, 5, 8, 0, tzinfo=timezone.utc)
T2 = datetime(2026, 11, 6, 8, 0, tzinfo=timezone.utc)

ROWS = [
    {"sales_order": "0000013962", "item": "000010", "schedule_line": "0001", "customer_id": "0000021150",
     "customer_name": "Acme", "department": "MMP", "material": "M1", "description": "Gear box", "unit": "ST",
     "customer_po": "PO-1", "repeat_order": "R", "order_qty": 10, "open_qty": 4, "unit_value_inr": 100,
     "customer_delivery_date": date(2026, 12, 1), "dispatch_date": None, "sap_overall_status": "B", "release_code": "PRC",
     "ready_qty": 3.5, "mrp_controller": "GB1"},
    {"sales_order": "0000013963", "item": "000010", "schedule_line": "0001", "customer_id": "9", "customer_name": None,
     "department": "MMP", "material": "M2", "description": None, "unit": "ST", "customer_po": "", "repeat_order": None,
     "order_qty": 1, "open_qty": 0, "unit_value_inr": 50.5, "customer_delivery_date": date(2026, 9, 1),
     "dispatch_date": date(2026, 9, 10), "sap_overall_status": "C", "release_code": None},
    {"sales_order": "0000013964", "item": "000010", "schedule_line": "0001", "customer_id": "9", "customer_name": "X",
     "department": "MMP", "material": "M3", "description": "d", "unit": "ST", "customer_po": None, "repeat_order": None,
     "order_qty": 1, "open_qty": 1, "unit_value_inr": 1, "customer_delivery_date": None, "dispatch_date": None,
     "sap_overall_status": "A", "release_code": "ZZ"},
]
ITEMS = [{"department": "MMP", "customer_id": "9", "sales_order": "0000013962", "sales_order_item": "000010",
          "billing_date": date(2026, 12, 2), "billed_qty": 2.0, "total_basic_inr": 200.0, "net_value_inr": 180.0}]
SALES = [{"department": "MMP", "billing_date": date(2026, 10, 3), "total_basic_inr": 1000.0, "net_value_inr": 900.0},
         {"department": "GEARS", "billing_date": date(2026, 10, 4), "total_basic_inr": 5.0, "net_value_inr": 4.0}]


class FakeClient:
    def __init__(self):
        self.queries, self.metadata_calls, self.modified, self.fail = [], 0, T1, False

    def get_table(self, name):
        self.metadata_calls += 1
        if self.fail:
            raise ConnectionError("secret-token-xyz unreachable")
        return type("T", (), {"modified": self.modified})()

    def query(self, sql, job_config=None, location=None):
        if self.fail:
            raise ConnectionError("down")
        if "v_billing_items" in sql and getattr(self, "no_items", False):
            raise RuntimeError("Not found: Table v_billing_items")
        self.queries.append((sql, job_config.maximum_bytes_billed, location))
        rows = (ROWS if "v_order_lines" in sql else SALES if "v_sales_daily" in sql else ITEMS if "v_billing_items" in sql
                else [{"built": T1}])
        return type("J", (), {"result": lambda self: rows})()


@pytest.fixture
def fake(monkeypatch):
    client = FakeClient()
    clock = {"t": 1000.0}
    monkeypatch.setattr(bq, "_now", lambda: clock["t"])
    bq.set_client_factory(lambda: client)
    bq.clear_cache()
    client.clock = clock
    yield client
    bq.set_client_factory(None)
    bq.clear_cache()


def test_mapping():
    lines = bq.map_rows(ROWS)
    assert len(lines) == 2  # the line without a delivery date is skipped
    a, b = lines
    assert (a.sales_order, a.item, a.schedule_line) == ("0000013962", "000010", "0001")
    assert (a.division, a.qty, a.open_qty, a.unit_price, a.currency) == ("MMP", 10.0, 4.0, 100.0, "INR")
    assert (a.value, a.open_value) == (1000.0, 400.0)
    assert (a.customer_po, a.repeat, a.initial_status, a.sap_status) == ("PO-1", "R", "production-pending", "B")
    assert b.customer_name == "9" and b.product == "M2" and b.customer_po is None and b.initial_status is None
    assert b.dispatch_date == date(2026, 9, 10) and b.open_qty == 0 and b.design_no is None


def test_first_load_reads_views_once_with_the_100mb_cap(fake):
    lines, unavailable, built, sales = bq.load()
    assert len(lines) == 2 and unavailable == ("designNo",) and built == T1
    assert sales.total(date(2026, 4, 1), date(2026, 11, 1), {"MMP"}, "total_basic") == 1000.0
    assert sales.total(date(2026, 4, 1), date(2026, 11, 1), {"MMP"}, "net") == 900.0
    assert sales.total(date(2026, 4, 1), date(2026, 11, 1), None, "total_basic") == 1005.0
    assert sales.items == [bq.BillingItem("MMP", "9", ("13962", "10"), date(2026, 12, 2), 2.0, 200.0, 180.0)]
    assert bq.item_key("13962", "10") == sales.items[0].order_item  # line ids and invoice lines meet on the same key
    assert len(fake.queries) == 4 and all(q[1] == 100 * 1024**2 and q[2] == config.BQ_LOCATION for q in fake.queries)
    assert all("vbak" not in q[0] and "vulcan_sap_qas_raw" not in q[0] for q in fake.queries)


def test_a_missing_billing_items_view_leaves_items_unknown(fake):
    fake.no_items = True
    lines, _, _, sales = bq.load()
    assert len(lines) == 2 and sales.items is None and sales.total(date(2026, 4, 1), date(2026, 11, 1), None, "net") == 904.0


def test_no_query_while_unchanged_and_metadata_only_every_minute(fake):
    bq.load()
    fake.metadata_calls, n = 0, len(fake.queries)
    bq.load()
    assert fake.metadata_calls == 0  # inside the 1-minute window: nothing at all
    fake.clock["t"] += 61
    bq.load()
    assert fake.metadata_calls == 1 and len(fake.queries) == n  # metadata says unchanged: no query


def test_reload_on_new_build(fake):
    bq.load()
    fake.modified = T2
    fake.clock["t"] += 61
    n = len(fake.queries)
    bq.load()
    assert len(fake.queries) == n + 4


def test_failure_keeps_last_good_data_and_does_not_advance(fake):
    _, _, built, _ = bq.load()
    fake.fail = True
    fake.clock["t"] += 61
    lines, _, built2, _ = bq.load()
    assert len(lines) == 2 and built2 == built
    fake.clock["t"] += 10
    fake.fail = False
    fake.modified = T2
    fake.clock["t"] += 61
    bq.load()  # recovers


def test_first_load_failure_is_a_readable_502_without_internals(fake):
    fake.fail = True
    with pytest.raises(HTTPException) as e:
        bq.load()
    assert e.value.status_code == 502 and "secret-token" not in e.value.detail and "BigQuery" in e.value.detail


def test_lines_merge_with_stored_state_and_currency(fake):
    from app.planning.repository import PlanningRepository  # noqa: F401
    loaded = pl.load("bigquery", repo=_Repo())
    assert loaded.source == "bigquery" and loaded.currency == "INR" and loaded.sales is not None
    by = {l.src.sales_order: l for l in loaded.lines}
    assert by["0000013962"].status == "production-pending"  # SAP release status (PRC, client 1 Dec 2026) as the starting status
    assert by["0000013963"].dispatched and by["0000013963"].status == "dispatched"


def test_stored_status_beats_sap_status(fake):
    from app.planning.models import LineState
    repo = _Repo({"0000013962/000010/0001": LineState(status="hold")})
    by = {l.src.sales_order: l for l in pl.load("bigquery", repo=repo).lines}
    assert by["0000013962"].status == "hold"


class _Repo:
    def __init__(self, states=None):
        self.states = states or {}

    def get_states(self, source):
        assert source == "bigquery"  # state is stored under the bigquery source
        return self.states


# ---- availability (4.1)
def test_bigquery_source_is_enabled_only_when_configured(monkeypatch):
    monkeypatch.setattr(config, "DATA_SOURCES", ["simulated", "bigquery"])
    monkeypatch.setattr(config, "USE_MOCK", False)
    monkeypatch.setattr(config, "BQ_PROJECT", "")
    off = data_source.enabled_sources()[1]
    assert off == {"id": "bigquery", "label": "SAP data (BigQuery)", "enabled": False, "reason": "BigQuery is not configured"}
    assert data_source.resolve("bigquery") == config.DEFAULT_DATA_SOURCE
    monkeypatch.setattr(config, "BQ_PROJECT", "p")
    monkeypatch.setattr(config, "BQ_LOCATION", "l")
    monkeypatch.setattr(config, "BQ_CORE_DATASET", "c")
    monkeypatch.setattr(config, "BQ_MART_DATASET", "m")
    assert data_source.enabled_sources()[1]["enabled"] is True and data_source.resolve("bigquery") == "bigquery"
    assert data_source.mode_label("bigquery") == "bigquery"
    monkeypatch.setattr(config, "USE_MOCK", True)
    assert data_source.enabled_sources()[1]["enabled"] is False and data_source.resolve("bigquery") == config.DEFAULT_DATA_SOURCE


def test_default_bigquery_must_be_listed_and_configured(monkeypatch):
    monkeypatch.setattr(config, "USE_MOCK", False)
    monkeypatch.setattr(config, "DEFAULT_DATA_SOURCE", "bigquery")
    monkeypatch.setattr(config, "DATA_SOURCES", ["simulated"])
    with pytest.raises(config.ConfigError, match="DEFAULT_DATA_SOURCE=bigquery.*DATA_SOURCES"):
        config.validate_data_sources()
    monkeypatch.setattr(config, "DATA_SOURCES", ["simulated", "bigquery"])
    monkeypatch.setattr(config, "BQ_PROJECT", "")
    with pytest.raises(config.ConfigError, match="BQ_PROJECT"):
        config.validate_data_sources()


def test_ready_qty_and_mrp_controller_are_read_and_missing_values_stay_none():
    lines = bq.map_rows(ROWS)
    assert (lines[0].ready_qty, lines[0].mrp_controller) == (3.5, "GB1")
    assert (lines[1].ready_qty, lines[1].mrp_controller) == (None, None)  # columns absent or empty
    assert "ready_qty, mrp_controller" in bq.ORDER_COLUMNS
