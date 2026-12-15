"""Each directory member sees only their departments on the bigquery source (fake client, 5 departments).

Covers every page, the Excel/CSV exports, the PDF and the summary email body, for a one-department member (DAC),
a two-department member (PNB + UNC), a member whose second department has no lines (TRD + BHT) and a planner with
no departments at all."""

import io
import json
from datetime import date

import pytest
from openpyxl import load_workbook
from pypdf import PdfReader

from app import config
from app.auth.container import set_container
from app.planning import bigquery_source as bq
from app.planning import calendar as cal
from app.planning import lines as plan_lines
from app.planning import report_pdf as rp
from app.planning import summary_email
from app.planning.services import Scope
from tests.api_helpers import make_api
from tests.test_planning_api import client_for, get
from tests.test_planning_bigquery_source import FakeClient

TODAY = date(2026, 11, 9)
DEPTS = {"MMP": 1000.0, "DAC": 2000.0, "PNB": 300.0, "UNC": 40.0, "TRD": 5.0}


def rows_for(dept: str, n: int):
    base = {"sales_order": f"00001{n}000", "item": "000010", "schedule_line": "0001", "customer_id": f"CUST{dept}",
            "customer_name": f"Customer {dept}", "department": dept, "material": f"M-{dept}", "description": f"Part {dept}",
            "unit": "ST", "customer_po": f"PO-{dept}", "repeat_order": "R", "order_qty": 10, "open_qty": 10,
            "unit_value_inr": 100, "dispatch_date": None, "sap_overall_status": "A", "release_code": None}
    late = {**base, "customer_delivery_date": date(2026, 9, 1)}  # open and past due: a delay
    soon = {**base, "item": "000020", "customer_delivery_date": date(2026, 12, 15)}
    return [late, soon]


ROWS = [r for i, d in enumerate(DEPTS) for r in rows_for(d, i)]
SALES = [{"department": d, "billing_date": date(2026, 10, 3), "total_basic_inr": v, "net_value_inr": v * 0.9}
         for d, v in DEPTS.items()]


@pytest.fixture
def api(monkeypatch):
    plan_lines.forget_seeding()
    monkeypatch.setattr(config, "USE_MOCK", False)
    monkeypatch.setattr(config, "DATA_SOURCES", ["simulated", "bigquery"])
    for name, value in (("BQ_PROJECT", "p"), ("BQ_LOCATION", "l"), ("BQ_CORE_DATASET", "c"), ("BQ_MART_DATASET", "m")):
        monkeypatch.setattr(config, name, value)
    monkeypatch.setattr(cal, "as_of", lambda source=None: TODAY if (source or "bigquery") != "simulated" else date(2026, 9, 24))
    client = FakeClient()

    def query(sql, job_config=None, location=None):
        rows = ROWS if "v_order_lines" in sql else SALES if "v_sales_daily" in sql else [{"built": client.modified}]
        return type("J", (), {"result": lambda self: rows})()

    client.query = query
    bq.set_client_factory(lambda: client)
    bq.clear_cache()
    a = make_api()
    for email, name, depts in (("dac@viecl.com", "Siddharth", ["DAC"]), ("pu@viecl.com", "Gaurav Rana", ["PNB", "UNC"]),
                               ("tb@viecl.com", "Gaurav Thakur", ["TRD", "BHT"]), ("mmp@viecl.com", "Mitul", ["MMP"])):
        a.add_user(email, "department-planner", name, scope={"divisions": depts}, source="directory",
                   directory_departments=depts)
    a.add_user("none@viecl.com", "department-planner", "No Depts")
    a.add_user("admin@viecl.com", "department-admin", "Admin")
    yield a
    bq.set_client_factory(None)
    bq.clear_cache()
    set_container(None)
    plan_lines.forget_seeding()


def session(api, email):
    return client_for(api, email, source="bigquery")


def others(mine):
    return [d for d in DEPTS if d not in mine]


def assert_only(text, mine, present=True):
    for d in mine:
        if present and d in DEPTS:
            assert f"Customer {d}" in text, f"{d} missing"
    for d in others(mine):
        assert f"Customer {d}" not in text and f"PO-{d}" not in text and f"M-{d}" not in text, f"{d} leaked"


CASES = [("dac@viecl.com", ["DAC"]), ("pu@viecl.com", ["PNB", "UNC"]), ("tb@viecl.com", ["TRD", "BHT"]), ("mmp@viecl.com", ["MMP"])]


