import pytest

from tests.api_helpers import api  # noqa: F401 (fixture)


@pytest.fixture
def users(api):
    api.add_user()
    api.add_user("admin@example.com", "sales-manager", "Ada Admin", is_admin=True)
    return api


def put(api, persona_id, body):
    return api.client.put(f"/api/admin/personas/{persona_id}", json=body, headers={"X-Requested-With": "fetch"})


def test_admin_endpoints_require_sign_in_and_admin_role(users):
    assert users.client.get("/api/admin/personas").status_code == 401
    users.login()
    assert users.client.get("/api/admin/personas").status_code == 403
    assert put(users, "sales-manager", {"views": ["orders"]}).status_code == 403


def test_admin_lists_personas_and_catalog(users):
    users.login("admin@example.com")
    body = users.client.get("/api/admin/personas").json()
    assert [p["id"] for p in body["personas"]] == ["sales-manager", "finance-controller", "production-manager",
                                                   "mmp-planner", "gears-planner", "department-admin", "department-planner", "management"]
    assert "revenue-overview" in [v["id"] for v in body["catalog"]["views"]]
    assert "query_billing" in body["catalog"]["queryTools"]


def test_valid_edit_applies_at_once_and_is_audited(users):
    users.login()
    assert [v["id"] for v in users.client.get("/api/me").json()["views"]] == ["sales-overview", "orders", "customers"]
    users.client.cookies.clear()
    users.login("admin@example.com")
    r = put(users, "sales-manager", {"views": ["sales-overview", "orders"], "scope_label": "All data"})
    assert r.status_code == 200 and r.json()["views"] == ["sales-overview", "orders"]
    users.client.cookies.clear()
    users.login()
    assert [v["id"] for v in users.client.get("/api/me").json()["views"]] == ["sales-overview", "orders"]
    event = next(e for e in users.c.store.audit.list() if e.event == "persona_updated")
    assert event.user_id == "admin" and event.detail == {"persona": "sales-manager", "changed": ["views"]}


def test_invalid_edit_is_refused_and_nothing_changes(users):
    users.login("admin@example.com")
    before = users.c.store.personas.get("sales-manager")
    for body, fragment in [({"query_tool": "query_everything"}, "unknown tool"), ({"views": ["nope"]}, "unknown view"),
                           ({"views": []}, "at least one view"), ({"query_tool": "query_billing"}, "serves 'billing'")]:
        r = put(users, "sales-manager", body)
        assert r.status_code == 400 and any(fragment in e for e in r.json()["detail"]["errors"]), r.json()
    assert users.c.store.personas.get("sales-manager") == before
    assert put(users, "sales-manager", {"id": "other"}).status_code == 400
    assert put(users, "no-such", {"role": "x"}).status_code == 404


def test_changing_audience_affects_login_and_config(users):
    users.login("admin@example.com")
    assert put(users, "sales-manager", {"audience": "employee"}).status_code == 200
    users.client.cookies.clear()
    assert users.client.get("/api/auth/config").json()["audiences"] == ["employee", "management"]
    assert users.login().status_code == 200
    assert users.client.get("/api/me").json()["audience"] == "employee"


def test_an_invalid_edit_keeps_the_last_valid_persona_and_a_never_valid_one_cannot_sign_in(users):
    users.c.store.personas.save({**users.c.store.personas.get("sales-manager"), "views": ["nope"]})
    users.c.personas.invalidate()
    assert users.login().status_code == 200  # the last valid version of the role keeps working
    assert "sales-manager" in users.c.personas.skipped  # and the bad edit is reported
    users.c.store.personas.save({**users.c.store.personas.get("sales-manager"), "id": "brand-new", "views": ["nope"]})
    users.add_user("new@example.com", "brand-new", "New Person")
    users.c.personas.invalidate()
    assert users.login("new@example.com").status_code == 401  # never valid: no role to give
    assert users.client.get("/api/auth/config").json()["audiences"] == ["employee", "management"]  # others still valid
