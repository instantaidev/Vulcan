"""An in-memory BigQuery for the tests: the same `Backend` operations, atomic transactions, `modified` times that move on
every change, and a log of what was run. No test touches the real service."""

from __future__ import annotations

import copy
import threading
from datetime import datetime, timedelta, timezone

from app.store.bq import Conflict, Inc, Op, StoreError, TABLES

_EPOCH = datetime(2026, 1, 1, tzinfo=timezone.utc)


class FakeBackend:
    def __init__(self):
        self._data: dict[str, list[dict]] = {name: [] for name in TABLES}
        self._version: dict[str, int] = {name: 0 for name in TABLES}
        self._lock = threading.RLock()
        self.log: list[tuple] = []  # (kind, table) per step, for assertions
        self.fail: Exception | None = None  # set to make every call raise
        self.schema_ready = False

    # ---- helpers
    def _check(self):
        if self.fail:
            raise self.fail

    @staticmethod
    def _match(row: dict, where) -> bool:
        for col, op, val in where or []:
            cur = row.get(col)
            if op == "=":
                ok = cur == val
            elif cur is None or val is None:
                ok = False
            else:
                ok = {"<": cur < val, "<=": cur <= val, ">": cur > val, ">=": cur >= val}[op]
            if not ok:
                return False
        return True

    def _clean(self, table: str, row: dict) -> dict:
        cols = [c for c, _ in TABLES[table].columns]
        unknown = set(row) - set(cols)
        if unknown:
            raise ValueError(f"{table} has no column {sorted(unknown)}")
        return {c: copy.deepcopy(row.get(c)) for c in cols}

    def _bump(self, table: str):
        self._version[table] += 1

    def _insert(self, table: str, row: dict):
        r = self._clean(table, row)
        key = TABLES[table].key
        if any(all(x.get(k) == r.get(k) for k in key) for x in self._data[table]):
            raise StoreError(f"duplicate key in {table}")  # BigQuery has no keys, but a duplicate is always a bug here
        self._data[table].append(r)
        self._bump(table)

    def _update(self, table: str, where, values: dict) -> int:
        n = 0
        for row in self._data[table]:
            if self._match(row, where):
                for col, val in values.items():
                    row[col] = (row.get(col) or 0) + val.n if isinstance(val, Inc) else copy.deepcopy(val)
                n += 1
        if n:
            self._bump(table)
        return n

    def _delete(self, table: str, where) -> int:
        keep = [r for r in self._data[table] if not self._match(r, where)]
        n = len(self._data[table]) - len(keep)
        self._data[table] = keep
        if n:
            self._bump(table)
        return n

    # ---- Backend
    def ensure_schema(self):
        self._check()
        self.schema_ready = True

    def rows(self, table, where=None, *, order=None, limit=None):
        self._check()
        with self._lock:
            out = [copy.deepcopy(r) for r in self._data[table] if self._match(r, where)]
        if order:
            col, _, direction = order.partition(" ")
            out.sort(key=lambda r: (r[col] is None, r[col]), reverse=direction.lower() == "desc")
        return out[:limit] if limit else out

    def modified(self, table):
        self._check()
        return _EPOCH + timedelta(seconds=self._version[table]) if self.schema_ready or self._version[table] else None

    def insert(self, table, row):
        self._check()
        with self._lock:
            self.log.append(("insert", table))
            self._insert(table, row)

    def insert_many(self, table, rows):
        self._check()
        with self._lock:
            self.log.append(("insert_many", table))
            for r in rows:
                self._insert(table, r)

    def update(self, table, where, values) -> int:
        self._check()
        with self._lock:
            self.log.append(("update", table))
            return self._update(table, where, values)

    def upsert(self, table, row):
        self._check()
        with self._lock:
            self.log.append(("merge", table))
            r = self._clean(table, row)
            key = TABLES[table].key
            for existing in self._data[table]:
                if all(existing.get(k) == r.get(k) for k in key):
                    existing.update({c: v for c, v in r.items() if c in row})
                    self._bump(table)
                    return
            self._data[table].append(r)
            self._bump(table)

    def delete(self, table, where) -> int:
        self._check()
        with self._lock:
            self.log.append(("delete", table))
            return self._delete(table, where)

    def replace_all(self, table, rows):
        self._check()
        with self._lock:
            self.log.append(("load", table))
            self._data[table] = [self._clean(table, r) for r in rows]
            self._bump(table)

    def transaction(self, ops: list[Op]):
        self._check()
        with self._lock:
            snapshot = copy.deepcopy((self._data, self._version))
            self.log.append(("transaction", ",".join(o.table for o in ops)))
            try:
                for op in ops:
                    if op.kind == "insert":
                        self._insert(op.table, op.row)
                        n = 1
                    elif op.kind == "insert_unique":
                        key = TABLES[op.table].key
                        taken = any(all(x.get(k) == op.row.get(k) for k in key) for x in self._data[op.table])
                        n = 0 if taken else 1
                        if not taken:
                            self._insert(op.table, op.row)
                    elif op.kind == "insert_many":
                        for r in op.rows:
                            self._insert(op.table, r)
                        n = len(op.rows)
                    elif op.kind == "update":
                        n = self._update(op.table, op.where, op.values)
                    elif op.kind == "delete":
                        n = self._delete(op.table, op.where)
                    else:
                        raise ValueError(op.kind)
                    if op.must_change and n == 0:
                        raise Conflict("The record changed. Reload and try again.")
            except Exception:
                self._data, self._version = snapshot  # rolled back as a whole
                raise

    # ---- test conveniences
    def table(self, name: str) -> list[dict]:
        return copy.deepcopy(self._data[name])

    def touch(self, table: str):
        """Make `modified` move, as if another process had written the table."""
        with self._lock:
            self._bump(table)