@pytest.mark.parametrize("email,mine", CASES)
def test_context_lists_exactly_the_members_departments(api, email, mine):
    ctx = get(session(api, email), "context").json()
    assert [d["id"] for d in ctx["divisions"]] == mine
    assert {c["name"] for c in ctx["customers"]} == {f"Customer {d}" for d in mine if d in DEPTS}
    assert all("dataNote" in d for d in ctx["divisions"])
    assert {d["id"]: d["lineCount"] for d in ctx["divisions"]} == {d: (2 if d in DEPTS else 0) for d in mine}


@pytest.mark.parametrize("email,mine", CASES)
def test_every_page_contains_only_their_departments(api, email, mine):
    c = session(api, email)
    for path, params in (("lines", {"pageSize": 100}), ("delays", {"pageSize": 100}), ("delays/by-customer", {}),
                         ("opening", {}), ("reports", {}), ("overview", {})):
        r = get(c, path, **params)
        assert r.status_code == 200, (path, r.text)
        assert_only(json.dumps(r.json()), mine, present=path in ("lines", "delays"))


@pytest.mark.parametrize("email,mine", CASES)
def test_sales_and_lines_match_the_departments(api, email, mine):
    c = session(api, email)
    expected_sales = sum(DEPTS.get(d, 0.0) for d in mine)
    assert get(c, "opening").json()["totalSalesTillDate"] == expected_sales
    items = get(c, "lines", pageSize=100).json()["items"]
    assert {l["division"] for l in items} <= set(mine) and len(items) == 2 * len([d for d in mine if d in DEPTS])
    delays = get(c, "delays", pageSize=100).json()
    assert delays["total"] == len([d for d in mine if d in DEPTS]) if "total" in delays else True


@pytest.mark.parametrize("email,mine", CASES)
def test_exports_contain_only_their_departments(api, email, mine):
    c = session(api, email)
    for path in ("lines", "delays"):
        x = get(c, path, format="xlsx")
        assert x.status_code == 200
        ws = load_workbook(io.BytesIO(x.content)).active
        text = "\n".join(str(v) for row in ws.iter_rows(values_only=True) for v in row if v is not None)
        assert_only(text, mine)
        csv = get(c, path, format="csv")
        assert_only(csv.text, mine)


@pytest.mark.parametrize("email,mine", CASES)
def test_pdf_and_summary_email_preview_contain_only_their_departments(api, email, mine):
    user = api.c.store.users.get_by_email(email)
    from app.auth.deps import persona_for
    scope = Scope.of(persona_for(user, api.c))
    from app import data_source
    token = data_source.bind("bigquery")
    try:
        loaded = plan_lines.load()
        repo = plan_lines.repository()
        for screen in ("sales-summary", "sales-plan", "delays"):
            q = rp.parse_query(screen, "month" if screen == "sales-plan" else None, {})
            pdf = rp.build_pdf(loaded, repo, scope, q)
            text = "\n".join(p.extract_text() for p in PdfReader(io.BytesIO(pdf.data)).pages)
            assert_only(text, mine, present=False)
            subject, body, html = summary_email.build(loaded, repo, scope, q, user.display_name)
            assert_only(subject + body + html, mine, present=False)
    finally:
        data_source.reset(token)


def test_another_departments_data_cannot_be_requested_by_division_or_customer(api):
    c = session(api, "mmp@viecl.com")
    assert get(c, "lines", division="DAC", pageSize=100).json()["items"] == []
    assert get(c, "lines", customer="CUSTDAC", pageSize=100).json()["items"] == []
    assert get(c, "delays", division="DAC", pageSize=100).status_code == 200
    assert_only(json.dumps(get(c, "delays", division="DAC", pageSize=100).json()), ["MMP"], present=False)


def test_planner_with_no_departments_sees_nothing(api):
    c = session(api, "none@viecl.com")
    ctx = get(c, "context").json()
    assert ctx["divisions"] == [] and ctx["customers"] == []
    assert get(c, "lines", pageSize=100).json()["items"] == []
    page = get(c, "opening").json()
    assert page["totalSalesTillDate"] == 0
    assert_only(json.dumps(get(c, "delays", pageSize=100).json()), [])
    assert_only(json.dumps(get(c, "delays/by-customer").json()), [])


def test_admin_still_sees_every_department_with_data(api):
    c = session(api, "admin@viecl.com")
    assert {d["id"] for d in get(c, "context").json()["divisions"]} == set(DEPTS)
    assert get(c, "opening").json()["totalSalesTillDate"] == sum(DEPTS.values())


def test_a_planner_cannot_edit_a_line_of_another_department(api):
    c = session(api, "mmp@viecl.com")
    r = c.patch("/api/planning/lines/00001" + "1000/000010/0001", json={"expectedVersion": 0, "remarks": "Hold"},
                headers={"X-Requested-With": "fetch"})
    assert r.status_code in (403, 404)
