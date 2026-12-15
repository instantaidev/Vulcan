"""BigQuery as the app's only store (change move-app-store-to-bigquery).

`Backend` is the small port the stores use: rows, inserts, conditional updates, deletes and atomic multi-step writes over
named tables. `BigQueryBackend` is the real one: parameterised DML only (never streaming inserts, so rows can be changed at
once), every query capped by `maximum_bytes_billed` and pinned to a location. `tests/fakes/bq_fake.py` is an in-memory
twin with the same behaviour, which is what the tests use.
"""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterable, Protocol

SCHEMA_VERSION = 1
MAX_BYTES = 100 * 1024**2  # the app's tables are KBs to a few MB; a query may never bill more than this
_NAME = re.compile(r"^[A-Za-z0-9_\-]+$")


class StoreError(RuntimeError):
    """BigQuery could not complete a read or a write. The message is safe to show; the cause is only logged."""


class Conflict(StoreError):
    """A conditional write changed no row (a stale version, a used code)."""


# ------------------------------------------------------------------------------------------------------------ schema
@dataclass(frozen=True)
class Table:
    name: str
    dataset: str  # "app" | "secure"
    columns: tuple[tuple[str, str], ...]  # (name, BigQuery type); JSON values are stored as STRING text
    key: tuple[str, ...]

    def type_of(self, column: str) -> str:
        return dict(self.columns)[column]


def _t(name, dataset, pk, **cols) -> Table:
    return Table(name, dataset, tuple(cols.items()), tuple(pk))


TABLES: dict[str, Table] = {t.name: t for t in (
    # everything about a user except the password hash
    _t("users", "app", ["id"], id="STRING", email="STRING", display_name="STRING", persona_id="STRING", scope="STRING",
       is_admin="BOOL", disabled="BOOL", created_at="TIMESTAMP", designation="STRING", prefs="STRING", source="STRING",
       directory_departments="STRING", password_issued_by="STRING"),
    _t("personas", "app", ["id"], id="STRING", audience="STRING", body="STRING", updated_at="TIMESTAMP", updated_by="STRING"),
    _t("department_member", "app", ["email", "department"], email="STRING", display_name="STRING", department="STRING",
       role="STRING", active="BOOL", updated_at="TIMESTAMP", updated_by="STRING"),
    _t("auth_events", "app", ["id"], id="STRING", at="TIMESTAMP", event="STRING", outcome="STRING", user_id="STRING",
       identifier_hash="STRING", ip="STRING", user_agent="STRING", detail="STRING"),
    _t("otp_challenges", "app", ["id"], id="STRING", user_id="STRING", code_hmac="STRING", created_at="TIMESTAMP",
       expires_at="TIMESTAMP", attempts="INT64", consumed="BOOL", cancelled="BOOL"),
    _t("reset_tokens", "app", ["id"], id="STRING", token_hash="STRING", user_id="STRING", challenge_id="STRING",
       created_at="TIMESTAMP", expires_at="TIMESTAMP", used="BOOL"),
    _t("lockout_clears", "app", ["email"], email="STRING", at="TIMESTAMP"),
    _t("plan_line_state", "app", ["source", "line_id"], source="STRING", line_id="STRING", planned_fy="INT64",
       planned_week="INT64", status="STRING", remarks="STRING", delay_reason="STRING", delay_remarks="STRING",
       communicated_fy="INT64", communicated_week="INT64", version="INT64", updated_by="STRING", updated_at="STRING"),
    _t("plan_line_audit", "app", ["id"], id="STRING", source="STRING", line_id="STRING", at="STRING", user="STRING",
       field="STRING", old="STRING", new="STRING"),
    _t("plan_freezes", "app", ["source", "month"], source="STRING", month="STRING", frozen_at="STRING", frozen_by="STRING",
       forced="BOOL"),
    _t("plan_baselines", "app", ["source", "month", "line_id"], source="STRING", month="STRING", line_id="STRING",
       division="STRING", customer_id="STRING", planned_fy="INT64", planned_week="INT64", value="FLOAT64",
       open_qty="FLOAT64", ready_qty="FLOAT64", unit_price="FLOAT64", sap_status="STRING", order_type="STRING"),
    _t("plan_line_daily", "app", ["source", "month", "snapshot_date", "line_id"], source="STRING", month="STRING",
       snapshot_date="STRING", line_id="STRING", sap_status="STRING", open_qty="FLOAT64", ready_qty="FLOAT64", present="BOOL"),
    # ready stock of open lines at the start of each month (efficiency = invoiced + ready added, client 2 Dec 2026)
    _t("plan_ready_open", "app", ["source", "month", "line_id"], source="STRING", month="STRING", line_id="STRING",
       division="STRING", customer_id="STRING", ready_qty="FLOAT64", unit_price="FLOAT64", captured_at="STRING"),
    # manual "Refresh from SAP" requests (app) and the VM runner's state (change management-sales-plan-refinements, D10)
    _t("data_refresh", "app", ["id"], id="STRING", requested_by="STRING", requested_at="STRING", status="STRING",
       started_at="STRING", finished_at="STRING", message="STRING"),
    _t("store_meta", "app", ["key"], key="STRING", value="STRING", updated_at="TIMESTAMP"),
    # password hashes live in their own dataset, readable by the app's service account only
    _t("user_secrets", "secure", ["user_id"], user_id="STRING", password_hash="STRING", session_version="INT64",
       updated_at="TIMESTAMP"),
    _t("password_history", "secure", ["id"], id="STRING", user_id="STRING", password_hash="STRING", created_at="TIMESTAMP"),
)}


