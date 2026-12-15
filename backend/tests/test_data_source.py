"""The data source belongs to the session (design D1)."""

from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from app import config, data_source, sap_client
from app.auth.container import set_container
from app.sources import sales_orders
from main import app
from tests.api_helpers import PASSWORD, make_api


@pytest.fixture
def sap_on(monkeypatch):
    """SAP allowed and 'configured', with a fake OData layer so no network is used."""
    monkeypatch.setattr(config, "USE_MOCK", False)
    monkeypatch.setattr(config, "SAP_API_KEY", "test-key")
    calls = []

    def fake_odata(service, entity, *, top, select, orderby=None, odata_filter=None):
        calls.append(service)
        return [{"SalesOrder": "SAP-1", "SalesOrderType": "OR", "SalesOrganization": "1710", "SoldToParty": "X",
                 "CreationDate": "/Date(1790000000000)/", "TotalNetAmount": "100.00", "TransactionCurrency": "USD",
                 "OverallSDProcessStatus": "A"}]
    monkeypatch.setattr(sales_orders, "odata_get", fake_odata)
    sap_client._cache.clear()
    return calls


@pytest.fixture
def api():
    a = make_api()
    a.add_user()
    yield a
    set_container(None)


# ------------------------------------------------------------------------------------------- config
def test_defaults(monkeypatch):
    monkeypatch.setattr(config, "USE_MOCK", False)
    monkeypatch.setattr(config, "SAP_API_KEY", "k")
    assert config.DATA_SOURCES == ["simulated", "sap"] and config.DEFAULT_DATA_SOURCE == "simulated"
    assert [s["enabled"] for s in data_source.enabled_sources()] == [True, True]


def test_use_mock_locks_to_simulated(monkeypatch):
    monkeypatch.setattr(config, "USE_MOCK", True)
    monkeypatch.setattr(config, "SAP_API_KEY", "k")
    sap = data_source.enabled_sources()[1]
    assert sap == {"id": "sap", "label": "SAP connector", "enabled": False, "reason": "Locked to simulated data (USE_MOCK=true)"}
    assert data_source.resolve("sap") == "simulated"


def test_missing_key_is_disabled_with_reason(monkeypatch):
    monkeypatch.setattr(config, "USE_MOCK", False)
    monkeypatch.setattr(config, "SAP_API_KEY", "")
    assert data_source.enabled_sources()[1]["reason"] == "SAP connector is not configured"
    monkeypatch.setattr(config, "SAP_API_KEY", "paste-your-key-here")
    assert not data_source.enabled_sources()[1]["enabled"]


def test_invalid_default_refuses_to_start(monkeypatch):
    monkeypatch.setattr(config, "DATA_SOURCES", ["simulated"])
    monkeypatch.setattr(config, "DEFAULT_DATA_SOURCE", "sap")
    with pytest.raises(config.ConfigError, match="DEFAULT_DATA_SOURCE=sap.*DATA_SOURCES=simulated"):
        config.validate_data_sources()


def test_other_startup_validation(monkeypatch):
    monkeypatch.setattr(config, "DATA_SOURCES", ["simulated", "oracle"])
    with pytest.raises(config.ConfigError, match="DATA_SOURCES"):
        config.validate_data_sources()
    monkeypatch.setattr(config, "DATA_SOURCES", ["simulated"])
    monkeypatch.setattr(config, "DEMO_AS_OF", "yesterday")
    with pytest.raises(config.ConfigError, match="DEMO_AS_OF"):
        config.validate_data_sources()


def test_lock_conflicting_with_default_refuses(monkeypatch):
    monkeypatch.setattr(config, "USE_MOCK", True)
    monkeypatch.setattr(config, "DEFAULT_DATA_SOURCE", "sap")
    with pytest.raises(config.ConfigError, match="USE_MOCK"):
        config.validate_data_sources()


# -------------------------------------------------------------------------------- login and session
def test_config_endpoint_lists_sources(api, sap_on):
    cfg = api.client.get("/api/auth/config").json()
    assert cfg["defaultDataSource"] == "simulated"
    assert [(s["id"], s["enabled"]) for s in cfg["dataSources"]] == [("simulated", True), ("sap", True)]


def test_local_login_with_sap_is_stored_and_returned(api, sap_on):
    r = api.login(**{}) if False else api.post("/api/auth/login", {"email": "maya@example.com", "password": PASSWORD,
                                                                  "loginAs": "management", "dataSource": "sap"})
    assert r.status_code == 200 and r.json()["dataSource"] == "sap"
    assert api.client.get("/api/auth/session").json()["dataSource"] == "sap"
    assert api.client.get("/api/me").json()["dataSource"] == "sap"
    assert api.c.sessions.peek(api.client.cookies.get("sid")).data_source == "sap"


def test_login_defaults_to_the_default_source(api):
    assert api.login().json()["dataSource"] == "simulated"


