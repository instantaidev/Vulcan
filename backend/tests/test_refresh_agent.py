"""The VM's refresh agent (deploy/vm/vulcan_refresh_agent.py): request parsing, outcome, and one request end to end."""

import datetime as dt
import importlib.util
from pathlib import Path

SPEC = importlib.util.spec_from_file_location("agent", Path(__file__).resolve().parents[2] / "deploy/vm/vulcan_refresh_agent.py")
agent = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(agent)
PUB = dt.datetime(2026, 12, 9, 16, 30, tzinfo=dt.timezone.utc)


def test_parse_request():
    assert agent.parse_request(b'{"id":"a1","requestedBy":"Bo Boss","requestedAt":"2026-12-09T10:00:00+00:00"}', "7", PUB) == \
        {"id": "a1", "requestedBy": "Bo Boss", "requestedAt": "2026-12-09T10:00:00+00:00", "testTables": []}
    # a test request: only well-formed table names, at most 3
    assert agent.parse_request(b'{"testTables":["TVM1T","x; rm -rf /","KNA1","T179T","TVV5T"]}', "9", PUB)["testTables"] == \
        ["TVM1T", "KNA1", "T179T"]
    # the nightly cron sends only requestedBy; junk gets safe defaults
    assert agent.parse_request(b'{"requestedBy":"Nightly schedule (10 PM)"}', "7", PUB) == \
        {"id": "msg-7", "requestedBy": "Nightly schedule (10 PM)", "requestedAt": "2026-12-09T16:30:00+00:00", "testTables": []}
    assert agent.parse_request(b"not json", "8", PUB)["requestedBy"] == agent.NIGHTLY


def test_outcome():
    assert agent.outcome(0, "") == ("done", None)
    assert "already running" in agent.outcome(3, "")[1]
    tail = "...\n2 table(s) failed: KONV, VBAP\nThe dashboard views were NOT rebuilt"
    assert agent.outcome(1, tail) == ("failed", "SAP tables failed: KONV, VBAP. The dashboard kept its previous data.")
    assert "rebuilding the dashboard failed" in agent.outcome(1, "[FAIL] rebuilding the dashboard views failed (exit 1).")[1]
    assert agent.outcome(124, "")[1].startswith("The refresh failed (exit 124)")


class Store:
    def __init__(self, done_since=False):
        self.calls, self.done = [], done_since

    def ensure(self, req):
        self.calls.append(("ensure", req["id"]))

    def done_since(self, asked):
        return self.done

    def mark(self, rid, status, message=None, started=None, finished=None):
        self.calls.append((status, message))


def test_handle_runs_and_marks(tmp_path, monkeypatch):
    monkeypatch.setattr(agent, "BUSY_FLAG", tmp_path / "busy")
    seen = []

    def runner(rid, tables=None):
        seen.append((agent.BUSY_FLAG.exists(), rid))  # the idle check sees the run
        return 0, "Dashboard views rebuilt."
    store = Store()
    req = {"id": "a1", "requestedBy": "Bo Boss", "requestedAt": "2026-12-09T10:00:00+00:00"}
    assert agent.handle(req, store, runner) == "done"
    assert seen == [(True, "a1")] and not agent.BUSY_FLAG.exists()
    assert store.calls == [("ensure", "a1"), ("running", None), ("done", None)]


def test_handle_skips_when_a_newer_refresh_finished(tmp_path, monkeypatch):
    monkeypatch.setattr(agent, "BUSY_FLAG", tmp_path / "busy")
    store = Store(done_since=True)
    ran = []
    req = {"id": "a1", "requestedBy": "Bo Boss", "requestedAt": "2026-12-09T10:00:00+00:00"}
    assert agent.handle(req, store, lambda rid, tables=None: ran.append(rid) or (0, "")) == "done"
    assert ran == [] and store.calls[-1][0] == "done" and "nothing more to pull" in store.calls[-1][1]


def test_handle_failure_clears_the_busy_flag(tmp_path, monkeypatch):
    monkeypatch.setattr(agent, "BUSY_FLAG", tmp_path / "busy")
    store = Store()
    req = {"id": "a2", "requestedBy": "Bo Boss", "requestedAt": "x"}
    assert agent.handle(req, store, lambda rid, tables=None: (1, "1 table(s) failed: KONV")) == "failed"
    assert not agent.BUSY_FLAG.exists() and store.calls[-1] == ("failed", "SAP tables failed: KONV. The dashboard kept its previous data.")


def test_a_test_request_never_counts_as_a_refresh(tmp_path, monkeypatch):
    monkeypatch.setattr(agent, "BUSY_FLAG", tmp_path / "busy")
    store, got = Store(), []
    req = {"id": "t1", "requestedBy": "test", "requestedAt": "x", "testTables": ["TVM1T"]}
    assert agent.handle(req, store, lambda rid, tables=None: got.append(tables) or (0, "")) == "test-done"
    assert got == [["TVM1T"]] and store.calls[-1] == ("test-done", None)


def test_refresh_command_old_and_system_install():
    # system install (client VM): the run script that reads the SAP password from Secret Manager
    assert agent.refresh_command(None, "/opt/vulcan/bin/sap-pull") == ["/opt/vulcan/bin/sap-pull", "--build-views"]
    assert agent.refresh_command(["TVM1T"], "/opt/vulcan/bin/sap-pull") == ["/opt/vulcan/bin/sap-pull", "--tables", "TVM1T", "--no-bq"]
    # old per-user install: the .sap_env shell, as before
    old = agent.refresh_command(None, "")
    assert old[:2] == ["bash", "-c"] and ". ./.sap_env" in old[2] and old[2].endswith("vulcan_sap_raw_to_bigquery.py --build-views")
