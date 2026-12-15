"""8.2 end-to-end journey and 8.3 security regressions, through the real HTTP API."""

import statistics
import time

import pytest

from app.auth import cli
from app.auth.container import build_container, set_container
from app.auth.settings import AuthSettings, SettingsError
from tests.api_helpers import HEADERS, PASSWORD, api, make_api  # noqa: F401 (api is a fixture)

NEW_PASSWORD = "purple walrus drives a tractor"


def post(api, path, body):
    return api.post(path, body)


def full_reset(api, email="maya@example.com", new_password=NEW_PASSWORD):
    assert post(api, "/api/auth/password/forgot", {"email": email}).status_code == 202
    code = api.channel.last_code()
    token = post(api, "/api/auth/password/otp/verify", {"email": email, "code": code}).json()["resetToken"]
    r = post(api, "/api/auth/password/reset", {"resetToken": token, "newPassword": new_password,
                                               "confirmPassword": new_password})
    assert r.status_code == 200
    return code, token


# ------------------------------------------------------------------------------------ 8.2 journey
def test_seeded_user_full_journey(api):
    lines = []
    created = cli.seed_demo(api.c, out=lines.append)
    email, seeded_password = next((e, p) for e, p in created if e.startswith("daniel"))

    # protected before sign-in
    assert api.client.get("/api/dashboard").status_code == 401
    # seeded password works
    assert api.login(email, seeded_password).status_code == 200
    api.post("/api/auth/logout")

    # forgot -> verify -> reset
    full_reset(api, email)
    # the old password no longer works, the new one does
    assert api.login(email, seeded_password).status_code == 401
    r = api.login(email, NEW_PASSWORD)
    assert r.status_code == 200 and r.json()["role"] == "Finance Controller"
    # protected endpoint now works and respects the persona
    assert api.client.get("/api/dashboard").status_code == 200
    assert api.post("/api/query/billing", {}).status_code == 200
    assert api.post("/api/query/orders", {}).status_code == 403
    # logout ends it
    assert api.post("/api/auth/logout").status_code == 204
    assert api.client.get("/api/dashboard").status_code == 401


def test_each_seeded_persona_lands_on_its_own_home_and_scope(api):
    created = dict(cli.seed_demo(api.c, out=lambda *_: None))
    expected = {"maya.chen@example.com": ("/sales/overview", "All data"),
                "daniel.ortiz@example.com": ("/finance/revenue", "All data"),
                "arjun.rao@example.com": ("/production/overview", "Plant 1710")}
    for email, (home, scope) in expected.items():
        api.client.cookies.clear()
        body = api.login(email, created[email]).json()
        assert (body["home"], body["scopeLabel"]) == (home, scope)


# --------------------------------------------------------------------------------- 8.3 security
@pytest.fixture
def secrets_journey(api):
    api.add_user()
    api.login()
    session_token = api.client.cookies.get("sid")
    api.post("/api/auth/logout")
    code, token = full_reset(api)
    api.login(password=NEW_PASSWORD)
    return api, {"session": session_token, "otp": code, "reset": token, "password": NEW_PASSWORD, "old": PASSWORD,
                 "live_session": api.client.cookies.get("sid")}


def test_no_plaintext_secret_anywhere_in_the_database(secrets_journey):
    api, secrets = secrets_journey
    dump = api.c.store.dump_text()
    for name, value in secrets.items():
        if name == "otp":
            assert f"'{value}'" not in dump, "plaintext OTP stored"
        else:
            assert value not in dump, f"{name} stored in clear"
    assert "$argon2id$" in dump  # passwords are hashed with Argon2id


def test_audit_table_holds_no_secret_and_no_raw_email(secrets_journey):
    api, secrets = secrets_journey
    audit = "\n".join(repr((e.event, e.outcome, e.user_id, e.identifier_hash, e.ip, e.detail))
                      for e in api.c.store.audit.list(500))
    assert len(audit) > 200
    for name, value in secrets.items():
        assert value not in audit, f"{name} in audit"
    assert "maya@example.com" not in audit and "password" not in audit.lower().replace("password_changed", "").replace(
        "password_change_rejected", "")


def test_server_logs_hold_no_secret(secrets_journey, caplog):
    api, secrets = secrets_journey
    api.post("/api/auth/password/forgot", {"email": "maya@example.com"})
    for name, value in secrets.items():
        assert value not in caplog.text


