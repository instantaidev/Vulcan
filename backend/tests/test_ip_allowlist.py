"""IP allowlist middleware (app/ip_allowlist.py)."""

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.ip_allowlist import IpAllowlistMiddleware, caller_ip, parse_networks

ALLOW = parse_networks("115.242.215.8/30, 136.233.168.32/29, 2401:4900:1c7e::/48")
LB = parse_networks("34.111.211.148")


def client(allow=ALLOW, trust_proxy=True):
    app = FastAPI()

    @app.get("/api/health")
    def health():
        return {"ok": True}

    @app.get("/api/data")
    def data():
        return {"secret": 1}

    @app.get("/")
    def page():
        return {"page": 1}

    app.add_middleware(IpAllowlistMiddleware, allow=allow, trusted=LB, trust_proxy=trust_proxy)
    return TestClient(app)


def get(c, path, xff):
    return c.get(path, headers={"X-Forwarded-For": xff} if xff else {})


def test_office_ips_get_in():
    c = client()
    assert get(c, "/api/data", "115.242.215.10").status_code == 200
    assert get(c, "/api/data", "136.233.168.37").status_code == 200
    assert get(c, "/api/data", "2401:4900:1c7e:c1b3:e528:17b5:63a7:2287").status_code == 200


def test_everyone_else_is_refused_with_their_address():
    c = client()
    r = get(c, "/api/data", "8.8.8.8")
    assert r.status_code == 403 and r.json()["code"] == "ip_not_allowed" and "8.8.8.8" in r.json()["message"]
    page = get(c, "/", "8.8.8.8")
    assert page.status_code == 403 and "Access restricted" in page.text and "8.8.8.8" in page.text


def test_a_forged_header_does_not_help_because_google_appends_the_real_address():
    c = client()
    assert get(c, "/api/data", "115.242.215.10, 8.8.8.8").status_code == 403


def test_through_the_load_balancer_the_address_before_it_counts():
    c = client()
    assert get(c, "/api/data", "115.242.215.10, 34.111.211.148").status_code == 200
    assert get(c, "/api/data", "8.8.8.8, 34.111.211.148").status_code == 403


def test_health_stays_open_and_an_empty_list_turns_it_off():
    assert get(client(), "/api/health", "8.8.8.8").status_code == 200
    assert get(client(allow=[]), "/api/data", "8.8.8.8").status_code == 200


def test_garbage_header_is_refused():
    assert get(client(), "/api/data", "not-an-ip").status_code == 403


def test_caller_ip_without_proxy_trust_uses_the_socket_peer():
    assert str(caller_ip("1.1.1.1", "115.242.215.10", LB, trust_proxy=False)) == "115.242.215.10"