# columns added after a table was first created: ensure_schema adds them with ALTER TABLE ... ADD COLUMN IF NOT EXISTS
ADDED_COLUMNS = {"plan_baselines": ("open_qty", "ready_qty", "unit_price", "sap_status", "order_type")}


def _ident(name: str) -> str:
    if not _NAME.match(name):
        raise ValueError(f"not a BigQuery name: {name!r}")
    return name


def _col(name: str) -> str:
    """A validated column name, quoted so words BigQuery reserves (for example `at`) are safe."""
    return f"`{_ident(name)}`"


def _json_row(row: dict) -> dict:
    """A row made safe for a JSON load job: timestamps and dates become ISO text."""
    return {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in row.items()}


# --------------------------------------------------------------------------------------------------------- operations
@dataclass(frozen=True)
class Inc:
    """`column = column + n` in an UPDATE."""
    n: int = 1


Where = list[tuple[str, str, Any]]  # (column, "=" | "<" | "<=" | ">" | ">=", value); all must hold
_OPS = ("=", "<", "<=", ">", ">=")


def eq(**columns: Any) -> Where:
    return [(k, "=", v) for k, v in columns.items()]


@dataclass(frozen=True)
class Op:
    """One step of an atomic write. `must_change`: a step that changes no row is a Conflict and undoes the others."""
    kind: str  # insert | insert_unique | insert_many | update | delete
    table: str
    row: dict | None = None
    rows: tuple = ()
    values: dict | None = None
    where: Where = field(default_factory=list)
    must_change: bool = False


class Backend(Protocol):
    def ensure_schema(self) -> None: ...
    def rows(self, table: str, where: Where | None = None, *, order: str | None = None, limit: int | None = None) -> list[dict]: ...
    def modified(self, table: str) -> datetime | None: ...
    def insert(self, table: str, row: dict) -> None: ...
    def insert_many(self, table: str, rows: list[dict]) -> None: ...
    def update(self, table: str, where: Where, values: dict) -> int: ...
    def upsert(self, table: str, row: dict) -> None: ...
    def delete(self, table: str, where: Where) -> int: ...
    def replace_all(self, table: str, rows: list[dict]) -> None: ...
    def transaction(self, ops: list[Op]) -> None: ...


