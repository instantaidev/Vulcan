import pytest
from fastapi import HTTPException

from app import filters
from app.sources import billing, production_orders, sales_orders
from conftest import as_persona

SALES = "sales-manager"


def test_unknown_field_lists_allowed_fields(client):
    r = client.post("/api/query/orders", headers=as_persona(SALES),
                    json={"filters": [{"field": "password", "op": "eq", "value": "x"}]})
    assert r.status_code == 400
    assert "Allowed fields" in r.json()["detail"] and "customer" in r.json()["detail"]


def test_operator_not_allowed_for_field_type(client):
    r = client.post("/api/query/orders", headers=as_persona(SALES),
                    json={"filters": [{"field": "customer", "op": "gt", "value": "1"}]})
    assert r.status_code == 400 and "not allowed" in r.json()["detail"]


def test_raw_odata_is_rejected(client):
    r = client.post("/api/query/orders", headers=as_persona(SALES),
                    json={"filters": [{"field": "netAmount gt 1 or 1", "op": "eq", "value": 1}]})
    assert r.status_code == 400


def test_bad_values_are_rejected():
    with pytest.raises(HTTPException):
        filters.validate(sales_orders, [{"field": "netAmount", "op": "gt", "value": "lots"}])
    with pytest.raises(HTTPException):
        filters.validate(sales_orders, [{"field": "createdOn", "op": "eq", "value": "yesterday"}])
    with pytest.raises(HTTPException) as e:
        filters.validate(sales_orders, [{"field": "status", "op": "eq", "value": "Nope"}])
    assert "Open" in e.value.detail


def test_filters_work_in_memory(client):
    r = client.post("/api/query/orders", headers=as_persona(SALES), json={
        "filters": [{"field": "netAmount", "op": "gt", "value": 10000}, {"field": "status", "op": "eq", "value": "open"}],
        "top": 500}).json()
    assert r["total"] > 0 and all(x["netAmount"] > 10000 and x["status"] == "Open" for x in r["rows"])


def test_sorting(client):
    rows = client.post("/api/query/orders", headers=as_persona(SALES), json={
        "orderBy": {"column": "netAmount", "direction": "desc"}, "top": 20}).json()["rows"]
    amounts = [r["netAmount"] for r in rows]
    assert amounts == sorted(amounts, reverse=True)


def test_assistant_rows_are_capped_at_100(client):
    r = client.post("/api/query/orders", headers=as_persona(SALES), json={"top": 1000, "assistant": True}).json()
    assert r["returned"] == 100 and r["truncated"] is True and r["total"] > 100


def test_ui_rows_are_capped_at_500(client):
    r = client.post("/api/query/orders", headers=as_persona(SALES), json={"top": 1000}).json()
    assert r["returned"] == 500


def test_unknown_kpi_lists_valid_names(client):
    r = client.get("/api/kpi?name=bogus", headers=as_persona(SALES))
    assert r.status_code == 400 and "totalNetAmount" in r.json()["detail"]


# ------------------------------------------------------------------ OData builder
def test_odata_builder_for_sap_evaluable_filters():
    f = filters.validate(sales_orders, [
        {"field": "customer", "op": "eq", "value": "O'Neil"},
        {"field": "netAmount", "op": "between", "value": [100, 2500.5]},
        {"field": "createdOn", "op": "ge", "value": "2026-01-31"},
        {"field": "status", "op": "eq", "value": "Open"},
        {"field": "customer", "op": "contains", "value": "17"},
    ])
    assert filters.build_odata(sales_orders, f) == (
        "SoldToParty eq 'O''Neil' and (TotalNetAmount ge 100M and TotalNetAmount le 2500.5M)"
        " and CreationDate ge datetime'2026-01-31T00:00:00' and OverallSDProcessStatus eq 'A'"
        " and substringof('17',SoldToParty)")


def test_odata_builder_boolean_enum_and_derived_fields():
    f = filters.validate(billing, [{"field": "status", "op": "eq", "value": "Cancelled"}])
    assert filters.build_odata(billing, f) == "BillingDocumentIsCancelled eq true"
    # derived fields cannot be evaluated by SAP, so they are left for the in-memory pass
    f = filters.validate(production_orders, [{"field": "overdue", "op": "eq", "value": True},
                                             {"field": "plant", "op": "eq", "value": "1710"}])
    assert filters.build_odata(production_orders, f) == "ProductionPlant eq '1710'"
