#!/usr/bin/env python3
"""Sync the dashboard's app data from the old project to the client project (9 Dec 2026; repeatable since 10 Dec).

While the old app stays in use, the OLD project is the master: planners and management work there. Run this to bring
the client project up to date. Easiest: `deploy/migrate/sync_from_old.sh` (it handles the two logins).

Copied (cannot be rebuilt from SAP): freezes and frozen targets, efficiency snapshots, month-opening ready stock,
planners' work and its audit, users, department members, sign-in history, password hashes.
Not copied by default:
  personas      the roles: the client project's are newer (10 Dec: old management Sales Summary removed)
  data_refresh  each project's own SAP pull log (the Refresh button status)
  store_meta    schema version only
  SAP tables    raw/core/mart are rebuilt in each project by its own VM and view build

Each copied table in the client project is REPLACED (WRITE_TRUNCATE): anything entered only in the client app is lost.
Before replacing, the table is copied to `<name>__before_sync` in the same dataset (kept 7 days, replaced by the next
sync). After loading, both sides are checked by row count and a fingerprint of every row.

Reads with your Application Default Credentials (the old project's account); writes with TARGET_TOKEN (an access token of
the client account). Rows travel in memory only: no file ever holds password hashes.

    TARGET_TOKEN=$(gcloud auth print-access-token) python deploy/migrate/copy_app_data.py [--dry-run] [--tables a,b]
"""

import argparse
import base64
import datetime as dt
import decimal
import io
import json
import os
import sys

from google.cloud import bigquery
from google.oauth2.credentials import Credentials

SOURCE, TARGET, LOCATION = "glossy-grin-512906-a8", "viecl-sap-dashboard", "asia-south1"
TABLES = {
    "vulcan_app": ["plan_freezes", "plan_baselines", "plan_line_daily", "plan_ready_open", "plan_line_state",
                   "plan_line_audit", "users", "department_member", "auth_events"],
    "vulcan_app_secure": ["user_secrets", "password_history"],
}
# copied only when named with --tables (see the module notes)
OPTIONAL = {"vulcan_app": ["personas", "data_refresh", "store_meta"]}
# short-lived login state: the table must exist (same schema), its rows are not copied
SCHEMA_ONLY = {"vulcan_app": ["otp_challenges", "reset_tokens", "lockout_clears"]}
# rows left behind on purpose: the SAP-sandbox roles are not part of the delivered product (FUN-002)
WHERE = {"personas": "id NOT IN ('sales-manager', 'finance-controller', 'production-manager')"}
BACKUP_SUFFIX, BACKUP_DAYS = "__before_sync", 7
MAX_BYTES = bigquery.QueryJobConfig(maximum_bytes_billed=200 * 1024**2)


