"""Freeze quantities, the daily snapshot, the December fill-in and the comparison (efficiency-by-value-and-qty, 2.x / 4.1)."""

from datetime import date, datetime, timezone

import pytest

from app.auth.adapters.sqlite_store import SqliteStore
from app.planning import efficiency, freeze
from app.planning.config import get as planning_config
from app.planning.lines import Loaded
from app.planning.models import LineSource, LineState, build_line
from app.planning.repository import BaselineLine, SqlitePlanningRepository
from tests.fakes.bq_fake import FakeBackend
from app.planning.repository import BigQueryPlanningRepository

AS_OF = date(2026, 12, 3)


def src(sl, qty, open_qty, ready, price=1000.0, order_type="ZOR1", status="A", dispatch=None):
    return LineSource("13022", "10", sl, "C1", "Metso", "MPD", "M", "P", qty, "ST", price, "INR", date(2026, 12, 10),
                      dispatch_date=dispatch, sap_status=status, completed=status == "C", open_qty=open_qty, ready_qty=ready,
                      delay_from_customer_week=True, order_type=order_type)


def loaded(sources, built=datetime(2026, 12, 3, 4, 0, tzinfo=timezone.utc)):
    st = LineState(planned_fy=2026, planned_week=50)
    cfg = planning_config()
    return Loaded("bigquery", [build_line(s, st, AS_OF, cfg) for s in sources], AS_OF, built, (), cfg)


@pytest.fixture(params=["sqlite", "bigquery"])
def repo(request):
    efficiency.forget_snapshots()
    if request.param == "sqlite":
        return SqlitePlanningRepository(SqliteStore(":memory:"))
    return BigQueryPlanningRepository(FakeBackend())


def test_freeze_keeps_open_value_and_quantities(repo):
    ld = loaded([src("1", 10, 5, 2)])  # 5 of 10 supplied in earlier months
    lines = freeze.baseline_for(ld, "2026-12")
    repo.freeze("bigquery", "2026-12", lines, "2026-11-28T18:29:59+00:00", "test")
    (b,) = repo.baseline("bigquery", "2026-12")
    assert b.value == 5000 and b.open_qty == 5 and b.ready_qty == 2 and b.unit_price == 1000 and b.order_type == "ZOR1"


def test_snapshot_twice_a_day_keeps_one_row_per_line(repo):
    ld = loaded([src("1", 10, 5, 0)])
    repo.freeze("bigquery", "2026-12", freeze.baseline_for(ld, "2026-12"), "x", "test")
    assert efficiency.snapshot(repo, ld) == 1
    assert efficiency.snapshot(repo, ld) == 0  # same build: nothing to do
    later = loaded([src("1", 10, 3, 1)], built=datetime(2026, 12, 3, 9, 0, tzinfo=timezone.utc))
    assert efficiency.snapshot(repo, later) == 1
    (row,) = repo.daily("bigquery", "2026-12")
    assert row.snapshot_date == "2026-12-03" and row.open_qty == 3 and row.ready_qty == 1 and row.present


def test_backfill_fills_only_empty_fields(repo):
    repo.freeze("bigquery", "2026-12", [BaselineLine("0000013022/000010/0001", "MPD", "C1", 2026, 50, 10000.0),
                                        BaselineLine("done", "UNC", "C2", 2026, 49, 500.0, 9.0)], "x", "test")
    captured = {"lines": {"0000013022/000010/0001": {"open_qty": 4, "ready_qty": 1, "unit_price": 2500, "sap_status": "B",
                                                     "order_type": "ZFD1", "order_qty": 10, "completed": False},
                          "done": {"open_qty": 0, "ready_qty": 0, "unit_price": 50, "sap_status": "C", "order_type": "ZOR1",
                                   "order_qty": 10, "completed": True}}}
    assert efficiency.backfill(repo, "bigquery", "2026-12", captured) == 2
    a, d = sorted(repo.baseline("bigquery", "2026-12"), key=lambda b: b.line_id)
    assert (a.open_qty, a.ready_qty, a.unit_price, a.order_type) == (4, 1, 2500, "ZFD1")
    assert d.open_qty == 9 and d.ready_qty == 0.0 and d.sap_status == "A"  # stored open qty kept; completed: no stock
    assert efficiency.backfill(repo, "bigquery", "2026-12", captured) == 0


def test_compare_explains_each_difference(repo):
    ready = src("1", 2, 2, 1)                       # made ready, nothing dispatched
    late = src("2", 1, 0, 0, status="C", dispatch=date(2026, 12, 20))  # dispatched after its frozen week (W50)
    zfd = src("3", 1, 1, 0, order_type="ZFD1")
    ld = loaded([ready, late, zfd])
    repo.freeze("bigquery", "2026-12", [freeze.frozen_line(l, 2026, 50) for l in loaded([src("1", 2, 2, 0), src("2", 1, 1, 0), zfd]).lines],
                "x", "test")
    rows, totals = efficiency.compare(repo, ld, "2026-12")
    reasons = {r["scheduleLine"]: r["reason"] for r in rows}
    assert reasons == {"1": "ready-not-dispatched", "2": "dispatched-late", "3": "zfd-excluded"}
    total = totals[-1]
    assert total["oldPct"] == 0.0 and total["qtyPct"] == round(2 / 3 * 100, 1) and total["valuePct"] == round(2 / 3 * 100, 1)
    assert efficiency.compare_workbook(rows, totals)[:2] == b"PK"
