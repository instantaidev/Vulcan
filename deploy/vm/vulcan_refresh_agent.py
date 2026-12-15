#!/usr/bin/env python3
"""SAP refresh agent on the VM sap-test (9 Dec 2026). Runs as a systemd service while the VM is up.

It waits on the Pub/Sub subscription `sap-refresh-vm` (a streaming pull: no polling, no open port) and, for each
request, runs the SAP pull and the dashboard view rebuild:

    . ./.sap_env && python vulcan_sap_raw_to_bigquery.py --build-views

Requests come from the dashboard's Refresh from SAP button (it also starts the VM when it sleeps) and from the
nightly cron (10 PM IST, deploy/vm/install.sh). The request row in `vulcan_app.data_refresh` goes
queued -> running -> done | failed, and the dashboard shows it.

Robust by design:
- one request at a time (flow control 1, plus the loader's own lock);
- the message is acknowledged only after the run, so a VM that dies mid-run gets it again on the next start;
- a request is skipped when a refresh has already finished after it was asked for (so a redelivery or a burst of
  clicks never pulls SAP twice);
- the SAP password never passes through here: the loader reads it from .sap_env in its own shell.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import os
import re
import subprocess
import sys
from pathlib import Path

PROJECT = os.environ.get("GCP_PROJECT", "glossy-grin-512906-a8")
SUBSCRIPTION = os.environ.get("SAP_REFRESH_SUBSCRIPTION", "sap-refresh-vm")
APP_DATASET = os.environ.get("BQ_APP_DATASET", "vulcan_app")
LOCATION = os.environ.get("BQ_LOCATION", "asia-south1")
APP_DIR = Path(os.environ.get("SAP_APP_DIR", Path(__file__).resolve().parent))
PYTHON = os.environ.get("SAP_PYTHON", str(APP_DIR / ".venv" / "bin" / "python"))
LOG_DIR = Path(os.environ.get("SAP_REFRESH_LOG_DIR", Path.home() / "refresh-logs"))
BUSY_FLAG = Path(os.environ.get("SAP_REFRESH_BUSY_FLAG", "/run/vulcan-refresh/busy"))  # the idle check reads it
NIGHTLY = "Nightly schedule (10 PM)"
MAX_RUN_SECONDS = 3 * 3600
# The system install (deploy/vm-system, client VM) runs this command instead of `. ./.sap_env && python loader`: it reads
# the SAP password from Secret Manager itself. Unset = the old per-user install.
REFRESH_CMD = os.environ.get("SAP_REFRESH_CMD", "")

log = logging.getLogger("refresh-agent")


def now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def iso(d: dt.datetime) -> str:
    return d.isoformat(timespec="seconds")


def parse_request(data: bytes, message_id: str, published: dt.datetime) -> dict:
    """{id, requestedBy, requestedAt} from the message; anything missing gets a safe default."""
    try:
        body = json.loads(data.decode() or "{}")
    except (ValueError, UnicodeDecodeError):
        body = {}
    # test requests (never sent by the dashboard): a few small tables, no BigQuery write, no view build
    tables = [t for t in body.get("testTables") or [] if isinstance(t, str) and re.fullmatch(r"[A-Z0-9_]{2,16}", t)][:3]
    return {"id": str(body.get("id") or f"msg-{message_id}"), "requestedBy": str(body.get("requestedBy") or NIGHTLY)[:200],
            "requestedAt": str(body.get("requestedAt") or iso(published)), "testTables": tables}


def outcome(code: int, tail: str) -> tuple[str, str | None]:
    """The request's final status and message from the loader's exit code and the end of its output."""
    if code == 0:
        return "done", None
    if code == 3:
        return "failed", "Another SAP pull was already running on the SAP machine. Please try again after it finishes."
    failed = next((line.split("failed:", 1)[1].strip() for line in reversed(tail.splitlines()) if "table(s) failed:" in line), None)
    if failed:
        return "failed", f"SAP tables failed: {failed}. The dashboard kept its previous data."
    if "rebuilding the dashboard views failed" in tail:
        return "failed", "SAP data was pulled, but rebuilding the dashboard failed. The dashboard kept its previous data."
    return "failed", f"The refresh failed (exit {code}). The dashboard kept its previous data."


class Store:
    """`vulcan_app.data_refresh` through BigQuery DML (the dashboard writes the same table)."""

    def __init__(self):
        from google.cloud import bigquery
        self.bq = bigquery
        self.client = bigquery.Client(project=PROJECT, location=LOCATION)
        self.table = f"`{PROJECT}.{APP_DATASET}.data_refresh`"

    def _run(self, sql: str, **params) -> list:
        P = self.bq.ScalarQueryParameter
        cfg = self.bq.QueryJobConfig(maximum_bytes_billed=100 * 1024**2,
                                     query_parameters=[P(k, "STRING", v) for k, v in params.items()])
        return list(self.client.query(sql, job_config=cfg).result())

    def done_since(self, asked: str) -> bool:
        rows = self._run(f"SELECT COUNT(*) n FROM {self.table} WHERE status = 'done' AND finished_at > @asked", asked=asked)
        return bool(rows and rows[0]["n"])

    def ensure(self, req: dict) -> None:
        """The dashboard writes its row when the button is pressed; the nightly request has none yet."""
        self._run(f"INSERT INTO {self.table} (id, requested_by, requested_at, status) SELECT @id, @by, @at, 'queued' "
                  f"FROM (SELECT 1) WHERE NOT EXISTS (SELECT 1 FROM {self.table} WHERE id = @id)",
                  id=req["id"], by=req["requestedBy"], at=req["requestedAt"])

    def mark(self, rid: str, status: str, message: str | None = None, started: str | None = None,
             finished: str | None = None) -> None:
        sets, params = ["status = @status"], {"id": rid, "status": status}
        for col, val in (("message", message), ("started_at", started), ("finished_at", finished)):
            if val is not None:
                sets.append(f"{col} = @{col}")
                params[col] = val
        self._run(f"UPDATE {self.table} SET {', '.join(sets)} WHERE id = @id", **params)


def run_refresh(rid: str, test_tables: list[str] | None = None) -> tuple[int, str]:
    """The loader with --build-views, in its own shell with .sap_env; output to one log file per request. A test
    request reads only its few tables into files (--no-bq) and builds nothing."""
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    out = LOG_DIR / f"refresh-{dt.datetime.now():%Y%m%d-%H%M%S}-{rid[:8]}.log"
    cmd = refresh_command(test_tables)
    with open(out, "w") as fh:
        try:
            code = subprocess.run(cmd, cwd=APP_DIR, stdout=fh, stderr=subprocess.STDOUT, timeout=MAX_RUN_SECONDS).returncode
        except subprocess.TimeoutExpired:
            code = 124
    tail = out.read_text(errors="replace")[-4000:]
    return code, tail


def refresh_command(test_tables: list[str] | None = None, refresh_cmd: str | None = None) -> list[str]:
    """The command one request runs: a full pull with the view rebuild, or a small test (a few tables, no BigQuery)."""
    args = ["--tables", *test_tables, "--no-bq"] if test_tables else ["--build-views"]
    command = REFRESH_CMD if refresh_cmd is None else refresh_cmd
    if command:
        return [command, *args]
    return ["bash", "-c", f'set -a; . ./.sap_env; set +a; exec "{PYTHON}" vulcan_sap_raw_to_bigquery.py {" ".join(args)}']


def handle(req: dict, store, runner=run_refresh) -> str:
    """One request, start to finish. Returns the final status."""
    store.ensure(req)
    if store.done_since(req["requestedAt"]):
        store.mark(req["id"], "done", "A refresh finished after this was asked for; nothing more to pull.",
                   finished=iso(now()))
        return "done"
    store.mark(req["id"], "running", started=iso(now()))
    BUSY_FLAG.parent.mkdir(parents=True, exist_ok=True)
    BUSY_FLAG.write_text(req["id"])
    try:
        code, tail = runner(req["id"], req.get("testTables") or None)
    finally:
        BUSY_FLAG.unlink(missing_ok=True)
    status, message = outcome(code, tail)
    if req.get("testTables"):  # a test never counts as a refresh (no cool-down, no "done")
        status = f"test-{status}"
    store.mark(req["id"], status, message, finished=iso(now()))
    log.info("request %s by %s: %s%s", req["id"], req["requestedBy"], status, f" ({message})" if message else "")
    return status


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stdout)
    from google.cloud import pubsub_v1
    store = Store()
    subscriber = pubsub_v1.SubscriberClient()
    path = subscriber.subscription_path(PROJECT, SUBSCRIPTION)

    def callback(message):
        req = parse_request(message.data, message.message_id, message.publish_time)
        log.info("request %s from %s (asked %s)", req["id"], req["requestedBy"], req["requestedAt"])
        try:
            handle(req, store)
        except Exception:  # noqa: BLE001  (BigQuery down...): not acknowledged, so Pub/Sub delivers it again later
            log.exception("request %s could not be handled; it will be retried", req["id"])
            message.nack()
            return
        message.ack()

    flow = pubsub_v1.types.FlowControl(max_messages=1, max_lease_duration=MAX_RUN_SECONDS + 600)
    log.info("waiting for refresh requests on %s", path)
    future = subscriber.subscribe(path, callback=callback, flow_control=flow)
    with subscriber:
        future.result()  # runs until the service stops; systemd restarts it on any error


if __name__ == "__main__":
    main()
