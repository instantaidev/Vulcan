"""REL-006 (9 Dec 2026): Cloud Scheduler runs the freeze / snapshot / opening work through POST
/api/internal/scheduled-run with a Google-signed ID token; a background thread cannot be trusted on Cloud Run."""

import threading

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import config, scheduled_run
from app.ip_allowlist import IpAllowlistMiddleware, parse_networks
from app.planning import scheduler
from tests.api_helpers import make_api
from app.auth.container import set_container

INVOKER = "sap-scheduler@p.iam.gserviceaccount.com"
AUD = "https://sap-dashboard-x.a.run.app"
HEADERS = {"X-Requested-With": "fetch", "Content-Type": "application/json"}  # what the Cloud Scheduler job sends


@pytest.fixture
def world(monkeypatch):
    monkeypatch.setattr(config, "SCHEDULER_INVOKER", INVOKER)
    monkeypatch.setattr(config, "SCHEDULER_AUDIENCE", AUD)
    monkeypatch.setattr(config, "scheduled_sources", lambda: ["bigquery"])
    calls = []
    monkeypatch.setattr(scheduler, "_run", lambda c, sources: calls.append(sources) or ["December 2026 frozen"])

    def verify(token, audience):
        if token == "good":
            return {"email": INVOKER, "email_verified": True, "aud": audience}
        if token == "other":
            return {"email": "someone@p.iam.gserviceaccount.com", "email_verified": True}
        if token == "unverified":
            return {"email": INVOKER, "email_verified": False}
        raise ValueError("bad signature")
    monkeypatch.setattr(scheduled_run, "verify_token", verify)
    api = make_api()  # real login (AUTH_MODE=local): the CSRF check is on, as in production
    yield api, calls
    set_container(None)


def post(api, token=None, headers=HEADERS):
    h = dict(headers)
    if token:
        h["Authorization"] = f"Bearer {token}"
    return api.client.post("/api/internal/scheduled-run", content="{}", headers=h)


def test_a_valid_scheduler_token_runs_the_work(world):
    api, calls = world
    r = post(api, "good")
    assert r.status_code == 200 and r.json() == {"ok": True, "sources": ["bigquery"], "results": ["December 2026 frozen"]}
    assert calls == [["bigquery"]]


@pytest.mark.parametrize("token,status", [(None, 401), ("forged", 401), ("other", 403), ("unverified", 403)])
def test_anyone_else_is_refused_and_nothing_runs(world, token, status):
    api, calls = world
    assert post(api, token).status_code == status and calls == []


def test_without_settings_the_endpoint_does_not_exist(world, monkeypatch):
    api, calls = world
    monkeypatch.setattr(config, "SCHEDULER_INVOKER", "")
    assert post(api, "good").status_code == 404 and calls == []


def test_the_csrf_check_still_applies_to_other_callers(world):
    api, calls = world
    assert post(api, "good", headers={}).status_code == 403 and calls == []  # no X-Requested-With


def test_one_run_at_a_time(world, monkeypatch):
    api, _ = world
    started, release = threading.Event(), threading.Event()
    def slow(c, s):
        started.set()
        release.wait(5)
        return ["done"]
    monkeypatch.setattr(scheduler, "_run", slow)
    first = threading.Thread(target=lambda: scheduler.run_once(None, ["bigquery"]))
    first.start()
    started.wait(5)
    try:
        assert scheduler.run_once(None, ["bigquery"]) == [scheduler.BUSY]
    finally:
        release.set()
        first.join(5)
    assert scheduler.run_once(None, ["bigquery"]) == ["done"]


def test_the_ip_allowlist_lets_only_this_path_and_health_through():
    app = FastAPI()
    app.add_middleware(IpAllowlistMiddleware, allow=parse_networks("10.0.0.0/8"), trusted=[], trust_proxy=False)

    @app.post("/api/internal/scheduled-run")
    def run():
        return {"reached": True}

    @app.post("/api/other")
    def other():
        return {"reached": True}
    c = TestClient(app)  # the test client's address is not in 10.0.0.0/8
    assert c.post("/api/internal/scheduled-run").json() == {"reached": True}  # the token is its gate
    assert c.post("/api/other").status_code == 403


def test_sources_ignore_the_thread_switch(monkeypatch):
    monkeypatch.setattr(config, "allowed_data_sources", lambda: ["simulated", "bigquery"])
    monkeypatch.setenv("FREEZE_SCHEDULER", "off")
    assert config.freeze_sources() == [] and config.scheduled_sources() == ["bigquery"]