# ------------------------------------------------------------------------------------------------------ SQL builders
class _Params:
    """Collects named query parameters as (name, type, value); the BigQuery client turns them into real parameters."""

    def __init__(self):
        self.items: list[tuple[str, str, Any]] = []

    def add(self, type_: str, value: Any) -> str:
        name = f"p{len(self.items)}"
        self.items.append((name, type_, value))
        return f"@{name}"


def _where_sql(t: Table, where: Where, p: _Params) -> str:
    parts = []
    for col, op, val in where:
        if op not in _OPS:
            raise ValueError(f"bad operator {op!r}")
        _ident(col)
        col_type = t.type_of(col)
        parts.append(f"{_col(col)} IS NULL" if val is None and op == "=" else f"{_col(col)} {op} {p.add(col_type, val)}")
    return " AND ".join(parts) or "TRUE"


def _qualified(settings, t: Table) -> str:
    dataset = settings.app_dataset if t.dataset == "app" else settings.secure_dataset
    return f"`{_ident(settings.project)}.{_ident(dataset)}.{_ident(t.name)}`"


def build_select(settings, table: str, where: Where | None, order: str | None, limit: int | None) -> tuple[str, list]:
    t, p = TABLES[table], _Params()
    sql = f"SELECT {', '.join(_col(c) for c, _ in t.columns)} FROM {_qualified(settings, t)} WHERE {_where_sql(t, where or [], p)}"
    if order:
        col, _, direction = order.partition(" ")
        sql += f" ORDER BY {_col(col)}" + (" DESC" if direction.lower() == "desc" else "")
    if limit:
        sql += f" LIMIT {int(limit)}"
    return sql, p.items


def _insert_sql(settings, t: Table, row: dict, p: _Params) -> str:
    cols = [c for c, _ in t.columns if c in row]
    vals = ", ".join(p.add(t.type_of(c), row[c]) for c in cols)
    return f"INSERT INTO {_qualified(settings, t)} ({', '.join(_col(c) for c in cols)}) VALUES ({vals})"


def _insert_unique_sql(settings, t: Table, row: dict, p: _Params) -> str:
    """Insert unless a row with the same key exists (BigQuery has no unique keys): changes 0 rows when it does."""
    cols = [c for c, _ in t.columns if c in row]
    select = ", ".join(f"{p.add(t.type_of(c), row[c])} AS {_col(c)}" for c in cols)
    clash = " AND ".join(f"{_col(k)} = {p.add(t.type_of(k), row[k])}" for k in t.key)
    return (f"INSERT INTO {_qualified(settings, t)} ({', '.join(_col(c) for c in cols)}) "
            f"SELECT * FROM (SELECT {select}) WHERE NOT EXISTS (SELECT 1 FROM {_qualified(settings, t)} WHERE {clash})")


def _insert_many_sql(settings, t: Table, rows: list[dict], p: _Params) -> str:
    cols = [c for c, _ in t.columns]
    name = f"p{len(p.items)}"
    p.items.append((name, "STRUCT_ARRAY", (t, rows)))
    return (f"INSERT INTO {_qualified(settings, t)} ({', '.join(_col(c) for c in cols)}) "
            f"SELECT {', '.join(_col(c) for c in cols)} FROM UNNEST(@{name})")


def _update_sql(settings, t: Table, values: dict, where: Where, p: _Params) -> str:
    sets = []
    for col, val in values.items():
        sets.append(f"{_col(col)} = {_col(col)} + {int(val.n)}" if isinstance(val, Inc) else f"{_col(col)} = {p.add(t.type_of(col), val)}")
    return f"UPDATE {_qualified(settings, t)} SET {', '.join(sets)} WHERE {_where_sql(t, where, p)}"


