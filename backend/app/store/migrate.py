"""One-off copy of the SQLite app database into BigQuery (change move-app-store-to-bigquery, D7).

    python -m app.store.migrate --from data/app.db [--dry-run] [--force] [--old-dataset vulcan_sap_qas_app]

Creates the datasets and tables, batch-loads every table (WRITE_TRUNCATE load jobs, not streaming), copies `department_member`
from the old app dataset, compares the row counts of each table, and records `store_meta.migrated_at`. Sessions are not copied:
they are signed cookies now, so everyone signs in once more. Password hashes go to the secure dataset only. A second run is
refused unless `--force`. This module is the only code that still reads the SQLite file.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .bq import Backend, TABLES


def _ts(v):
    return None if v is None else datetime.fromtimestamp(float(v), tz=timezone.utc)


def _text(v):
    return None if v is None else str(v)


def _read(db: sqlite3.Connection, table: str) -> list[sqlite3.Row]:
    try:
        return db.execute(f"SELECT * FROM {table}").fetchall()  # noqa: S608 (fixed names below)
    except sqlite3.OperationalError:
        return []  # an older file without the table (for example the planning tables)


def _col(r: sqlite3.Row, name: str, default=None):
    return r[name] if name in r.keys() else default


def convert(db: sqlite3.Connection) -> dict[str, list[dict]]:
    """Every SQLite table as rows of the BigQuery tables. Sessions are not read."""
    out: dict[str, list[dict]] = {name: [] for name in TABLES if name not in ("department_member", "store_meta")}
    for r in _read(db, "users"):
        out["users"].append({"id": r["id"], "email": r["email"], "display_name": r["display_name"], "persona_id": r["persona_id"],
                             "scope": r["scope"], "is_admin": bool(r["is_admin"]), "disabled": bool(r["disabled"]),
                             "created_at": _ts(r["created_at"]), "designation": _col(r, "designation"), "prefs": _col(r, "prefs"),
                             "source": _col(r, "source"), "directory_departments": _col(r, "directory_departments"),
                             "password_issued_by": _col(r, "password_issued_by")})
        out["user_secrets"].append({"user_id": r["id"], "password_hash": r["password_hash"], "session_version": 0,
                                    "updated_at": _ts(r["created_at"])})
    for r in _read(db, "password_history"):
        out["password_history"].append({"id": uuid.uuid4().hex, "user_id": r["user_id"], "password_hash": r["password_hash"],
                                        "created_at": _ts(r["created_at"])})
    for r in _read(db, "otp_challenges"):
        out["otp_challenges"].append({"id": r["id"], "user_id": r["user_id"], "code_hmac": r["code_hmac"], "created_at": _ts(r["created_at"]),
                                      "expires_at": _ts(r["expires_at"]), "attempts": r["attempts"], "consumed": bool(r["consumed"]),
                                      "cancelled": bool(r["cancelled"])})
    for r in _read(db, "reset_tokens"):
        out["reset_tokens"].append({"id": r["id"], "token_hash": r["token_hash"], "user_id": r["user_id"], "challenge_id": r["challenge_id"],
                                    "created_at": _ts(r["created_at"]), "expires_at": _ts(r["expires_at"]), "used": bool(r["used"])})
    for r in _read(db, "lockout_clears"):
        out["lockout_clears"].append({"email": r["email"], "at": _ts(r["at"])})
    for r in _read(db, "personas"):
        body = json.loads(r["data"])
        out["personas"].append({"id": r["id"], "audience": body.get("audience"), "body": r["data"], "updated_at": None, "updated_by": None})
    for r in _read(db, "auth_events"):
        out["auth_events"].append({"id": str(r["id"]), "at": _ts(r["at"]), "event": r["event"], "outcome": r["outcome"], "user_id": r["user_id"],
                                   "identifier_hash": r["identifier_hash"], "ip": r["ip"], "user_agent": r["user_agent"], "detail": r["detail"]})
    for r in _read(db, "plan_line_state"):
        out["plan_line_state"].append({k: r[k] for k in ("source", "line_id", "planned_fy", "planned_week", "status", "remarks", "delay_reason",
                                                          "delay_remarks", "communicated_fy", "communicated_week", "version", "updated_by", "updated_at")})
    for r in _read(db, "plan_line_audit"):
        out["plan_line_audit"].append({"id": str(r["id"]), "source": r["source"], "line_id": r["line_id"], "at": r["at"], "user": r["user"],
                                       "field": r["field"], "old": _text(r["old"]), "new": _text(r["new"])})
    for r in _read(db, "plan_freezes"):
        out["plan_freezes"].append({"source": r["source"], "month": r["month"], "frozen_at": r["frozen_at"], "frozen_by": r["frozen_by"],
                                    "forced": bool(r["forced"])})
    for r in _read(db, "plan_baselines"):
        out["plan_baselines"].append({k: r[k] for k in ("source", "month", "line_id", "division", "customer_id", "planned_fy", "planned_week", "value",
                                                         "open_qty", "ready_qty", "unit_price", "sap_status", "order_type") if k in r.keys()})
    return out


def run(sqlite_path: str, backend: Backend, *, dry_run: bool = False, force: bool = False, old_members=None, out=print) -> int:
    """Copy and verify. `old_members()` returns the rows of the old `department_member` (None: leave that table alone).
    Returns 0 when every count matches, 1 otherwise (or 2 when refused)."""
    path = Path(sqlite_path)
    if not path.is_file():
        out(f"No SQLite file at {path}.")
        return 2
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)  # never written
    db.row_factory = sqlite3.Row
    try:
        tables = convert(db)
    finally:
        db.close()
    members = old_members() if old_members else None
    if members is not None:
        tables["department_member"] = members
    want = {name: len(rows) for name, rows in tables.items()}
    out("Source rows: " + ", ".join(f"{n}={c}" for n, c in want.items()))
    if dry_run:
        out("Dry run: nothing was written.")
        return 0
    backend.ensure_schema()
    done = [r for r in backend.rows("store_meta") if r["key"] == "migrated_at"]
    if done and not force:
        out(f"Already migrated at {done[0]['value']}. Re-running replaces everything written to BigQuery since: use --force to do it anyway.")
        return 2
    for name, rows in tables.items():
        backend.replace_all(name, rows)
    got = {name: len(backend.rows(name)) for name in tables}
    bad = {n: (want[n], got[n]) for n in want if want[n] != got[n]}
    for n in want:
        out(f"  {n:<18} {want[n]:>6} -> {got[n]:>6} {'ok' if n not in bad else 'MISMATCH'}")
    if bad:
        out(f"Counts do not match for {', '.join(bad)}. The migration is NOT recorded.")
        return 1
    backend.upsert("store_meta", {"key": "migrated_at", "value": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                  "updated_at": datetime.now(timezone.utc)})
    out("Migrated. Set APP_STORE=bigquery and redeploy; everyone signs in once more.")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m app.store.migrate", description=__doc__.split("\n\n")[0])
    ap.add_argument("--from", dest="source", required=True, help="the SQLite file, for example data/app.db")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--old-dataset", default=None, help="the old app dataset holding department_member (default vulcan_sap_qas_app)")
    args = ap.parse_args(argv)
    from .. import config  # loads backend/.env
    from ..auth.settings import AuthSettings
    from .bq import BqSettings, make_backend
    s = AuthSettings.from_env()
    if not (config.BQ_PROJECT and config.BQ_LOCATION):
        print("BQ_PROJECT and BQ_LOCATION must be set (backend/.env).")
        return 2
    backend = make_backend(BqSettings(config.BQ_PROJECT, config.BQ_LOCATION, s.bq_app_dataset, s.bq_secure_dataset))
    old = args.old_dataset or "vulcan_sap_qas_app"

    def old_members():
        from google.api_core.exceptions import NotFound
        from google.cloud import bigquery
        sql = f"SELECT email, display_name, department, role, active, updated_at, updated_by FROM `{config.BQ_PROJECT}.{old}.department_member`"
        try:
            job = backend.client.query(sql, job_config=bigquery.QueryJobConfig(maximum_bytes_billed=backend.s.max_bytes), location=config.BQ_LOCATION)
            return [dict(r.items()) for r in job.result()]
        except NotFound:
            print(f"No department_member in {old}: nothing to copy.")
            return []

    return run(args.source, backend, dry_run=args.dry_run, force=args.force, old_members=old_members)


if __name__ == "__main__":
    sys.exit(main())
