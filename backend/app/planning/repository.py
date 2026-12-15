"""Storage for what the app owns about plan lines: edits, the audit trail and the monthly freeze baselines.

`PlanningRepository` is the port; `SqlitePlanningRepository` keeps the tables in the same database file as the auth
store (WAL). Everything is keyed by data source, so a simulated edit never touches an SAP line with the same id.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

from .models import LineState

STATE_FIELDS = ("planned_fy", "planned_week", "status", "remarks", "delay_reason", "delay_remarks",
                "communicated_fy", "communicated_week")


class VersionConflict(Exception):
    """The line changed since the caller loaded it. `current` is the stored state."""

    def __init__(self, current: LineState):
        super().__init__("version conflict")
        self.current = current


@dataclass(frozen=True)
class AuditEntry:
    at: str
    user: str
    line_id: str
    field: str
    old: Any
    new: Any


@dataclass(frozen=True)
class BaselineLine:
    line_id: str
    division: str
    customer_id: str
    planned_fy: int
    planned_week: int
    value: float  # frozen value = open qty at freeze x unit price (older months: the pending value of the day)
    # Quantities at the freeze (efficiency by value and quantity, 30 Nov 2026). None on months frozen before they were kept.
    open_qty: float | None = None
    ready_qty: float | None = None
    unit_price: float | None = None
    sap_status: str | None = None
    order_type: str | None = None


QTY_FIELDS = ("open_qty", "ready_qty", "unit_price", "sap_status", "order_type")


@dataclass(frozen=True)
class DailyLine:
    """One frozen line on one day after the SAP load: what efficiency compares with the freeze."""
    month: str
    snapshot_date: str  # YYYY-MM-DD
    line_id: str
    sap_status: str | None
    open_qty: float | None
    ready_qty: float | None
    present: bool  # False: the line is no longer in the SAP data


@dataclass(frozen=True)
class ReadyOpenLine:
    """Ready stock of one open line at the start of a month (efficiency = invoiced + ready added, client 2 Dec 2026)."""
    line_id: str
    division: str
    customer_id: str
    ready_qty: float  # already capped at the open quantity
    unit_price: float

    @property
    def value(self) -> float:
        return self.ready_qty * self.unit_price


READY_OPEN_MARK = "*"  # a row with this line id records that the month's opening was taken (even with no ready stock)


@dataclass(frozen=True)
class FreezeInfo:
    month: str
    frozen_at: str
    frozen_by: str
    forced: bool = False


class PlanningRepository(Protocol):
    def get_state(self, source: str, line_id: str) -> LineState | None: ...
    def get_states(self, source: str) -> dict[str, LineState]: ...
    def apply_edit(self, source: str, line_id: str, base: LineState, expected_version: int, changes: dict[str, Any],
                   audit: list[tuple[str, Any, Any]], user: str, at: str) -> LineState:
        """Store `base` + `changes` as the new state if the stored version equals `expected_version`, bump the version,
        append one audit entry per item of `audit`. Raises VersionConflict otherwise. Atomic."""
    def audit_entries(self, source: str, line_id: str | None = None, limit: int = 100) -> list[AuditEntry]: ...
    def planning_edits_since(self, source: str, since: str) -> list[AuditEntry]:
        """Planned-week edits (fields planned_week, planned_fy) made at or after `since` (ISO UTC), oldest first."""
    def freeze(self, source: str, month: str, lines: list[BaselineLine], at: str, by: str, force: bool = False) -> bool:
        """Store the baseline of a month. Returns False (and changes nothing) if it is already frozen and not forced."""
    def baseline(self, source: str, month: str) -> list[BaselineLine]: ...
    def freezes(self, source: str) -> dict[str, FreezeInfo]: ...
    def fill_baseline_quantities(self, source: str, month: str, values: dict[str, dict]) -> int:
        """Set the quantity fields (QTY_FIELDS) of existing baseline lines where they are empty. Returns lines changed."""
    def save_daily(self, source: str, month: str, day: str, lines: list[DailyLine]) -> None:
        """Replace the snapshot of one month and day."""
    def daily(self, source: str, month: str) -> list[DailyLine]: ...
    def ready_open(self, source: str, month: str) -> list[ReadyOpenLine] | None:
        """Ready stock at the start of `month`, or None when it was never taken."""
    def save_ready_open(self, source: str, month: str, lines: list[ReadyOpenLine], at: str) -> bool:
        """Store the opening of a month once. Returns False (and changes nothing) if it is already stored."""
    def refresh_requests(self, limit: int = 20) -> list[dict]:
        """Manual SAP refresh requests and the VM runner's heartbeat (id 'runner-heartbeat'), newest first."""
    def add_refresh_request(self, row: dict) -> None: ...
    def reset(self, source: str) -> None:
        """Delete every edit, audit entry and baseline of one source."""