def plain(v):
    if isinstance(v, (dt.datetime, dt.date, dt.time)):
        return v.isoformat()
    if isinstance(v, decimal.Decimal):
        return str(v)
    if isinstance(v, bytes):
        return base64.b64encode(v).decode()
    if isinstance(v, dict):
        return {k: plain(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [plain(x) for x in v]
    return v


def fingerprint(client, table: str, where: str = "") -> tuple[int, int]:
    q = f"SELECT COUNT(*) n, IFNULL(BIT_XOR(FARM_FINGERPRINT(TO_JSON_STRING(t))), 0) fp FROM `{table}` t" + (f" WHERE {where}" if where else "")
    row = list(client.query(q, job_config=MAX_BYTES).result())[0]
    return row["n"], row["fp"]


def exists(client, table: str) -> bool:
    try:
        client.get_table(table)
        return True
    except Exception:  # noqa: BLE001  (NotFound)
        return False


def backup(dst, dataset: str, name: str) -> None:
    """Copy the client table to <name>__before_sync (same dataset, so the secure tables stay in the secure dataset)."""
    table, copy = f"{TARGET}.{dataset}.{name}", f"{TARGET}.{dataset}.{name}{BACKUP_SUFFIX}"
    cfg = bigquery.CopyJobConfig(write_disposition=bigquery.WriteDisposition.WRITE_TRUNCATE)
    dst.copy_table(table, copy, job_config=cfg).result()
    t = dst.get_table(copy)
    t.expires = dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=BACKUP_DAYS)
    t.description = f"Copy of {name} taken by copy_app_data.py before a sync; deleted automatically after {BACKUP_DAYS} days."
    dst.update_table(t, ["expires", "description"])


def main() -> int:
    ap = argparse.ArgumentParser(description="Sync app data from the old project to the client project.")
    ap.add_argument("--dry-run", action="store_true", help="compare both sides only; write nothing")
    ap.add_argument("--tables", help="comma-separated table names (default: every table in TABLES)")
    args = ap.parse_args()

    plan = {ds: list(names) for ds, names in TABLES.items()}
    if args.tables:
        wanted = {t.strip() for t in args.tables.split(",") if t.strip()}
        known = {n: ds for d in (TABLES, OPTIONAL) for ds, names in d.items() for n in names}
        unknown = wanted - known.keys()
        if unknown:
            print(f"Unknown table(s): {', '.join(sorted(unknown))}. Known: {', '.join(sorted(known))}", file=sys.stderr)
            return 2
        plan = {}
        for n in sorted(wanted):
            plan.setdefault(known[n], []).append(n)

    src = bigquery.Client(project=SOURCE, location=LOCATION)
    dst = bigquery.Client(project=TARGET, location=LOCATION, credentials=Credentials(os.environ["TARGET_TOKEN"]))
    started = dt.datetime.now(dt.timezone.utc)
    print(f"{'DRY RUN: nothing is written. ' if args.dry_run else ''}{SOURCE} -> {TARGET}")
    ok, changed = True, 0
    for dataset, tables in plan.items():
        for name in tables:
            where = WHERE.get(name, "")
            src_table, dst_table = f"{SOURCE}.{dataset}.{name}", f"{TARGET}.{dataset}.{name}"
            a = fingerprint(src, src_table, where)
            before = fingerprint(dst, dst_table) if exists(dst, dst_table) else (0, None)
            if a == before:
                print(f"  {dataset}.{name:20} rows {a[0]:>6}  already the same")
                continue
            changed += 1
            if args.dry_run:
                print(f"  {dataset}.{name:20} old {a[0]:>6} rows | client {before[0]:>6} rows  WOULD BE REPLACED")
                continue
            s = src.get_table(src_table)
            if where:
                rows = [plain(dict(r.items())) for r in src.query(f"SELECT * FROM `{src_table}` WHERE {where}", job_config=MAX_BYTES).result()]
            else:
                rows = [plain(dict(r.items())) for r in src.list_rows(s)]
            dest = bigquery.Table(dst_table, schema=s.schema)
            dest.time_partitioning, dest.clustering_fields, dest.description = s.time_partitioning, s.clustering_fields, s.description
            if before[1] is not None:
                backup(dst, dataset, name)
            dst.create_table(dest, exists_ok=True)
            data = "\n".join(json.dumps(r, ensure_ascii=False) for r in rows).encode()
            cfg = bigquery.LoadJobConfig(schema=s.schema, source_format=bigquery.SourceFormat.NEWLINE_DELIMITED_JSON,
                                         write_disposition=bigquery.WriteDisposition.WRITE_TRUNCATE)
            dst.load_table_from_file(io.BytesIO(data), dest, job_config=cfg).result()
            b = fingerprint(dst, dst_table)
            same = a == b
            ok &= same
            print(f"  {dataset}.{name:20} rows {before[0]:>6} -> {b[0]:>6}  {'SYNCED' if same else 'DIFFERENT AFTER COPY'}")
            del rows, data
    if not args.dry_run and not args.tables:
        for dataset, tables in SCHEMA_ONLY.items():
            for name in tables:
                s = src.get_table(f"{SOURCE}.{dataset}.{name}")
                dest = bigquery.Table(f"{TARGET}.{dataset}.{name}", schema=s.schema)
                dest.time_partitioning, dest.clustering_fields = s.time_partitioning, s.clustering_fields
                dst.create_table(dest, exists_ok=True)
    verdict = ("would change" if args.dry_run else "changed") + f" {changed} table(s)"
    print(f"{started:%Y-%m-%d %H:%M} UTC: {verdict}; {'all synced tables match' if ok else 'SOME TABLES DIFFER'}")
    if not args.dry_run and changed:
        print(f"Backups of the replaced client tables: <table>{BACKUP_SUFFIX} (kept {BACKUP_DAYS} days)")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
