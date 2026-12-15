"""Manual "Refresh from SAP" (management). The VM `sap-test` is the only machine SAP accepts (whitelisted IP), so it
does the work; the dashboard only asks (client, 9 Dec 2026):

1. a management click writes a `queued` row in `data_refresh` and publishes {id, requestedBy, requestedAt} to the
   Pub/Sub topic SAP_REFRESH_TOPIC;
2. if the VM is stopped (it sleeps after an idle hour), the dashboard starts it;
3. the refresh agent on the VM (deploy/vm/vulcan_refresh_agent.py) receives the message, runs the SAP pull and the
   view rebuild (`vulcan_sap_raw_to_bigquery.py --build-views`) and writes running / done / failed on the same row.
   The nightly 10 PM pull goes through the same agent (the VM wakes at 9:50 PM), with requestedBy "Nightly schedule".

Progress (tables loaded so far) comes from the loader's `etl_load_log`. One refresh at a time; none within 30 minutes
of the last good one. The browser never calls Google or SAP.
"""

from __future__ import annotations

import json
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone

from .. import config
from .services import error

COOL_DOWN = timedelta(minutes=30)   # after a good refresh, before the next may be asked for
SLOW_AFTER = timedelta(minutes=45)  # a refresh still running after this is "taking longer than usual"
START_GRACE = timedelta(minutes=10)  # a queued request whose VM is still not running after this did not start
ACTIVE = ("queued", "running")
NIGHTLY = "Nightly schedule (10 PM)"
CACHE_SECONDS = 10
_lock = threading.Lock()
_cache: dict = {"at": 0.0, "value": None}
_vm_factory = None      # () -> object with .state() and .start(); injected by tests
_bus_factory = None     # () -> object with .publish(dict)
_log_factory = None     # () -> object with .since(datetime) -> rows of etl_load_log


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _when(text) -> datetime | None:
    if not text:
        return None
    if isinstance(text, datetime):
        return text if text.tzinfo else text.replace(tzinfo=timezone.utc)
    try:
        d = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _iso(d: datetime | None) -> str | None:
    return d.isoformat(timespec="seconds") if d else None


# ------------------------------------------------------------------------------------------- Google, behind seams
def _session():
    import google.auth
    from google.auth.transport.requests import AuthorizedSession
    creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    return AuthorizedSession(creds)


class SapVm:
    """The VM, through the Compute API: the dashboard may only read its state and start it."""

    def __init__(self, project: str, zone: str, name: str):
        self.url = f"https://compute.googleapis.com/compute/v1/projects/{project}/zones/{zone}/instances/{name}"
        self._s = None

    def _http(self):
        self._s = self._s or _session()
        return self._s

    def state(self) -> str:
        """RUNNING, STAGING, PROVISIONING, STOPPING, TERMINATED, ..."""
        r = self._http().get(self.url, params={"fields": "status"}, timeout=15)
        r.raise_for_status()
        return r.json().get("status", "UNKNOWN")

    def start(self) -> None:
        self._http().post(f"{self.url}/start", timeout=30).raise_for_status()


class Bus:
    """The Pub/Sub topic the VM's refresh agent listens to."""

    def __init__(self, project: str, topic: str):
        self.url = f"https://pubsub.googleapis.com/v1/projects/{project}/topics/{topic}:publish"
        self._s = None

    def publish(self, body: dict) -> None:
        import base64
        self._s = self._s or _session()
        data = base64.b64encode(json.dumps(body).encode()).decode()
        self._s.post(self.url, json={"messages": [{"data": data}]}, timeout=15).raise_for_status()


class LoadLog:
    """Per-table results of the loader (`etl_load_log` in the raw dataset; the dashboard may read this table only)."""

    def since(self, start: datetime) -> list[dict]:
        from google.cloud import bigquery
        from .bigquery_source import _client
        table = f"`{config.BQ_PROJECT}.{config.BQ_RAW_DATASET or 'vulcan_sap_prd_raw'}.etl_load_log`"
        cfg = bigquery.QueryJobConfig(maximum_bytes_billed=config.BQ_APP_MAX_BYTES,
                                      query_parameters=[bigquery.ScalarQueryParameter("t", "TIMESTAMP", start)])
        sql = (f"SELECT sap_table, status, error FROM {table} WHERE started_at >= @t "
               "QUALIFY ROW_NUMBER() OVER (PARTITION BY sap_table ORDER BY finished_at DESC) = 1")
        return [dict(r) for r in _client().query(sql, job_config=cfg, location=config.BQ_LOCATION).result()]


def _vm():
    return _vm_factory() if _vm_factory else SapVm(config.BQ_PROJECT, config.SAP_VM_ZONE, config.SAP_VM_NAME)


def _bus():
    return _bus_factory() if _bus_factory else Bus(config.BQ_PROJECT, config.SAP_REFRESH_TOPIC)


def _log():
    return _log_factory() if _log_factory else LoadLog()


def forget() -> None:
    with _lock:
        _cache.update(at=0.0, value=None)