_SCHEMA = """
CREATE TABLE IF NOT EXISTS plan_line_state (
    source TEXT NOT NULL, line_id TEXT NOT NULL, planned_fy INTEGER, planned_week INTEGER, status TEXT,
    remarks TEXT NOT NULL DEFAULT '', delay_reason TEXT, delay_remarks TEXT NOT NULL DEFAULT '',
    communicated_fy INTEGER, communicated_week INTEGER, version INTEGER NOT NULL DEFAULT 0,
    updated_by TEXT, updated_at TEXT, PRIMARY KEY (source, line_id)
);
CREATE TABLE IF NOT EXISTS plan_line_audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT NOT NULL, line_id TEXT NOT NULL, at TEXT NOT NULL,
    user TEXT NOT NULL, field TEXT NOT NULL, old TEXT, new TEXT
);
CREATE INDEX IF NOT EXISTS idx_plan_audit_line ON plan_line_audit(source, line_id);
CREATE TABLE IF NOT EXISTS plan_freezes (
    source TEXT NOT NULL, month TEXT NOT NULL, frozen_at TEXT NOT NULL, frozen_by TEXT NOT NULL,
    forced INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (source, month)
);
CREATE TABLE IF NOT EXISTS plan_baselines (
    source TEXT NOT NULL, month TEXT NOT NULL, line_id TEXT NOT NULL, division TEXT NOT NULL, customer_id TEXT NOT NULL,
    planned_fy INTEGER NOT NULL, planned_week INTEGER NOT NULL, value REAL NOT NULL,
    PRIMARY KEY (source, month, line_id)
);
CREATE TABLE IF NOT EXISTS plan_line_daily (
    source TEXT NOT NULL, month TEXT NOT NULL, snapshot_date TEXT NOT NULL, line_id TEXT NOT NULL, sap_status TEXT,
    open_qty REAL, ready_qty REAL, present INTEGER NOT NULL DEFAULT 1, PRIMARY KEY (source, month, snapshot_date, line_id)
);
CREATE TABLE IF NOT EXISTS plan_ready_open (
    source TEXT NOT NULL, month TEXT NOT NULL, line_id TEXT NOT NULL, division TEXT, customer_id TEXT,
    ready_qty REAL, unit_price REAL, captured_at TEXT, PRIMARY KEY (source, month, line_id)
);
CREATE TABLE IF NOT EXISTS data_refresh (
    id TEXT PRIMARY KEY, requested_by TEXT, requested_at TEXT, status TEXT, started_at TEXT, finished_at TEXT, message TEXT
);
"""
REFRESH_COLUMNS = ("id", "requested_by", "requested_at", "status", "started_at", "finished_at", "message")
_ADDED_BASELINE_COLUMNS = (("open_qty", "REAL"), ("ready_qty", "REAL"), ("unit_price", "REAL"), ("sap_status", "TEXT"),
                           ("order_type", "TEXT"))


