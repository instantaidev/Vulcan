"""The planning pages on the bigquery source (fake client): scope, open quantity, billing sales, status, freeze."""

import dataclasses
from datetime import date

import pytest

from app import config
from app.auth.container import set_container
from app.planning import bigquery_source as bq
from app.planning import calendar as cal
from app.planning import cli as plan_cli
from app.planning import lines as plan_lines
from tests.api_helpers import HEADERS, make_api
from tests.test_planning_api import client_for, get
from tests.test_planning_bigquery_source import ROWS, SALES, FakeClient

TODAY = date(2026, 11, 9)
GEARS_ROW = {**ROWS[0], "sales_order": "0000099999", "department": "GEARS", "customer_name": "Gear Customer"}


@pytest.fixture
def api(monkeypatch):
    plan_lines.forget_seeding()
    monkeypatch.setattr(config, "USE_MOCK", False)
    monkeypatch.setattr(config, "DATA_SOURCES", ["simulated", "bigquery"])
    for name, value in (("BQ_PROJECT", "p"), ("BQ_LOCATION", "l"), ("BQ_CORE_DATASET", "c"), ("BQ_MART_DATASET", "m")):
        monkeypatch.setattr(config, name, value)
    monkeypatch.setattr(cal, "as_of", lambda source=None: TODAY if (source or "bigquery") != "simulated" else date(2026, 9, 24))
    client = FakeClient()
    client.rows = ROWS + [GEARS_ROW]
    original = client.query

    def query(sql, job_config=None, location=None):
        job = original(sql, job_config=job_config, location=location)
        if "v_order_lines" in sql:
            return type("J", (), {"result": lambda self: client.rows})()
        return job

    client.query = query
    bq.set_client_factory(lambda: client)
    bq.clear_cache()
    a = make_api()
    a.add_user("ana@example.com", "mmp-planner", "Ana Planner")
    a.add_user("gus@example.com", "gears-planner", "Gus Planner")
    yield a
    bq.set_client_factory(None)
    bq.clear_cache()
    set_container(None)
    plan_lines.forget_seeding()


def test_planner_sees_only_their_department_in_rupees_with_open_quantity(api):
    c = client_for(api, "ana@example.com", source="bigquery")
    rows = get(c, "lines", pageSize=50).json()
    assert {l["division"] for l in rows["items"]} == {"MMP"}
    partial = next(l for l in rows["items"] if l["salesOrder"] == "0000013962")
    assert (partial["qty"], partial["openQty"], partial["value"], partial["totalPrice"], partial["currency"]) == (10, 4, 1000.0, 400.0, "INR")
    assert partial["status"] == "production-pending" and partial["lineId"] == "0000013962/000010/0001"
    assert not any(l["salesOrder"] == "0000013963" for l in rows["items"])  # completed in SAP (GBSTA C): not listed (R1)
    assert rows["totals"]["openQty"] == 4 and rows["totals"]["totalPrice"] == 400.0
    gus = client_for(api, "gus@example.com", source="bigquery")
    assert {l["division"] for l in get(gus, "lines", pageSize=50).json()["items"]} == {"GEARS"}


def test_sales_and_pending_come_from_billing_within_scope(api):
    c = client_for(api, "ana@example.com", source="bigquery")
    page = get(c, "opening").json()
    assert page["source"] == "bigquery" and page["currency"] == "INR"
    assert page["totalSalesTillDate"] == 1000.0  # MMP billing only; the GEARS 5.0 is not counted
    assert page["totalPendingSales"] == 400.0 + 0  # open value of the partial line (the closed line is dispatched)
    gus = client_for(api, "gus@example.com", source="bigquery")
    assert get(gus, "opening").json()["totalSalesTillDate"] == 5.0


def test_value_basis_changes_the_sales_figure(api, monkeypatch):
    real = plan_lines.planning_config()
    monkeypatch.setattr(plan_lines, "planning_config", lambda: dataclasses.replace(real, sales_value_basis="net"))
    c = client_for(api, "ana@example.com", source="bigquery")
    assert get(c, "opening").json()["totalSalesTillDate"] == 900.0


def test_simulated_sessions_are_unchanged(api):
    c = client_for(api, "ana@example.com", source="simulated")
    page = get(c, "opening").json()
    assert page["source"] == "simulated" and page["currency"] == "INR"
    r = get(c, "lines", pageSize=25)
    assert r.status_code == 200, r.text
    line = r.json()["items"][0]
    assert line["totalPrice"] == line["value"]


def test_edit_is_stored_under_bigquery_and_survives_a_rebuild(api):
    c = client_for(api, "ana@example.com", source="bigquery")
    line = "0000013962/000010/0001"
    r = c.patch(f"/api/planning/lines/{line}", json={"remarks": "Under Assembly", "expectedVersion": 0}, headers=HEADERS)
    assert r.status_code == 200, r.text
    assert api.c.planning.get_state("bigquery", line).remarks == "Under Assembly"
    assert api.c.planning.get_state("simulated", line) is None
    bq.clear_cache()  # a new build is loaded
    again = next(l for l in get(c, "lines", pageSize=50).json()["items"] if l["lineId"] == line)
    assert again["remarks"] == "Under Assembly"


def test_go_live_freeze_without_email(api):
    lines = []
    assert plan_cli.run(["freeze", "--month", "2026-11", "--source", "bigquery", "--no-email"], container=api.c, out=lines.append) == 0
    assert "Froze November 2026" in lines[0] and lines[-1] == "No emails sent (--no-email)."
    assert "2026-11" in api.c.planning.freezes("bigquery") and not api.c.planning.freezes("simulated").get("2026-11x")
    c = client_for(api, "ana@example.com", source="bigquery")
    page = get(c, "opening").json()
    assert page["frozenTargetCurrent"]["frozen"] is True
    # months never frozen show no efficiency
    assert [e["frozen"] for e in page["efficiency"] if e["month"] < "2026-11"] == [False] * 7