def _delete_sql(settings, t: Table, where: Where, p: _Params) -> str:
    return f"DELETE FROM {_qualified(settings, t)} WHERE {_where_sql(t, where, p)}"


def _upsert_sql(settings, t: Table, row: dict, p: _Params) -> str:
    cols = [c for c, _ in t.columns if c in row]
    src = ", ".join(f"{p.add(t.type_of(c), row[c])} AS {_col(c)}" for c in cols)
    on = " AND ".join(f"T.{_col(k)} = S.{_col(k)}" for k in t.key)
    sets = ", ".join(f"{_col(c)} = S.{_col(c)}" for c in cols if c not in t.key)
    return (f"MERGE {_qualified(settings, t)} T USING (SELECT {src}) S ON {on} "
            f"WHEN MATCHED THEN UPDATE SET {sets} "
            f"WHEN NOT MATCHED THEN INSERT ({', '.join(_col(c) for c in cols)}) VALUES ({', '.join('S.' + _col(c) for c in cols)})")


CONFLICT_MESSAGE = "app_store_conflict"


def build_transaction(settings, ops: list[Op]) -> tuple[str, list]:
    """One script: BEGIN TRANSACTION, each step, a RAISE after a `must_change` step that changed nothing, COMMIT."""
    p, steps = _Params(), []
    for op in ops:
        t = TABLES[op.table]
        if op.kind == "insert":
            steps.append(_insert_sql(settings, t, op.row, p) + ";")
        elif op.kind == "insert_unique":
            steps.append(_insert_unique_sql(settings, t, op.row, p) + ";")
        elif op.kind == "insert_many":
            if op.rows:
                steps.append(_insert_many_sql(settings, t, list(op.rows), p) + ";")
        elif op.kind == "update":
            steps.append(_update_sql(settings, t, op.values, op.where, p) + ";")
        elif op.kind == "delete":
            steps.append(_delete_sql(settings, t, op.where, p) + ";")
        else:
            raise ValueError(f"unknown step {op.kind!r}")
        if op.must_change:
            steps.append(f"IF @@row_count = 0 THEN RAISE USING MESSAGE = '{CONFLICT_MESSAGE}'; END IF;")
    body = "\n  ".join(steps)
    sql = ("BEGIN\n  BEGIN TRANSACTION;\n  " + body + "\n  COMMIT TRANSACTION;\n"
           "EXCEPTION WHEN ERROR THEN\n  ROLLBACK TRANSACTION;\n  RAISE;\nEND;")
    return sql, p.items


# -------------------------------------------------------------------------------------------------- the real backend
@dataclass(frozen=True)
class BqSettings:
    project: str
    location: str
    app_dataset: str = "vulcan_app"
    secure_dataset: str = "vulcan_app_secure"
    max_bytes: int = MAX_BYTES

    def __post_init__(self):
        for v in (self.project, self.location, self.app_dataset, self.secure_dataset):
            _ident(v)


def _to_bq(value: Any):
    return value