def _baseline(r) -> BaselineLine:
    keys = r.keys() if hasattr(r, "keys") else r
    get = (lambda k: r[k] if k in keys else None)
    num = (lambda v: None if v is None else float(v))
    return BaselineLine(r["line_id"], r["division"], r["customer_id"], int(r["planned_fy"]), int(r["planned_week"]), float(r["value"]),
                        num(get("open_qty")), num(get("ready_qty")), num(get("unit_price")), get("sap_status"), get("order_type"))


def _baseline_row(source: str, month: str, l: BaselineLine) -> dict:
    return {"source": source, "month": month, "line_id": l.line_id, "division": l.division, "customer_id": l.customer_id,
            "planned_fy": l.planned_fy, "planned_week": l.planned_week, "value": l.value,
            **{k: getattr(l, k) for k in QTY_FIELDS}}


def _state(r) -> LineState:
    return LineState(planned_fy=r["planned_fy"], planned_week=r["planned_week"], status=r["status"],
                     remarks=r["remarks"] or "", delay_reason=r["delay_reason"], delay_remarks=r["delay_remarks"] or "",
                     communicated_fy=r["communicated_fy"], communicated_week=r["communicated_week"],
                     version=r["version"], updated_by=r["updated_by"], updated_at=r["updated_at"])


