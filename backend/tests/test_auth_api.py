import json

import pytest

from tests.api_helpers import HEADERS, ORIGIN, PASSWORD, api, make_api  # noqa: F401 (api is a fixture)
from app.auth.container import set_container

NEW_PASSWORD = "purple walrus drives a tractor"


@pytest.fixture
def users(api):
    api.add_user()
    api.add_user("arjun@example.com", "production-manager", "Arjun Rao", scope={"plants": ["1710"]})
    api.add_user("bela@example.com", "production-manager", "Bela Singh", scope={"plants": ["1010"]})
    api.add_user("daniel@example.com", "finance-controller", "Daniel Ortiz")
    api.add_user("admin@example.com", "sales-manager", "Ada Admin", is_admin=True)
    return api


# ------------------------------------------------------------------------------ modes and config
def test_header_is_ignored_in_local_mode(users):
    r = users.client.get("/api/dashboard", headers={"X-Persona": "production-manager"})
    assert r.status_code == 401
    assert users.client.get("/api/me", headers={"X-Persona": "sales-manager"}).status_code == 401


def test_config_endpoint(users):
    cfg = users.client.get("/api/auth/config").json()
    assert cfg == {"authMode": "local", "audiences": ["employee", "management"], "adminContact": "", "otpChannel": "recording",
                   "otpDelivery": "sent to your email address", "otpLength": 6, "resendSeconds": 30,
                   "passwordMinLength": 12, "rememberMeEnabled": True, "defaultDataSource": "simulated",
                   "dataSources": [{"id": "simulated", "label": "Simulated data", "enabled": True},
                                   {"id": "sap", "label": "SAP connector", "enabled": False,
                                    "reason": "Locked to simulated data (USE_MOCK=true)"}]}


def test_config_exposes_no_secrets(users):
    text = users.client.get("/api/auth/config").text
    assert "secret" not in text.lower() and "api-test-secret" not in text


def test_demo_mode_has_no_login_and_keeps_the_picker():
    from fastapi.testclient import TestClient
    from main import app
    from app.auth.container import build_container
    from app.auth.settings import AuthSettings
    set_container(build_container(AuthSettings(auth_mode="demo", secret="x" * 40, db_path=":memory:")))
    try:
        c = TestClient(app)
        assert c.get("/api/auth/config").json()["authMode"] == "demo"
        assert c.post("/api/auth/login", json={"email": "a@b.c", "password": "x"}).status_code == 404
        assert len(c.get("/api/personas").json()) == 8  # the original three, the department personas and management
        assert c.get("/api/me", headers={"X-Persona": "sales-manager"}).json()["role"] == "Sales Manager"
    finally:
        set_container(None)


# ------------------------------------------------------------------------------------------ login
def test_login_success_sets_cookie_and_returns_profile(users):
    r = users.login()
    assert r.status_code == 200
    body = r.json()
    me = users.client.get("/api/me").json()
    assert body == me and body["name"] == "Maya Chen" and body["initials"] == "MC"
    assert [v["id"] for v in body["views"]] == ["sales-overview", "orders", "customers"]
    assert set(body) == {"id", "name", "role", "initials", "description", "home", "scopeLabel", "entities", "tools", "views",
                         "dataSource", "capabilities", "audience", "fullName", "email", "designation", "memberSince",
                         "organisation", "location"}
    assert body["dataSource"] == "simulated" and body["fullName"] == "Maya Chen" and body["email"] == "maya@example.com"
    assert body["organisation"] == "Vulcan" and body["designation"] is None and body["location"] is None
    assert body["memberSince"] and len(body["memberSince"]) == 10
    assert users.client.get("/api/auth/session").json() == body


def test_cookie_attributes_normal_and_remember(users):
    h = users.login().headers["set-cookie"].lower()
    assert h.startswith("sid=") and "httponly" in h and "samesite=lax" in h and "path=/" in h
    assert "max-age" not in h and "secure" not in h
    users.client.cookies.clear()
    h2 = users.login(remember=True).headers["set-cookie"].lower()
    assert f"max-age={30 * 86400}" in h2


def test_secure_flag_follows_settings():
    a = make_api(cookie_secure=True)
    try:
        a.add_user()
        assert "secure" in a.login().headers["set-cookie"].lower()
    finally:
        set_container(None)