def test_failed_login_sets_no_cookie_and_leaks_no_detail(api):
    api.add_user()
    r = api.login(password="wrong wrong wrong wrong")
    assert "set-cookie" not in r.headers and r.json() == {"code": "invalid_credentials", "message": "Invalid email or password."}
    assert "Traceback" not in r.text and "argon2" not in r.text.lower()


def test_unknown_account_responses_match_known_ones_on_every_reset_endpoint(api):
    api.add_user()
    pairs = []
    for body_for in (lambda e: ("/api/auth/password/forgot", {"email": e}),
                     lambda e: ("/api/auth/password/otp/verify", {"email": e, "code": "000000"})):
        known = api.post(*body_for("maya@example.com"))
        unknown = api.post(*body_for("nobody@example.com"))
        pairs.append((known, unknown))
    for known, unknown in pairs:
        assert known.status_code == unknown.status_code
        assert known.json() == unknown.json()
        assert set(known.headers) - {"content-length"} == set(unknown.headers) - {"content-length"}


def test_login_timing_does_not_reveal_whether_an_account_exists():
    a = make_api()
    a.c.hasher.__init__(memory_kib=19456, time_cost=2, parallelism=1)  # real parameters, so hashing dominates
    try:
        a.add_user()

        def median_time(email):
            times = []
            for i in range(5):
                a.clock.advance(1000)  # outside any lockout window
                a.c.limiter.reset("login:ip:testclient")
                start = time.perf_counter()
                a.login(email=email, password=f"wrong password number {i}")
                times.append(time.perf_counter() - start)
            return statistics.median(times)

        known, unknown = median_time("maya@example.com"), median_time("ghost@example.com")
        assert known > 0.005 and unknown > 0.005  # both really hash
        assert abs(known - unknown) < max(known, unknown) * 0.5
    finally:
        set_container(None)


def test_lockout_does_not_reveal_existence(api):
    api.add_user()
    outcomes = {}
    for email in ("maya@example.com", "ghost@example.com"):
        codes = [api.login(email=email, password="wrong wrong wrong").status_code for _ in range(7)]
        outcomes[email] = codes
    assert outcomes["maya@example.com"] == outcomes["ghost@example.com"] == [401] * 5 + [429] * 2


def test_csrf_blocks_state_changing_requests_everywhere(api):
    api.add_user()
    api.login()
    for method, path in [("post", "/api/auth/logout"), ("post", "/api/query/orders"),
                         ("put", "/api/admin/personas/sales-manager"), ("post", "/api/auth/password/forgot")]:
        r = getattr(api.client, method)(path, json={})
        assert r.status_code == 403 and r.json()["code"] == "csrf", (method, path)
    r = api.client.post("/api/auth/logout", headers={**HEADERS, "Origin": "http://evil.example"})
    assert r.status_code == 403


def test_production_guards_refuse_unsafe_configuration(monkeypatch):
    for name in ("AUTH_MODE", "APP_ENV", "AUTH_SECRET", "OTP_CHANNEL", "EMAIL_SENDER", "SMTP_HOST", "COOKIE_SECURE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("APP_ENV", "production")
    for env, fragment in [({"AUTH_MODE": "demo"}, "AUTH_MODE=demo"), ({"AUTH_MODE": "local"}, "AUTH_SECRET"),
                          ({"AUTH_MODE": "local", "AUTH_SECRET": "x" * 40}, "OTP_CHANNEL=console")]:
        for k, v in env.items():
            monkeypatch.setenv(k, v)
        with pytest.raises(SettingsError, match=fragment):
            AuthSettings.from_env()
    monkeypatch.setenv("OTP_CHANNEL", "email")
    monkeypatch.setenv("EMAIL_SENDER", "console")
    with pytest.raises(SettingsError, match="EMAIL_SENDER=console"):
        AuthSettings.from_env()


def test_sql_injection_attempts_are_inert(api):
    api.add_user()
    r = api.login(email="' OR '1'='1' --", password="x")
    assert r.status_code == 401
    assert api.post("/api/auth/password/forgot", {"email": "a'; DROP TABLE users; --"}).status_code == 202
    assert api.login().status_code == 200
