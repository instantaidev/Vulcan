"""Refresh from SAP through the VM (9 Dec 2026): the button publishes to Pub/Sub and starts the VM if it sleeps; the VM's
agent does the work and writes the request row. Google is faked here."""

from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException

from app import config
from app.auth.container import set_container
from app.planning import data_refresh as dr
from app.planning import lines as plan_lines
from tests.api_helpers import HEADERS, make_api
from tests.test_planning_api import client_for

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)
iso = lambda d: d.isoformat(timespec="seconds")


class Vm:
    def __init__(self, state="TERMINATED", fail_start=False):
        self.st, self.started, self.fail_start = state, 0, fail_start

    def state(self):
        if self.st == "ERROR":
            raise OSError("compute down")
        return self.st

    def start(self):
        if self.fail_start:
            raise OSError("quota")
        self.started += 1
        self.st = "STAGING"


class Bus:
    def __init__(self, fail=False):
        self.sent, self.fail = [], fail

    def publish(self, body):
        if self.fail:
            raise OSError("pubsub down")
        self.sent.append(body)


class Log:
    def __init__(self, rows=None):
        self.rows = rows or []

    def since(self, start):
        return self.rows


class Repo:
    def __init__(self, rows=None):
        self.rows = list(rows or [])

    def refresh_requests(self, limit=20):
        return sorted(self.rows, key=lambda r: r.get("requested_at") or "", reverse=True)[:limit]

    def add_refresh_request(self, row):
        self.rows.append(dict(row))


def row(rid, status, asked, by="Bo Boss", started=None, finished=None, message=None):
    return {"id": rid, "requested_by": by, "requested_at": iso(asked), "status": status,
            "started_at": iso(started) if started else None, "finished_at": iso(finished) if finished else None, "message": message}


@pytest.fixture
def world(monkeypatch):
    monkeypatch.setattr(config, "REFRESH_BUTTON", True)
    monkeypatch.setattr(config, "SAP_TABLES", 3)
    vm, bus, log = Vm(), Bus(), Log()
    monkeypatch.setattr(dr, "_vm_factory", lambda: vm)
    monkeypatch.setattr(dr, "_bus_factory", lambda: bus)
    monkeypatch.setattr(dr, "_log_factory", lambda: log)
    dr.forget()
    yield vm, bus, log
    dr.forget()


def test_a_click_while_the_vm_sleeps_publishes_and_starts_it(world):
    vm, bus, _ = world
    repo = Repo()
    st = dr.status(repo, NOW, fresh=True)
    assert st["canRequest"] and st["vm"] == "TERMINATED" and not st["runnerAlive"]  # a sleeping VM does not block the button
    st = dr.request(repo, "Bo Boss", NOW)
    assert vm.started == 1 and len(bus.sent) == 1 and bus.sent[0]["requestedBy"] == "Bo Boss"
    assert bus.sent[0]["id"] == repo.rows[0]["id"] and repo.rows[0]["status"] == "queued"
    assert st["latest"]["status"] == "queued" and st["latest"]["phase"] == "starting" and not st["canRequest"]
    with pytest.raises(HTTPException) as e:  # a second click while it is queued
        dr.request(repo, "Other", NOW)
    assert e.value.status_code == 409 and vm.started == 1 and len(bus.sent) == 1


def test_a_running_vm_is_not_started_again(world):
    vm, bus, _ = world
    vm.st = "RUNNING"
    st = dr.request(Repo(), "Bo Boss", NOW)
    assert vm.started == 0 and len(bus.sent) == 1 and st["latest"]["phase"] == "queued"


def test_progress_then_done_then_the_cool_down(world):
    vm, _, log = world
    vm.st = "RUNNING"
    repo = Repo([row("r1", "running", NOW - timedelta(minutes=5), started=NOW - timedelta(minutes=4))])
    log.rows = [{"sap_table": "VBAK", "status": "SUCCESS", "error": None}]
    st = dr.status(repo, NOW, fresh=True)
    assert st["latest"]["progress"] == {"tables": 1, "failed": [], "total": 3, "phase": "sap"} and st["latest"]["phase"] == "sap"
    log.rows = [{"sap_table": t, "status": "SUCCESS", "error": None} for t in ("VBAK", "VBAP", "KONV")]
    assert dr.status(repo, NOW, fresh=True)["latest"]["phase"] == "views"
    repo.rows[0].update(status="done", finished_at=iso(NOW - timedelta(minutes=10)))
    st = dr.status(repo, NOW, fresh=True)
    assert st["latest"]["status"] == "done" and not st["canRequest"] and "30 minutes" in st["reason"]
    assert st["coolDownUntil"] == "2026-12-09T12:20:00+00:00"
    assert dr.status(repo, NOW + timedelta(minutes=21), fresh=True)["canRequest"]