def test_audience_comes_from_the_persona_and_email_is_case_insensitive(users):
    r = users.login()
    assert r.status_code == 200 and r.json()["audience"] == "management"
    users.client.cookies.clear()
    assert users.login(as_="employee").json()["audience"] == "management"  # legacy loginAs is ignored
    assert users.login(email=" MAYA@Example.com ").status_code == 200


def test_unknown_and_wrong_password_look_identical(users):
    a = users.login(email="nobody@example.com")
    b = users.login(password="wrong wrong wrong wrong")
    assert (a.status_code, a.json()) == (b.status_code, b.json()) == (401, {"code": "invalid_credentials", "message": "Invalid email or password."})


def test_lockout_returns_429_with_retry_after_then_recovers(users):
    for _ in range(5):
        assert users.login(password="wrong wrong wrong").status_code == 401
    r = users.login()
    assert r.status_code == 429 and r.json()["code"] == "too_many_attempts" and int(r.headers["retry-after"]) == 900
    users.clock.advance(901)
    assert users.login().status_code == 200


def test_unknown_emails_lock_too(users):
    for _ in range(5):
        users.login(email="ghost@example.com")
    assert users.login(email="ghost@example.com").status_code == 429


def test_idle_expiry_returns_session_expired(users):
    users.login()
    users.clock.advance(61 * 60)
    r = users.client.get("/api/auth/session")
    assert r.status_code == 401 and r.json()["code"] == "session_expired"
    assert users.client.get("/api/dashboard").status_code == 401


def test_session_token_not_stored_in_clear(users):
    users.login()
    token = users.client.cookies.get("sid")
    assert token and token not in users.c.store.dump_text()


def test_logout_clears_the_cookie_and_the_browser_has_no_session(users):
    users.login()
    assert users.client.get("/api/auth/session").status_code == 200
    r = users.post("/api/auth/logout")
    assert r.status_code == 204 and 'sid=""' in r.headers["set-cookie"] and "Max-Age=0" in r.headers["set-cookie"]
    assert users.client.cookies.get("sid") is None
    assert users.client.get("/api/auth/session").status_code == 401


def test_log_out_everywhere_ends_a_copied_cookie(users):
    users.login()
    copied = users.client.cookies.get("sid")  # a stateless cookie stays valid until it expires or the version moves
    users.c.sessions.revoke_all_for_user("maya")
    users.client.cookies.set("sid", copied)
    assert users.client.get("/api/auth/session").status_code == 401


def test_logout_without_session_succeeds(users):
    assert users.post("/api/auth/logout").status_code == 204


# ------------------------------------------------------------------------------------------ CSRF
def test_cross_site_post_rejected(users):
    r = users.post("/api/auth/login", {"email": "maya@example.com", "password": PASSWORD},
                   headers={"Origin": "https://evil.example"})
    assert r.status_code == 403 and r.json()["code"] == "csrf"


def test_allowed_origin_passes(users):
    r = users.post("/api/auth/login", {"email": "maya@example.com", "password": PASSWORD}, headers={"Origin": ORIGIN})
    assert r.status_code == 200


def test_every_listed_origin_passes_and_others_do_not(users):
    """FRONTEND_ORIGIN may list several addresses (the load balancer and the run.app URL during the move)."""
    from app.auth.settings import AuthSettings
    s = AuthSettings(frontend_origin="https://34.1.2.3.nip.io, https://x.a.run.app/")
    assert s.frontend_origins == ("https://34.1.2.3.nip.io", "https://x.a.run.app")
    from dataclasses import replace
    object.__setattr__(users.c, "settings", replace(users.c.settings, frontend_origin=f"https://lb.example,{ORIGIN}"))
    body = {"email": "maya@example.com", "password": PASSWORD}
    assert users.post("/api/auth/login", body, headers={"Origin": "https://lb.example"}).status_code == 200
    assert users.post("/api/auth/login", body, headers={"Origin": ORIGIN}).status_code == 200
    assert users.post("/api/auth/login", body, headers={"Origin": "https://evil.example"}).status_code == 403