class SqlitePlanningRepository:
    def __init__(self, store):
        """`store` is the auth SqliteStore (it owns the connection and its lock)."""
        self._s = store
        with store._lock:
            store._db.executescript(_SCHEMA)
            have = {r[1] for r in store._db.execute("PRAGMA table_info(plan_baselines)").fetchall()}
            for col, ty in _ADDED_BASELINE_COLUMNS:
                if col not in have:
                    store._db.execute(f"ALTER TABLE plan_baselines ADD COLUMN {col} {ty}")  # noqa: S608 (fixed names)

    def get_state(self, source: str, line_id: str) -> LineState | None:
        r = self._s._one("SELECT * FROM plan_line_state WHERE source=? AND line_id=?", (source, line_id))
        return _state(r) if r else None

    def get_states(self, source: str) -> dict[str, LineState]:
        return {r["line_id"]: _state(r) for r in self._s._all("SELECT * FROM plan_line_state WHERE source=?", (source,))}

    def apply_edit(self, source, line_id, base, expected_version, changes, audit, user, at):
        db = self._s._db
        with self._s._lock:
            db.execute("BEGIN IMMEDIATE")
            try:
                row = db.execute("SELECT version FROM plan_line_state WHERE source=? AND line_id=?",
                                 (source, line_id)).fetchone()
                stored_version = row["version"] if row else 0
                if stored_version != expected_version:
                    db.execute("ROLLBACK")
                    current = self.get_state(source, line_id) or base
                    raise VersionConflict(current)
                new = LineState(**{**base.__dict__, **changes})
                new.version, new.updated_by, new.updated_at = stored_version + 1, user, at
                db.execute(
                    "INSERT INTO plan_line_state (source,line_id,planned_fy,planned_week,status,remarks,delay_reason,"
                    "delay_remarks,communicated_fy,communicated_week,version,updated_by,updated_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(source,line_id) DO UPDATE SET "
                    "planned_fy=excluded.planned_fy, planned_week=excluded.planned_week, status=excluded.status, "
                    "remarks=excluded.remarks, delay_reason=excluded.delay_reason, delay_remarks=excluded.delay_remarks, "
                    "communicated_fy=excluded.communicated_fy, communicated_week=excluded.communicated_week, "
                    "version=excluded.version, updated_by=excluded.updated_by, updated_at=excluded.updated_at",
                    (source, line_id, new.planned_fy, new.planned_week, new.status, new.remarks, new.delay_reason,
                     new.delay_remarks, new.communicated_fy, new.communicated_week, new.version, user, at))
                for field, old, newv in audit:
                    db.execute("INSERT INTO plan_line_audit (source,line_id,at,user,field,old,new) VALUES (?,?,?,?,?,?,?)",
                               (source, line_id, at, user, field, None if old is None else str(old),
                                None if newv is None else str(newv)))
                db.execute("COMMIT")
                return new
            except VersionConflict:
                raise
            except Exception:
                db.execute("ROLLBACK")
                raise

    def audit_entries(self, source, line_id=None, limit=100):
        if line_id:
            rows = self._s._all("SELECT * FROM plan_line_audit WHERE source=? AND line_id=? ORDER BY id DESC LIMIT ?",
                                (source, line_id, limit))
        else:
            rows = self._s._all("SELECT * FROM plan_line_audit WHERE source=? ORDER BY id DESC LIMIT ?", (source, limit))
        return [AuditEntry(r["at"], r["user"], r["line_id"], r["field"], r["old"], r["new"]) for r in rows]

    def planning_edits_since(self, source, since):
        rows = self._s._all("SELECT * FROM plan_line_audit WHERE source=? AND field IN ('planned_week','planned_fy') "
                            "AND at >= ? ORDER BY id", (source, since))
        return [AuditEntry(r["at"], r["user"], r["line_id"], r["field"], r["old"], r["new"]) for r in rows]

    def freeze(self, source, month, lines, at, by, force=False):
        db = self._s._db
        with self._s._lock:
            exists = db.execute("SELECT 1 FROM plan_freezes WHERE source=? AND month=?", (source, month)).fetchone()
            if exists and not force:
                return False
            db.execute("BEGIN IMMEDIATE")
            try:
                db.execute("DELETE FROM plan_baselines WHERE source=? AND month=?", (source, month))
                db.executemany(
                    "INSERT INTO plan_baselines (source,month,line_id,division,customer_id,planned_fy,planned_week,value,"
                    "open_qty,ready_qty,unit_price,sap_status,order_type) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    [tuple(_baseline_row(source, month, l).values()) for l in lines])
                db.execute("INSERT INTO plan_freezes (source,month,frozen_at,frozen_by,forced) VALUES (?,?,?,?,?) "
                           "ON CONFLICT(source,month) DO UPDATE SET frozen_at=excluded.frozen_at, "
                           "frozen_by=excluded.frozen_by, forced=excluded.forced",
                           (source, month, at, by, int(bool(exists))))
                db.execute("COMMIT")
            except Exception:
                db.execute("ROLLBACK")
                raise
            return True

    def baseline(self, source, month):
        return [_baseline(r) for r in self._s._all("SELECT * FROM plan_baselines WHERE source=? AND month=? ORDER BY line_id",
                                                     (source, month))]

    def freezes(self, source):
        return {r["month"]: FreezeInfo(r["month"], r["frozen_at"], r["frozen_by"], bool(r["forced"]))
                for r in self._s._all("SELECT * FROM plan_freezes WHERE source=?", (source,))}

    def fill_baseline_quantities(self, source, month, values):
        n = 0
        with self._s._lock:
            for b in self.baseline(source, month):
                new = {k: v for k, v in values.get(b.line_id, {}).items() if k in QTY_FIELDS and getattr(b, k) is None and v is not None}
                if new:
                    sets = ", ".join(f"{k}=?" for k in new)
                    self._s._db.execute(f"UPDATE plan_baselines SET {sets} WHERE source=? AND month=? AND line_id=?",  # noqa: S608
                                        (*new.values(), source, month, b.line_id))
                    n += 1
        return n

    def save_daily(self, source, month, day, lines):
        db = self._s._db
        with self._s._lock:
            db.execute("BEGIN IMMEDIATE")
            try:
                db.execute("DELETE FROM plan_line_daily WHERE source=? AND month=? AND snapshot_date=?", (source, month, day))
                db.executemany("INSERT INTO plan_line_daily (source,month,snapshot_date,line_id,sap_status,open_qty,ready_qty,present)"
                               " VALUES (?,?,?,?,?,?,?,?)",
                               [(source, month, day, l.line_id, l.sap_status, l.open_qty, l.ready_qty, int(l.present)) for l in lines])
                db.execute("COMMIT")
            except Exception:
                db.execute("ROLLBACK")
                raise

    def daily(self, source, month):
        return [DailyLine(r["month"], r["snapshot_date"], r["line_id"], r["sap_status"], r["open_qty"], r["ready_qty"], bool(r["present"]))
                for r in self._s._all("SELECT * FROM plan_line_daily WHERE source=? AND month=? ORDER BY snapshot_date, line_id",
                                      (source, month))]

    def ready_open(self, source, month):
        rows = self._s._all("SELECT * FROM plan_ready_open WHERE source=? AND month=?", (source, month))
        return _ready_open(rows)

    def save_ready_open(self, source, month, lines, at):
        db = self._s._db
        with self._s._lock:
            if db.execute("SELECT 1 FROM plan_ready_open WHERE source=? AND month=? LIMIT 1", (source, month)).fetchone():
                return False
            db.executemany("INSERT INTO plan_ready_open (source,month,line_id,division,customer_id,ready_qty,unit_price,captured_at)"
                           " VALUES (?,?,?,?,?,?,?,?)", [(source, month, *_ready_open_row(l), at) for l in _with_mark(lines)])
        return True

    def refresh_requests(self, limit=20):
        rows = self._s._all("SELECT * FROM data_refresh ORDER BY requested_at DESC LIMIT ?", (int(limit),))
        return [{k: r[k] for k in REFRESH_COLUMNS} for r in rows]

    def add_refresh_request(self, row):
        with self._s._lock:
            self._s._db.execute(f"INSERT INTO data_refresh ({','.join(REFRESH_COLUMNS)}) VALUES ({','.join('?' * len(REFRESH_COLUMNS))})",
                                tuple(row.get(k) for k in REFRESH_COLUMNS))

    def reset(self, source):
        with self._s._lock:
            for table in ("plan_line_state", "plan_line_audit", "plan_baselines", "plan_freezes", "plan_line_daily", "plan_ready_open"):
                self._s._db.execute(f"DELETE FROM {table} WHERE source=?", (source,))  # noqa: S608 (fixed names)


# ------------------------------------------------------------------------------------------------------------ BigQuery
class BigQueryPlanningRepository:
    """The same repository on BigQuery (change move-app-store-to-bigquery, D2 and D3).

    State, freezes and baselines are held in memory (loaded at start, reloaded when a table changes) so pages stay fast. A write
    is one transaction in BigQuery first; memory follows only when it succeeds. A save carries the version it was read at in
    its own UPDATE's WHERE, so two saves of the same line can never both win, even from two instances."""

    def __init__(self, backend):
        import threading
        from collections import defaultdict
        self.b = backend
        self._lock = threading.RLock()
        self._write_locks = defaultdict(threading.RLock)
        self._seen: dict[str, object] = {}
        self._states: dict[str, dict[str, LineState]] = {}
        self._freezes: dict[str, dict[str, FreezeInfo]] = {}
        self._baselines: dict[tuple[str, str], list[BaselineLine]] = {}
        self._ready_open: dict[tuple[str, str], tuple[float, list[ReadyOpenLine] | None]] = {}  # (source, month) -> (read at, rows)
        self.refresh(force=True)

    # ---- loading
    WATCHED = ("plan_line_state", "plan_freezes", "plan_baselines")

    def refresh(self, force: bool = False) -> list[str]:
        changed = []
        for table in self.WATCHED:
            stamp = self.b.modified(table)
            if force or stamp != self._seen.get(table):
                changed.append(table)
                self._seen[table] = stamp
        if "plan_line_state" in changed:
            states: dict[str, dict[str, LineState]] = {}
            for r in self.b.rows("plan_line_state"):
                states.setdefault(r["source"], {})[r["line_id"]] = _bq_state(r)
            with self._lock:
                self._states = states
        if "plan_freezes" in changed:
            freezes: dict[str, dict[str, FreezeInfo]] = {}
            for r in self.b.rows("plan_freezes"):
                freezes.setdefault(r["source"], {})[r["month"]] = FreezeInfo(r["month"], r["frozen_at"], r["frozen_by"], bool(r["forced"]))
            with self._lock:
                self._freezes = freezes
        if "plan_baselines" in changed:
            baselines: dict[tuple[str, str], list[BaselineLine]] = {}
            for r in self.b.rows("plan_baselines"):
                baselines.setdefault((r["source"], r["month"]), []).append(_baseline(r))
            for rows in baselines.values():
                rows.sort(key=lambda x: x.line_id)
            with self._lock:
                self._baselines = baselines
        return changed

    # ---- state
    def get_state(self, source, line_id):
        with self._lock:
            s = self._states.get(source, {}).get(line_id)
            return LineState(**s.__dict__) if s else None

    def get_states(self, source):
        with self._lock:
            return {k: LineState(**v.__dict__) for k, v in self._states.get(source, {}).items()}

    def apply_edit(self, source, line_id, base, expected_version, changes, audit, user, at):
        import uuid
        from ..store.bq import Conflict, Inc, Op, eq
        with self._write_locks["plan_line_state"]:
            stored = self.get_state(source, line_id)
            stored_version = stored.version if stored else 0
            if stored_version != expected_version:
                raise VersionConflict(stored or base)
            new = LineState(**{**base.__dict__, **changes})
            new.version, new.updated_by, new.updated_at = stored_version + 1, user, at
            values = {"planned_fy": new.planned_fy, "planned_week": new.planned_week, "status": new.status, "remarks": new.remarks,
                      "delay_reason": new.delay_reason, "delay_remarks": new.delay_remarks, "communicated_fy": new.communicated_fy,
                      "communicated_week": new.communicated_week, "updated_by": user, "updated_at": at}
            if stored is None:  # first edit of this line: insert unless someone else just did
                first = Op("insert_unique", "plan_line_state", row={"source": source, "line_id": line_id, **values, "version": 1}, must_change=True)
            else:  # the version check is part of the UPDATE itself
                first = Op("update", "plan_line_state", values={**values, "version": Inc(1)},
                           where=eq(source=source, line_id=line_id) + [("version", "=", expected_version)], must_change=True)
            ops = [first] + [Op("insert", "plan_line_audit", row={
                "id": uuid.uuid4().hex, "source": source, "line_id": line_id, "at": at, "user": user, "field": f,
                "old": None if o is None else str(o), "new": None if n is None else str(n)}) for f, o, n in audit]
            try:
                self.b.transaction(ops)
            except Conflict:  # another instance saved first: report what is stored now
                rows = self.b.rows("plan_line_state", eq(source=source, line_id=line_id))
                current = _bq_state(rows[0]) if rows else (stored or base)
                with self._lock:
                    if rows:
                        self._states.setdefault(source, {})[line_id] = current
                raise VersionConflict(current) from None
            with self._lock:
                self._states.setdefault(source, {})[line_id] = new
            return LineState(**new.__dict__)

    # ---- audit (queried on demand)
    def _audit(self, rows):
        return [AuditEntry(r["at"], r["user"], r["line_id"], r["field"], r["old"], r["new"]) for r in rows]

    def audit_entries(self, source, line_id=None, limit=100):
        from ..store.bq import eq
        where = eq(source=source) + (eq(line_id=line_id) if line_id else [])
        return self._audit(self.b.rows("plan_line_audit", where, order="at desc", limit=limit))

    def planning_edits_since(self, source, since):
        from ..store.bq import eq
        rows = self.b.rows("plan_line_audit", eq(source=source) + [("at", ">=", since)], order="at")
        return self._audit([r for r in rows if r["field"] in ("planned_week", "planned_fy")])

    # ---- freezes
    def freeze(self, source, month, lines, at, by, force=False):
        from ..store.bq import Conflict, Op, eq
        with self._write_locks["plan_freezes"]:
            exists = month in self._freezes.get(source, {})
            if exists and not force:
                return False
            rows = tuple(_baseline_row(source, month, l) for l in lines)
            record = {"source": source, "month": month, "frozen_at": at, "frozen_by": by, "forced": bool(exists)}
            clear = [Op("delete", "plan_freezes", where=eq(source=source, month=month))] if exists else []  # a forced re-freeze
            # the freeze record goes in first: if another instance froze this month meanwhile, that insert changes nothing and
            # the whole transaction (including the baseline delete below) is undone
            ops = clear + [Op("insert_unique", "plan_freezes", row=record, must_change=True),
                           Op("delete", "plan_baselines", where=eq(source=source, month=month)),
                           Op("insert_many", "plan_baselines", rows=rows)]
            try:
                self.b.transaction(ops)
            except Conflict:  # frozen by another instance meanwhile
                self.refresh()
                return False
            with self._lock:
                self._baselines[(source, month)] = sorted((_baseline(r) for r in rows), key=lambda x: x.line_id)
                self._freezes.setdefault(source, {})[month] = FreezeInfo(month, at, by, bool(exists))
            return True

    def baseline(self, source, month):
        with self._lock:
            return list(self._baselines.get((source, month), []))

    def freezes(self, source):
        with self._lock:
            return dict(self._freezes.get(source, {}))

    def fill_baseline_quantities(self, source, month, values):
        from ..store.bq import Op, eq
        ops, changed = [], {}
        with self._write_locks["plan_freezes"]:
            for b in self.baseline(source, month):
                new = {k: v for k, v in values.get(b.line_id, {}).items() if k in QTY_FIELDS and getattr(b, k) is None and v is not None}
                if new:
                    ops.append(Op("update", "plan_baselines", values=new, where=eq(source=source, month=month, line_id=b.line_id)))
                    changed[b.line_id] = new
            if ops:
                self.b.transaction(ops)
                with self._lock:
                    from dataclasses import replace
                    self._baselines[(source, month)] = [replace(b, **changed[b.line_id]) if b.line_id in changed else b
                                                        for b in self._baselines.get((source, month), [])]
        return len(ops)

    def save_daily(self, source, month, day, lines):
        from ..store.bq import Op, eq
        rows = tuple({"source": source, "month": month, "snapshot_date": day, "line_id": l.line_id, "sap_status": l.sap_status,
                      "open_qty": l.open_qty, "ready_qty": l.ready_qty, "present": l.present} for l in lines)
        with self._write_locks["plan_line_daily"]:
            self.b.transaction([Op("delete", "plan_line_daily", where=eq(source=source, month=month, snapshot_date=day))]
                               + ([Op("insert_many", "plan_line_daily", rows=rows)] if rows else []))

    def daily(self, source, month):
        from ..store.bq import eq
        rows = sorted(self.b.rows("plan_line_daily", eq(source=source, month=month)), key=lambda r: (r["snapshot_date"], r["line_id"]))
        return [DailyLine(r["month"], r["snapshot_date"], r["line_id"], r["sap_status"],
                          None if r["open_qty"] is None else float(r["open_qty"]),
                          None if r["ready_qty"] is None else float(r["ready_qty"]), bool(r["present"])) for r in rows]

    READY_OPEN_RECHECK = 300.0  # seconds before a month with no opening yet is read again (another instance may take it)

    def ready_open(self, source, month):
        import time
        from ..store.bq import eq
        key = (source, month)
        hit = self._ready_open.get(key)
        if hit and (hit[1] is not None or time.monotonic() - hit[0] < self.READY_OPEN_RECHECK):
            return hit[1]
        try:
            rows = _ready_open(self.b.rows("plan_ready_open", eq(source=source, month=month)))
        except Exception as exc:  # noqa: BLE001 - e.g. the table is not created yet: efficiency counts invoices only
            import logging
            logging.getLogger("planning.repository").warning("Ready opening of %s not readable: %s", month, exc)
            rows = None
        self._ready_open[key] = (time.monotonic(), rows)
        return rows

    def save_ready_open(self, source, month, lines, at):
        from ..store.bq import Conflict, Op, eq
        with self._write_locks["plan_ready_open"]:
            if self.b.rows("plan_ready_open", eq(source=source, month=month), limit=1):
                return False
            names = ("source", "month", "line_id", "division", "customer_id", "ready_qty", "unit_price", "captured_at")
            mark, *rest = (dict(zip(names, (source, month, *_ready_open_row(l), at))) for l in _with_mark(lines))
            # The month's mark goes in first and must be new: if another instance (or the CLI) took the opening meanwhile,
            # that insert changes nothing and the whole transaction is undone (3 Dec 2026: two runs at once stored it twice)
            ops = [Op("insert_unique", "plan_ready_open", row=mark, must_change=True)]
            if rest:
                ops.append(Op("insert_many", "plan_ready_open", rows=tuple(rest)))
            try:
                self.b.transaction(ops)
            except Conflict:
                return False
            finally:
                self._ready_open.pop((source, month), None)
        return True

    def refresh_requests(self, limit=20):
        rows = sorted(self.b.rows("data_refresh"), key=lambda r: r.get("requested_at") or "", reverse=True)
        return [{k: r.get(k) for k in REFRESH_COLUMNS} for r in rows[:limit]]

    def add_refresh_request(self, row):
        self.b.insert("data_refresh", {k: row.get(k) for k in REFRESH_COLUMNS})

    def reset(self, source):
        from ..store.bq import eq
        with self._write_locks["plan_line_state"], self._write_locks["plan_freezes"]:
            for table in ("plan_line_state", "plan_line_audit", "plan_baselines", "plan_freezes", "plan_line_daily", "plan_ready_open"):
                self.b.delete(table, eq(source=source))
            self._ready_open = {k: v for k, v in self._ready_open.items() if k[0] != source}
            with self._lock:
                self._states.pop(source, None)
                self._freezes.pop(source, None)
                for key in [k for k in self._baselines if k[0] == source]:
                    del self._baselines[key]


def _with_mark(lines: list[ReadyOpenLine]) -> list[ReadyOpenLine]:
    return [ReadyOpenLine(READY_OPEN_MARK, "", "", 0.0, 0.0), *lines]


def _ready_open_row(l: ReadyOpenLine) -> tuple:
    return (l.line_id, l.division, l.customer_id, l.ready_qty, l.unit_price)


def _ready_open(rows) -> list[ReadyOpenLine] | None:
    rows = list(rows)
    if not rows:
        return None
    # Each line counts once, even if the opening was stored twice (3 Dec 2026: a double save doubled December's opening)
    seen: dict[str, ReadyOpenLine] = {}
    for r in rows:
        if r["line_id"] != READY_OPEN_MARK and r["line_id"] not in seen:
            seen[r["line_id"]] = ReadyOpenLine(r["line_id"], r["division"] or "", r["customer_id"] or "", float(r["ready_qty"] or 0.0),
                                               float(r["unit_price"] or 0.0))
    return list(seen.values())


def _bq_state(r) -> LineState:
    return LineState(planned_fy=r["planned_fy"], planned_week=r["planned_week"], status=r["status"], remarks=r["remarks"] or "",
                     delay_reason=r["delay_reason"], delay_remarks=r["delay_remarks"] or "", communicated_fy=r["communicated_fy"],
                     communicated_week=r["communicated_week"], version=int(r["version"] or 0), updated_by=r["updated_by"],
                     updated_at=r["updated_at"])