def test_disabled_source_is_rejected_before_anything_is_created(api):
    r = api.post("/api/auth/login", {"email": "maya@example.com", "password": PASSWORD, "loginAs": "management", "dataSource": "sap"})
    assert r.status_code == 422 and r.json() == {"code": "data_source_unavailable", "message": "That data source is not available"}
    assert "set-cookie" not in r.headers
    r = api.post("/api/auth/login", {"email": "maya@example.com", "password": "wrong", "loginAs": "management", "dataSource": "oracle"})
    assert r.status_code == 422  # does not leak whether credentials were right


def test_old_session_without_a_source_uses_the_default(api):
    api.login()
    from app.auth.adapters import session_cookie
    payload = session_cookie.decode(api.client.cookies.get("sid"), api.c.sessions._key)
    payload["ds"] = None  # a cookie issued before sources existed
    api.client.cookies.set("sid", session_cookie.encode(payload, api.c.sessions._key))
    assert api.client.get("/api/auth/session").json()["dataSource"] == "simulated"
    assert api.client.get("/api/dashboard").json()["mode"] == "simulated"


def test_migration_adds_the_column_to_an_existing_database(tmp_path):
    import sqlite3
    from app.auth.adapters.sqlite_store import SqliteStore, _SCHEMA
    path = str(tmp_path / "old.db")
    db = sqlite3.connect(path)
    db.executescript(_SCHEMA)
    db.execute("PRAGMA user_version=1")
    db.commit()
    db.close()
    store = SqliteStore(path)
    cols = [r[1] for r in store._db.execute("PRAGMA table_info(sessions)")]
    assert "data_source" in cols and store._db.execute("PRAGMA user_version").fetchone()[0] == 5
    users = [r[1] for r in store._db.execute("PRAGMA table_info(users)")]
    assert "designation" in users and "prefs" in users


# ------------------------------------------------------------------------------ requests use it
def test_demo_mode_header(sap_on, monkeypatch):
    from app.auth.container import build_container
    from app.auth.settings import AuthSettings
    set_container(build_container(AuthSettings(auth_mode="demo", secret="x" * 40, db_path=":memory:")))
    try:
        c = TestClient(app)
        h = {"X-Persona": "sales-manager"}
        assert c.get("/api/dashboard?view=sales-overview", headers=h).json()["mode"] == "simulated"
        sap = c.get("/api/dashboard?view=sales-overview", headers={**h, "X-Data-Source": "sap"}).json()
        assert sap["mode"] == "sap-sandbox" and sap_on == ["API_SALES_ORDER_SRV"] * len(sap_on) and sap_on
        assert c.get("/api/dashboard?view=sales-overview", headers={**h, "X-Data-Source": "bogus"}).json()["mode"] == "simulated"
        assert c.get("/api/me", headers={**h, "X-Data-Source": "sap"}).json()["dataSource"] == "sap"
    finally:
        set_container(None)


def test_two_sessions_with_different_sources_never_mix(api, sap_on):
    api.add_user("daniel@example.com", "finance-controller", "Daniel")
    sim, sap = TestClient(app), TestClient(app)
    h = {"X-Requested-With": "fetch"}
    sim.post("/api/auth/login", json={"email": "maya@example.com", "password": PASSWORD, "loginAs": "management", "dataSource": "simulated"}, headers=h)
    sap.post("/api/auth/login", json={"email": "maya@example.com", "password": PASSWORD, "loginAs": "management", "dataSource": "sap"}, headers=h)

    def modes(client):
        return client.get("/api/dashboard?view=sales-overview").json()["mode"]

    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(lambda i: (i % 2, modes(sim if i % 2 == 0 else sap)), range(40)))
    assert all(mode == ("simulated" if which == 0 else "sap-sandbox") for which, mode in results)
    assert sim.post("/api/query/orders", json={}, headers=h).json()["source"] == "simulated"
    assert sap.post("/api/query/orders", json={}, headers=h).json()["source"] == "sap-sandbox"
    rows = sap.post("/api/query/orders", json={}, headers=h).json()["rows"]
    assert [r["salesOrder"] for r in rows] == ["SAP-1"]  # SAP rows only
    assert "SAP-1" not in [r["salesOrder"] for r in sim.post("/api/query/orders", json={}, headers=h).json()["rows"]]


def test_cache_isolation(sap_on, monkeypatch):
    sap_client._cache.clear()
    token = data_source.bind("sap")
    try:
        assert sales_orders.fetch(5)[0]["salesOrder"] == "SAP-1"
    finally:
        data_source.reset(token)
    token = data_source.bind("simulated")
    try:
        rows = sales_orders.fetch(5)
        assert rows and rows[0]["salesOrder"] != "SAP-1"
    finally:
        data_source.reset(token)
    assert all(key[0] == "sap" for key in sap_client._cache)
