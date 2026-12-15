"""Role-aware network rule (app/auth/network.py): management from anywhere, employees only from the office networks."""

import pytest

from app import config
from app.auth.container import set_container
from app.planning import lines as plan_lines
from tests.api_helpers import make_api
from tests.test_planning_api import HEADERS, PASSWORD

OFFICE = "115.242.215.10"
HOME = "106.51.20.30"


@pytest.fixture
def api(monkeypatch):
    plan_lines.forget_seeding()
    monkeypatch.setattr(config, "EMPLOYEE_IP_ALLOWLIST", "115.242.215.8/30, 136.233.168.32/29")
    monkeypatch.setattr(config, "IP_TRUSTED_PROXIES", "34.111.211.148/32")
    a = make_api(trust_proxy_headers=True)
    a.add_user("ana@example.com", "mmp-planner", "Ana Planner")
    a.add_user("boss@example.com", "management", "Bo Boss")
    yield a
    set_container(None)
    plan_lines.forget_seeding()


def login(api, email, ip, as_="employee"):
    return api.client.post("/api/auth/login", json={"email": email, "password": PASSWORD, "loginAs": as_},
                           headers={**HEADERS, "X-Forwarded-For": ip})


def get(api, path, ip):
    return api.client.get(path, headers={"X-Forwarded-For": ip})


def test_employee_signs_in_from_the_office_only(api):
    r = login(api, "ana@example.com", HOME)
    assert r.status_code == 403 and r.json()["code"] == "network_not_allowed" and "office" in r.json()["message"]
    assert "set-cookie" not in r.headers  # no session was handed out
    assert login(api, "ana@example.com", OFFICE).status_code == 200


def test_a_wrong_password_from_home_is_still_just_invalid(api):
    r = api.client.post("/api/auth/login", json={"email": "ana@example.com", "password": "wrong-password-123", "loginAs": "employee"},
                        headers={**HEADERS, "X-Forwarded-For": HOME})
    assert r.status_code == 401  # the network rule never tells a stranger anything about the account


def test_employee_session_is_refused_away_from_the_office(api):
    assert login(api, "ana@example.com", OFFICE).status_code == 200
    assert get(api, "/api/planning/context", OFFICE).status_code == 200
    r = get(api, "/api/planning/context", HOME)  # same cookie, laptop taken home
    assert r.status_code == 403 and r.json()["code"] == "network_not_allowed"
    assert get(api, "/api/auth/session", HOME).json()["code"] == "network_not_allowed"


def test_management_works_from_anywhere(api):
    assert login(api, "boss@example.com", HOME, "management").status_code == 200
    assert get(api, "/api/planning/overview", HOME).status_code == 200
    assert get(api, "/api/auth/session", "8.8.8.8").status_code == 200


def test_a_faked_forwarded_header_does_not_help(api):
    assert login(api, "ana@example.com", OFFICE).status_code == 200
    assert get(api, "/api/planning/context", f"{OFFICE}, {HOME}").status_code == 403  # Google appends the real address
    assert get(api, "/api/planning/context", f"{OFFICE}, 34.111.211.148").status_code == 200  # through our load balancer


def test_an_empty_list_turns_the_rule_off(api, monkeypatch):
    monkeypatch.setattr(config, "EMPLOYEE_IP_ALLOWLIST", "")
    assert login(api, "ana@example.com", HOME).status_code == 200
    assert get(api, "/api/planning/context", HOME).status_code == 200