def test_missing_custom_header_rejected_even_when_logged_in(users):
    users.login()
    r = users.client.post("/api/auth/logout")
    assert r.status_code == 403
    r = users.client.post("/api/query/orders", json={})
    assert r.status_code == 403


def test_non_json_content_type_rejected(users):
    r = users.client.post("/api/auth/login", content="email=a&password=b",
                          headers={**HEADERS, "Content-Type": "application/x-www-form-urlencoded"})
    assert r.status_code == 403


def test_get_requests_do_not_need_the_header(users):
    assert users.client.get("/api/auth/config").status_code == 200


# ---------------------------------------------------------- existing endpoints, scope, disabling
def test_data_endpoints_require_a_session_and_keep_their_shape(users):
    assert users.client.get("/api/dashboard").status_code == 401
    assert users.client.post("/api/query/orders", json={}, headers=HEADERS).status_code == 401
    users.login()
    dash = users.client.get("/api/dashboard").json()
    assert "kpis" in dash or "widgets" in dash or isinstance(dash, dict)
    assert users.post("/api/query/orders", {}).status_code == 200
    assert users.post("/api/query/billing", {}).status_code == 403  # persona entity rules still apply


def test_personal_scope_limits_production_data(users):
    users.login("arjun@example.com")
    rows = users.post("/api/query/production-orders", {"top": 500}).json()
    assert rows["total"] > 0 and {r["plant"] for r in rows["rows"]} == {"1710"}
    users.client.cookies.clear()
    users.login("bela@example.com")
    rows = users.post("/api/query/production-orders", {"top": 500}).json()
    assert rows["total"] > 0 and {r["plant"] for r in rows["rows"]} == {"1010"}
    assert users.client.get("/api/me").json()["scopeLabel"] == "Plant 1010"


def test_disabled_user_session_stops_at_once(users):
    users.login()
    assert users.client.get("/api/dashboard").status_code == 200
    u = users.c.store.users.get_by_email("maya@example.com")
    u.disabled = True
    users.c.store.users.update(u)
    assert users.client.get("/api/dashboard").status_code == 401
    assert users.client.get("/api/auth/session").status_code == 401


def test_user_with_missing_persona_cannot_use_data(users):
    users.add_user("lost@example.com", "deleted-persona", "Lost User")
    assert users.login("lost@example.com").status_code == 401


# --------------------------------------------------------------------------------------- reset
def test_forgot_is_identical_for_known_and_unknown_and_sends_once(users):
    a = users.post("/api/auth/password/forgot", {"email": "maya@example.com"})
    b = users.post("/api/auth/password/forgot", {"email": "ghost@example.com"})
    assert a.status_code == b.status_code == 202 and a.json() == b.json()
    assert a.json() == {"ok": True, "resendSeconds": 30, "delivery": "sent to your email address"}
    assert len(users.channel.codes()) == 1


def test_delivery_failure_still_gives_generic_202(users):
    users.channel.fail = "smtp down"
    r = users.post("/api/auth/password/forgot", {"email": "maya@example.com"})
    assert r.status_code == 202 and r.json()["ok"] is True
    assert "smtp" not in r.text and users.channel.sent == []
    events = [e for e in users.c.store.audit.list() if e.event == "otp_send_failed"]
    assert len(events) == 1


def test_full_reset_journey(users):
    users.login()
    old_cookie = users.client.cookies.get("sid")
    users.client.cookies.clear()

    assert users.post("/api/auth/password/forgot", {"email": "maya@example.com"}).status_code == 202
    code = users.channel.last_code()
    bad = users.post("/api/auth/password/otp/verify", {"email": "maya@example.com", "code": "000000" if code != "000000" else "111111"})
    assert bad.status_code == 400 and bad.json()["code"] == "otp_invalid" and bad.json()["attemptsLeft"] == 4
    ok = users.post("/api/auth/password/otp/verify", {"email": "maya@example.com", "code": code})
    assert ok.status_code == 200
    token = ok.json()["resetToken"]

    weak = users.post("/api/auth/password/reset", {"resetToken": token, "newPassword": "Password123", "confirmPassword": "Password123"})
    assert weak.status_code == 400 and weak.json()["code"] == "password_policy"
    mismatch = users.post("/api/auth/password/reset", {"resetToken": token, "newPassword": NEW_PASSWORD, "confirmPassword": "x"})
    assert mismatch.json()["code"] == "password_mismatch"
    done = users.post("/api/auth/password/reset", {"resetToken": token, "newPassword": NEW_PASSWORD, "confirmPassword": NEW_PASSWORD})
    assert done.status_code == 200 and "set-cookie" not in done.headers  # no automatic login
    assert users.client.get("/api/auth/session").status_code == 401

    users.client.cookies.set("sid", old_cookie)
    assert users.client.get("/api/auth/session").status_code == 401  # old session revoked
    users.client.cookies.clear()
    assert users.login(password=PASSWORD).status_code == 401
    assert users.login(password=NEW_PASSWORD).status_code == 200
    assert users.client.get("/api/dashboard").status_code == 200
    assert len(users.channel.notices()) == 1