def test_a_failed_refresh_allows_another_at_once(world):
    vm, _, _ = world
    vm.st = "RUNNING"
    repo = Repo([row("r1", "failed", NOW - timedelta(minutes=20), started=NOW - timedelta(minutes=19),
                     finished=NOW - timedelta(minutes=5), message="SAP tables failed: KONV. The dashboard kept its previous data.")])
    st = dr.status(repo, NOW, fresh=True)
    assert st["latest"]["message"].startswith("SAP tables failed") and st["canRequest"]


def test_the_nightly_run_is_labelled(world):
    vm, _, _ = world
    vm.st = "RUNNING"
    repo = Repo([row("msg-1", "running", NOW, by=dr.NIGHTLY, started=NOW)])
    latest = dr.status(repo, NOW, fresh=True)["latest"]
    assert latest["trigger"] == "scheduled" and latest["requestedBy"] == "Nightly schedule (10 PM)"


def test_a_vm_that_stops_mid_run_or_never_starts(world):
    vm, _, _ = world
    vm.st = "TERMINATED"
    repo = Repo([row("r1", "running", NOW - timedelta(minutes=30), started=NOW - timedelta(minutes=29))])
    st = dr.status(repo, NOW, fresh=True)
    assert st["latest"]["status"] == "failed" and "stopped during the refresh" in st["latest"]["message"] and st["canRequest"]
    repo = Repo([row("r2", "queued", NOW - timedelta(minutes=15))])
    st = dr.status(repo, NOW, fresh=True)
    assert st["latest"]["status"] == "failed" and "did not start" in st["latest"]["message"]
    repo = Repo([row("r3", "queued", NOW - timedelta(minutes=2))])  # just asked: still starting
    assert dr.status(repo, NOW, fresh=True)["latest"]["phase"] == "starting"


def test_shutting_down_unknown_and_switched_off(world, monkeypatch):
    vm, bus, _ = world
    vm.st = "STOPPING"
    st = dr.status(Repo(), NOW, fresh=True)
    assert not st["canRequest"] and "shutting down" in st["reason"]
    vm.st = "ERROR"
    st = dr.status(Repo(), NOW, fresh=True)
    assert not st["canRequest"] and "cannot be reached" in st["reason"] and st["vm"] == "UNKNOWN"
    vm.st = "TERMINATED"
    monkeypatch.setattr(config, "REFRESH_BUTTON", False)
    with pytest.raises(HTTPException) as e:
        dr.request(Repo(), "Bo Boss", NOW)
    assert e.value.status_code == 409 and not bus.sent


def test_pubsub_or_start_failures_are_clear(world):
    vm, bus, _ = world
    bus.fail = True
    repo = Repo()
    with pytest.raises(HTTPException) as e:
        dr.request(repo, "Bo Boss", NOW)
    assert e.value.status_code == 502 and repo.rows == [] and vm.started == 0  # nothing half-done
    bus.fail, vm.fail_start = False, True
    with pytest.raises(HTTPException) as e:
        dr.request(repo, "Bo Boss", NOW)
    assert e.value.status_code == 502 and "could not be started" in e.value.detail and repo.rows[0]["status"] == "queued"


def test_status_is_cached_a_few_seconds(world):
    vm, _, _ = world
    calls = []
    real = vm.state
    vm.state = lambda: calls.append(1) or real()
    dr.status(Repo(), NOW)
    dr.status(Repo(), NOW)
    assert len(calls) == 1


def test_the_api_is_management_only(world):
    vm, bus, _ = world
    plan_lines.forget_seeding()
    api = make_api()
    try:
        api.add_user("boss@example.com", "management", "Bo Boss")
        api.add_user("ana@example.com", "mmp-planner", "Ana Planner")
        boss, ana = client_for(api, "boss@example.com", "management"), client_for(api, "ana@example.com")
        assert ana.get("/api/planning/data-refresh").status_code == 403
        r = ana.post("/api/planning/data-refresh", headers=HEADERS)
        assert r.status_code == 403 and "Only management" in r.text
        st = boss.get("/api/planning/data-refresh").json()
        assert st["canRequest"] and st["latest"] is None
        r = boss.post("/api/planning/data-refresh", headers=HEADERS)
        assert r.status_code == 200 and r.json()["latest"]["requestedBy"] == "Bo Boss" and vm.started == 1 and len(bus.sent) == 1
        assert boss.post("/api/planning/data-refresh", headers=HEADERS).status_code == 409
    finally:
        set_container(None)
