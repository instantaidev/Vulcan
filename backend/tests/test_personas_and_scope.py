from app.sources import production_orders
from conftest import as_persona

SALES, FINANCE, PROD = "sales-manager", "finance-controller", "production-manager"


# ------------------------------------------------------------ persona resolution
def test_persona_catalog_is_public_fields_only(client):
    personas = client.get("/api/personas").json()
    assert {p["id"] for p in personas} == {SALES, FINANCE, PROD, "mmp-planner", "gears-planner", "department-admin", "department-planner", "management"}
    for p in personas:
        assert set(p) == {"id", "name", "role", "initials", "description", "home"}


def test_missing_persona_is_401(client):
    assert client.get("/api/dashboard").status_code == 401
    assert client.post("/api/query/orders", json={}).status_code == 401


def test_unknown_persona_is_401(client):
    r = client.get("/api/dashboard", headers=as_persona("hacker"))
    assert r.status_code == 401 and "hacker" in r.json()["detail"]


def test_me_lists_only_own_views(client):
    me = client.get("/api/me", headers=as_persona(FINANCE)).json()
    assert [v["id"] for v in me["views"]] == ["revenue-overview", "billing-documents"]
    assert "query_billing" in me["tools"] and "query_orders" not in me["tools"]


def test_health_needs_no_persona(client):
    assert client.get("/api/health").json() == {"ok": True, "mode": "simulated"}


# ---------------------------------------------------------------- data scope
def test_production_manager_only_sees_own_plant(client):
    r = client.post("/api/query/production-orders", headers=as_persona(PROD), json={"top": 500}).json()
    assert r["total"] > 0 and {x["plant"] for x in r["rows"]} == {"1710"}


def test_scope_cannot_be_widened_by_filters(client):
    r = client.post("/api/query/production-orders", headers=as_persona(PROD),
                    json={"filters": [{"field": "plant", "op": "eq", "value": "1010"}]}).json()
    assert r["total"] == 0 and r["rows"] == []
    r = client.post("/api/query/production-orders", headers=as_persona(PROD),
                    json={"filters": [{"field": "plant", "op": "ne", "value": "1710"}]}).json()
    assert r["total"] == 0


def test_record_outside_scope_is_404(client):
    rows = production_orders.fetch(1000)
    other = next(r for r in rows if r["plant"] == "1010")["order"]
    own = next(r for r in rows if r["plant"] == "1710")["order"]
    assert client.get(f"/api/records/production-order/{other}", headers=as_persona(PROD)).status_code == 404
    assert client.get(f"/api/records/production-order/{own}", headers=as_persona(PROD)).status_code == 200


def test_persona_cannot_query_other_personas_entities(client):
    assert client.post("/api/query/orders", headers=as_persona(PROD), json={}).status_code == 403
    assert client.post("/api/query/billing", headers=as_persona(SALES), json={}).status_code == 403
    assert client.get("/api/records/billing-document/90000000", headers=as_persona(PROD)).status_code == 403


def test_persona_cannot_open_other_dashboards(client):
    assert client.get("/api/dashboard?view=revenue-overview", headers=as_persona(PROD)).status_code == 403


def test_all_personas_dashboards_render(client):
    for persona, views in {SALES: ["sales-overview", "customers"], FINANCE: ["revenue-overview"],
                           PROD: ["production-overview"]}.items():
        for view in views:
            r = client.get(f"/api/dashboard?view={view}", headers=as_persona(persona))
            assert r.status_code == 200 and r.json()["mode"] == "simulated", (persona, view)


def test_table_view_has_no_dashboard_payload(client):
    assert client.get("/api/dashboard?view=orders", headers=as_persona(SALES)).status_code == 400


def test_dashboard_kpi_matches_kpi_tool(client):
    """The assistant's number must equal the number on screen."""
    h = as_persona(PROD)
    dash = client.get("/api/dashboard", headers=h).json()["kpis"]
    for name in ("overdueOrders", "openOrders", "yieldPct"):
        assert client.get(f"/api/kpi?name={name}", headers=h).json()["value"] == dash[name]


def test_overdue_rule(client):
    rows = client.post("/api/query/production-orders", headers=as_persona(PROD),
                       json={"filters": [{"field": "overdue", "op": "eq", "value": True}], "top": 500}).json()["rows"]
    assert rows and all(r["status"] != "Completed" and r["scheduledEnd"] < __import__("datetime").date.today().isoformat()
                        for r in rows)


# -------------------------------------------------- SAP errors and capped results
def test_record_with_invalid_key_is_404_not_a_raw_sap_error(client, monkeypatch):
    from app.sap_client import SapRejected
    from app.sources import sales_orders

    def refuse(top, odata_filter=None):
        raise SapRejected(400, "SAP rejected the request: Invalid key")

    monkeypatch.setattr(sales_orders, "fetch", refuse)
    r = client.get("/api/records/order/not-a-number", headers=as_persona(SALES))
    assert r.status_code == 404 and "SAP" not in r.text


def test_sap_error_message_is_extracted(monkeypatch):
    import requests

    from app import config, sap_client

    class Resp:
        status_code, ok, text = 400, False, "{...huge json...}"
        def json(self): return {"error": {"message": {"value": "Property 'X' not found"}}}

    monkeypatch.setattr(config, "SAP_API_KEY", "k")
    monkeypatch.setattr(requests, "get", lambda *a, **k: Resp())
    import pytest
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as e:
        sap_client.odata_get("S", "E", top=1, select=["A"])
    assert e.value.status_code == 400 and e.value.detail == "SAP rejected the request: Property 'X' not found"


def test_capped_results_say_so(client, monkeypatch):
    q = client.post("/api/query/orders", headers=as_persona(SALES), json={"top": 5}).json()
    assert q["poolLimited"] is True and "most recent" in q["note"]
    k = client.get("/api/kpi?name=orderCount", headers=as_persona(SALES)).json()
    assert k["poolLimited"] is True and "note" in k
    # SAP returned fewer rows than the pool size (a narrow filter pushed down): not capped, no note
    from app.sources import sales_orders
    few = sales_orders.fetch(3)
    monkeypatch.setattr(sales_orders, "fetch", lambda top, odata_filter=None: few)
    small = client.post("/api/query/orders", headers=as_persona(SALES), json={}).json()
    assert small["poolLimited"] is False and "note" not in small and small["total"] == 3


def test_sap_key_rejection_never_looks_like_a_persona_login_failure(client, monkeypatch):
    """A 401 from us makes the browser sign the user out, so SAP's 401 must surface as a 502."""
    import requests

    from app import config

    class Resp:
        status_code, ok, text = 401, False, "denied"

    monkeypatch.setattr(config, "USE_MOCK", False)
    monkeypatch.setattr(config, "SAP_API_KEY", "bad")
    monkeypatch.setattr(requests, "get", lambda *a, **k: Resp())
    from app import sap_client
    sap_client._cache.clear()
    r = client.get("/api/dashboard?view=sales-overview", headers={**as_persona(SALES), "X-Data-Source": "sap"})
    assert r.status_code == 502 and "SAP_API_KEY" in r.json()["detail"]