def test_token_reuse_and_garbage(users):
    users.post("/api/auth/password/forgot", {"email": "maya@example.com"})
    token = users.post("/api/auth/password/otp/verify", {"email": "maya@example.com", "code": users.channel.last_code()}).json()["resetToken"]
    body = {"resetToken": token, "newPassword": NEW_PASSWORD, "confirmPassword": NEW_PASSWORD}
    assert users.post("/api/auth/password/reset", body).status_code == 200
    again = users.post("/api/auth/password/reset", body)
    assert again.status_code == 400 and again.json()["code"] == "reset_token_invalid"
    assert users.post("/api/auth/password/reset", {**body, "resetToken": "made-up"}).json()["code"] == "reset_token_invalid"


def test_resend_cooldown_and_hourly_cap(users):
    users.post("/api/auth/password/forgot", {"email": "maya@example.com"})
    users.clock.advance(10)
    r = users.post("/api/auth/password/otp/resend", {"email": "maya@example.com"})
    assert r.status_code == 429 and r.json()["code"] == "too_many_requests" and int(r.headers["retry-after"]) == 20
    for _ in range(4):
        users.clock.advance(31)
        assert users.post("/api/auth/password/otp/resend", {"email": "maya@example.com"}).status_code == 202
    users.clock.advance(31)
    assert users.post("/api/auth/password/otp/resend", {"email": "maya@example.com"}).status_code == 429
    assert len(users.channel.codes()) == 5


def test_verify_unknown_email_matches_wrong_code(users):
    users.post("/api/auth/password/forgot", {"email": "maya@example.com"})
    real = users.post("/api/auth/password/otp/verify", {"email": "maya@example.com", "code": "000001" if users.channel.last_code() != "000001" else "000002"})
    fake = users.post("/api/auth/password/otp/verify", {"email": "ghost@example.com", "code": "000001"})
    assert real.status_code == fake.status_code == 400 and real.json() == fake.json()


def test_invited_user_flow(users):
    users.add_user("new@example.com", "sales-manager", "New Person", password=None)
    assert users.login("new@example.com").status_code == 401
    users.post("/api/auth/password/forgot", {"email": "new@example.com"})
    token = users.post("/api/auth/password/otp/verify", {"email": "new@example.com", "code": users.channel.last_code()}).json()["resetToken"]
    assert users.post("/api/auth/password/reset", {"resetToken": token, "newPassword": NEW_PASSWORD, "confirmPassword": NEW_PASSWORD}).status_code == 200
    assert users.login("new@example.com", NEW_PASSWORD).status_code == 200


def test_oversized_password_is_rejected_cheaply(users):
    r = users.login(password="x" * 5000)
    assert r.status_code == 422


def test_logout_all_ends_every_device_and_is_audited(users):
    users.login()
    first = users.client.cookies.get("sid")
    other = users.client.__class__(users.client.app, base_url="http://testserver")
    other.cookies.set("sid", first)  # a second device with its own copy of the cookie
    assert users.post("/api/auth/logout-all").status_code == 204
    assert other.get("/api/auth/session").status_code == 401
    assert users.client.get("/api/auth/session").status_code == 401
    assert any(e.event == "logout_all" for e in users.c.store.audit.list())
    users.login()  # signing in again works under the new version
    assert users.client.get("/api/auth/session").status_code == 200