class BigQueryBackend:
    def __init__(self, client, settings: BqSettings):
        self.client, self.s = client, settings
        self._lock = threading.Lock()

    # -- plumbing
    def _config(self, params: list):
        from google.cloud import bigquery
        built = []
        for name, type_, value in params:
            if type_ == "STRUCT_ARRAY":
                table, rows = value
                structs = [bigquery.StructQueryParameter(None, *[bigquery.ScalarQueryParameter(c, ty, r.get(c)) for c, ty in table.columns])
                           for r in rows]
                built.append(bigquery.ArrayQueryParameter(name, "STRUCT", structs))
            else:
                built.append(bigquery.ScalarQueryParameter(name, type_, value))
        return bigquery.QueryJobConfig(maximum_bytes_billed=self.s.max_bytes, query_parameters=built)

    def _run(self, sql: str, params: list | None = None):
        try:
            job = self.client.query(sql, job_config=self._config(params or []), location=self.s.location)
            return job, job.result()
        except Exception as exc:  # noqa: BLE001
            if CONFLICT_MESSAGE in str(exc):
                raise Conflict("The record changed. Reload and try again.") from None
            raise StoreError("Could not reach the data store. Please try again.") from exc

    # -- schema
    def ensure_schema(self) -> None:
        from google.cloud import bigquery
        for ds in (self.s.app_dataset, self.s.secure_dataset):
            d = bigquery.Dataset(f"{self.s.project}.{ds}")
            d.location = self.s.location
            self.client.create_dataset(d, exists_ok=True)
        for t in TABLES.values():
            cols = ", ".join(f"{_col(c)} {ty}" for c, ty in t.columns)
            self._run(f"CREATE TABLE IF NOT EXISTS {_qualified(self.s, t)} ({cols})")
        self.ensure_added_columns()
        self.upsert("store_meta", {"key": "schema_version", "value": str(SCHEMA_VERSION), "updated_at": datetime.now(timezone.utc)})

    def ensure_added_columns(self) -> None:
        """Columns added to tables that already exist (CREATE TABLE IF NOT EXISTS leaves those alone)."""
        for table, cols in ADDED_COLUMNS.items():
            t = TABLES[table]
            adds = ", ".join(f"ADD COLUMN IF NOT EXISTS {_col(c)} {t.type_of(c)}" for c in cols)
            self._run(f"ALTER TABLE {_qualified(self.s, t)} {adds}")

    # -- reads
    def rows(self, table, where=None, *, order=None, limit=None):
        sql, params = build_select(self.s, table, where, order, limit)
        _, result = self._run(sql, params)
        return [dict(r.items()) for r in result]

    def modified(self, table):
        from google.api_core.exceptions import NotFound
        t = TABLES[table]
        try:
            return self.client.get_table(f"{self.s.project}.{self.s.app_dataset if t.dataset == 'app' else self.s.secure_dataset}.{t.name}").modified
        except NotFound:
            return None

    # -- writes (DML only)
    def insert(self, table, row):
        p = _Params()
        self._run(_insert_sql(self.s, TABLES[table], row, p), p.items)

    def insert_many(self, table, rows):
        if not rows:
            return
        p = _Params()
        self._run(_insert_many_sql(self.s, TABLES[table], rows, p), p.items)

    def update(self, table, where, values) -> int:
        p = _Params()
        job, _ = self._run(_update_sql(self.s, TABLES[table], values, where, p), p.items)
        return int(job.num_dml_affected_rows or 0)

    def upsert(self, table, row):
        p = _Params()
        self._run(_upsert_sql(self.s, TABLES[table], row, p), p.items)

    def delete(self, table, where) -> int:
        p = _Params()
        job, _ = self._run(_delete_sql(self.s, TABLES[table], where, p), p.items)
        return int(job.num_dml_affected_rows or 0)

    def replace_all(self, table, rows):
        """A batch load with WRITE_TRUNCATE (not streaming), used by the migration."""
        from google.cloud import bigquery
        t = TABLES[table]
        target = f"{self.s.project}.{self.s.app_dataset if t.dataset == 'app' else self.s.secure_dataset}.{t.name}"
        cfg = bigquery.LoadJobConfig(write_disposition="WRITE_TRUNCATE", schema=[bigquery.SchemaField(c, ty) for c, ty in t.columns])
        try:
            self.client.load_table_from_json([_json_row(r) for r in rows], target, job_config=cfg, location=self.s.location).result()
        except Exception as exc:  # noqa: BLE001
            raise StoreError("Could not load the table. Please try again.") from exc

    def transaction(self, ops):
        sql, params = build_transaction(self.s, ops)
        self._run(sql, params)


def make_backend(settings: BqSettings, client=None) -> BigQueryBackend:
    if client is None:
        from google.cloud import bigquery
        client = bigquery.Client(project=settings.project, location=settings.location)
    return BigQueryBackend(client, settings)
