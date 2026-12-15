import pytest

from app.auth.container import set_container
from tests.api_helpers import make_api


@pytest.fixture
def api():
    a = make_api()
    a.add_user("ana@example.com", "mmp-planner", "Ana Planner")
    a.add_user("gus@example.com", "gears-planner", "Gus Planner")
    yield a
    set_container(None)


def signed_in(api, email):
    api.client.cookies.clear()
    assert api.login(email=email).status_code == 200
    return api


def put(api, path, body):
    return api.client.put(path, json=body, headers={"X-Requested-With": "fetch", "Origin": "http://localhost:5173"})


def test_profile_shows_account_details(api):
    body = signed_in(api, "ana@example.com").client.get("/api/me").json()
    assert body["fullName"] == "Ana Planner" and body["email"] == "ana@example.com" and body["organisation"] == "Vulcan"
    assert body["designation"] is None and body["location"] is None and len(body["memberSince"]) == 10


def test_save_name_and_designation_updates_the_profile_everywhere(api):
    signed_in(api, "ana@example.com")
    r = put(api, "/api/me/profile", {"fullName": "  Ana   Maria Planner ", "designation": "Senior Planner"})
    assert r.status_code == 200
    body = r.json()
    assert body["fullName"] == "Ana Maria Planner" and body["name"] == "Ana Maria Planner" and body["designation"] == "Senior Planner"
    assert body["initials"] == "AP"
    assert api.client.get("/api/me").json()["designation"] == "Senior Planner"
    assert api.client.get("/api/auth/session").json()["fullName"] == "Ana Maria Planner"
    assert api.c.store.users.get_by_email("ana@example.com").display_name == "Ana Maria Planner"
    assert any(e.event == "profile_updated" for e in api.c.store.audit.list())


def test_validation(api):
    signed_in(api, "ana@example.com")
    assert put(api, "/api/me/profile", {"fullName": "   "}).status_code == 422
    assert put(api, "/api/me/profile", {"fullName": "x" * 81}).status_code == 422
    assert put(api, "/api/me/profile", {"designation": "y" * 81}).status_code == 422
    assert put(api, "/api/me/profile", {"fullName": "A\x00B\x07C"}).json()["fullName"] == "ABC"
    assert put(api, "/api/me/profile", {"designation": "  "}).json()["designation"] is None  # clearing it


def test_email_phone_persona_and_admin_flag_cannot_be_changed_here(api):
    signed_in(api, "ana@example.com")
    r = put(api, "/api/me/profile", {"fullName": "Ana", "email": "evil@example.com", "phone": "+91 98765 43210",
                                     "persona_id": "department-admin", "is_admin": True})
    assert r.status_code == 200 and r.json()["email"] == "ana@example.com"
    user = api.c.store.users.get_by_email("ana@example.com")
    assert user.persona_id == "mmp-planner" and not user.is_admin and api.c.store.users.get_by_email("evil@example.com") is None
    assert not hasattr(user, "phone")


def test_only_your_own_account_is_touched(api):
    signed_in(api, "ana@example.com")
    put(api, "/api/me/profile", {"fullName": "Changed", "designation": "Boss"})
    gus = api.c.store.users.get_by_email("gus@example.com")
    assert gus.display_name == "Gus Planner" and gus.designation is None


def test_needs_a_session_and_the_csrf_header(api):
    api.client.cookies.clear()
    assert put(api, "/api/me/profile", {"fullName": "X"}).status_code == 401
    signed_in(api, "ana@example.com")
    assert api.client.put("/api/me/profile", json={"fullName": "X"}).status_code == 403


def test_preferences_default_on_persist_and_are_per_user(api):
    signed_in(api, "ana@example.com")
    assert api.client.get("/api/me/preferences").json() == {"emailNotifications": True, "dashboardAlerts": True, "marketingUpdates": True}
    r = put(api, "/api/me/preferences", {"marketingUpdates": False})
    assert r.json() == {"emailNotifications": True, "dashboardAlerts": True, "marketingUpdates": False}
    assert put(api, "/api/me/preferences", {"emailNotifications": False, "bogus": 1}).json()["emailNotifications"] is False
    assert api.client.get("/api/me/preferences").json()["marketingUpdates"] is False  # still off after a reload
    signed_in(api, "gus@example.com")
    assert api.client.get("/api/me/preferences").json() == {"emailNotifications": True, "dashboardAlerts": True, "marketingUpdates": True}