# ------------------------------------------------------------------------------------------------------- status
def _progress(started: datetime | None) -> dict | None:
    if not started:
        return None
    try:
        rows = _log().since(started)
    except Exception:  # noqa: BLE001  (no access, BigQuery down): the button works without progress
        return None
    ok = [r["sap_table"] for r in rows if str(r.get("status", "")).startswith("SUCCESS")]
    bad = sorted(r["sap_table"] for r in rows if not str(r.get("status", "")).startswith("SUCCESS"))
    total = config.SAP_TABLES
    return {"tables": len(ok), "failed": bad, "total": total, "phase": "views" if len(ok) >= total else "sap"}


def _effective(row: dict, vm: str, now: datetime) -> tuple[str, str | None]:
    """The request's state, allowing for a VM that stopped or never started under it."""
    status, message = row["status"], row.get("message")
    asked = _when(row.get("requested_at"))
    if status == "running" and vm not in ("RUNNING", "UNKNOWN"):
        return "failed", "The SAP machine stopped during the refresh. Please try again."
    if status == "queued" and vm not in ("RUNNING", "STAGING", "PROVISIONING", "UNKNOWN") and asked and now - asked > START_GRACE:
        return "failed", "The SAP machine did not start. Please try again."
    return status, message


def _build(repo, now: datetime) -> dict:
    try:
        vm = _vm().state()
    except Exception:  # noqa: BLE001
        vm = "UNKNOWN"
    rows = repo.refresh_requests(20)
    latest_row = next((r for r in rows if r["id"] != "runner-heartbeat"), None)
    out = {"enabled": config.REFRESH_BUTTON, "vm": vm, "runnerAlive": vm == "RUNNING", "latest": None,
           "canRequest": False, "reason": None, "coolDownUntil": None}
    if latest_row:
        state, message = _effective(latest_row, vm, now)
        started = _when(latest_row.get("started_at"))
        progress = _progress(started) if state in ("running", "done", "failed") else None
        phase = progress["phase"] if progress and state == "running" else None
        if state == "queued":
            phase = "starting" if vm != "RUNNING" else "queued"
        out["latest"] = {
            "id": latest_row["id"], "status": state, "requestedBy": latest_row["requested_by"],
            "requestedAt": latest_row["requested_at"], "startedAt": latest_row.get("started_at"),
            "finishedAt": latest_row.get("finished_at"), "message": message, "progress": progress, "phase": phase,
            "trigger": "scheduled" if latest_row["requested_by"] == NIGHTLY else "dashboard",
            "slow": state == "running" and bool(started and now - started > SLOW_AFTER)}
    reason, until = None, None
    if out["latest"] and out["latest"]["status"] in ACTIVE:
        reason = "A refresh is already in progress."
    elif vm in ("STOPPING", "SUSPENDING"):
        reason = "The SAP machine is shutting down. Please try again in a minute."
    elif vm == "UNKNOWN":
        reason = "The SAP machine cannot be reached just now. Please try again in a few minutes."
    else:
        good = next((r for r in rows if r["status"] == "done"), None)
        finished = _when(good.get("finished_at")) if good else None
        if finished and now - finished < COOL_DOWN:
            reason, until = "The data was refreshed less than 30 minutes ago.", finished + COOL_DOWN
    out["reason"] = reason if out["enabled"] else "Manual refresh is off."
    out["canRequest"] = out["enabled"] and reason is None
    out["coolDownUntil"] = _iso(until)
    return out


def status(repo, now: datetime | None = None, fresh: bool = False) -> dict:
    """What the button shows; cached a few seconds so polling does not call Google on every request."""
    now = now or _now()
    with _lock:
        if not fresh and _cache["value"] is not None and time.monotonic() - _cache["at"] < CACHE_SECONDS:
            return _cache["value"]
    value = _build(repo, now)
    with _lock:
        _cache.update(at=time.monotonic(), value=value)
    return value


def request(repo, user: str, now: datetime | None = None) -> dict:
    """Ask the VM for a refresh, starting the VM if it sleeps. 409 while one is queued or running, within the
    cool-down, or while the machine is shutting down."""
    now = now or _now()
    with _lock:
        _cache.update(at=0.0, value=None)
    st = status(repo, now, fresh=True)
    if not st["canRequest"]:
        raise error(409, st["reason"] or "A refresh cannot be started just now.")
    row = {"id": uuid.uuid4().hex, "requested_by": user, "requested_at": _iso(now), "status": "queued",
           "started_at": None, "finished_at": None, "message": None}
    try:
        _bus().publish({"id": row["id"], "requestedBy": user, "requestedAt": row["requested_at"]})
    except Exception:  # noqa: BLE001
        raise error(502, "The refresh could not be sent to the SAP machine. Please try again in a few minutes.") from None
    repo.add_refresh_request(row)
    if st["vm"] != "RUNNING":
        try:
            _vm().start()
        except Exception:  # noqa: BLE001  (the request stays queued; the 9:50 PM start would still pick it up)
            raise error(502, "The SAP machine could not be started. Please try again in a few minutes.") from None
    return status(repo, now, fresh=True)
