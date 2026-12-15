"""The shared BigQuery helper: SQL it builds, how it calls the client, and the in-memory twin the other tests rely on."""

import re
from datetime import datetime, timezone

import pytest

from app.store import bq
from app.store.bq import BqSettings, Conflict, Inc, Op, StoreError, TABLES, eq
from tests.fakes.bq_fake import FakeBackend

S = BqSettings("proj", "asia-south1")
NOW = datetime(2026, 11, 1, tzinfo=timezone.utc)


class Job:
    def __init__(self, rows=(), affected=1):
        self._rows, self.num_dml_affected_rows = rows, affected

    def result(self):
        return self._rows


class Client:
    """Records every query. Streaming inserts do not exist on it: calling one is an AttributeError."""

    def __init__(self, fail=None):
        self.queries, self.fail = [], fail

    def query(self, sql, job_config=None, location=None):
        if self.fail:
            raise self.fail
        self.queries.append((sql, job_config, location))
        return Job()


# ------------------------------------------------------------------------------------------------------- the builders
def test_select_is_parameterised_and_every_table_has_a_key():
    sql, params = bq.build_select(S, "users", eq(email="a@b.co"), "email desc", 5)
    assert plain(sql) == ("SELECT id, email, display_name, persona_id, scope, is_admin, disabled, created_at, designation, prefs, source, "
                   "directory_departments, password_issued_by FROM `proj.vulcan_app.users` WHERE email = @p0 ORDER BY email DESC LIMIT 5")
    assert params == [("p0", "STRING", "a@b.co")] and "a@b.co" not in sql
    assert all(t.key and all(k in dict(t.columns) for k in t.key) for t in TABLES.values())


def test_the_hash_is_only_in_the_secure_dataset():
    assert "password_hash" not in dict(TABLES["users"].columns)
    sql, _ = bq.build_select(S, "user_secrets", None, None, None)
    assert "`proj.vulcan_app_secure.user_secrets`" in sql
    for name, t in TABLES.items():
        if t.dataset == "app":
            assert not any("hash" in c and c not in ("identifier_hash", "code_hmac", "token_hash") for c, _ in t.columns), name


def test_a_bad_name_is_refused():
    with pytest.raises(ValueError):
        BqSettings("proj; DROP", "asia-south1")
    with pytest.raises(ValueError):
        bq.build_select(S, "users", [("email; --", "=", "x")], None, None)
    with pytest.raises(ValueError):
        bq.build_select(S, "users", [("email", "LIKE", "x")], None, None)


def test_a_conditional_update_with_an_increment_and_a_null_check():
    ops = [Op("update", "plan_line_state", values={"remarks": "x", "version": Inc(1)},
              where=eq(source="s", line_id="L") + [("version", "=", 3)], must_change=True),
           Op("insert", "plan_line_audit", row={"id": "a", "source": "s", "line_id": "L", "field": "remarks"})]
    sql, params = bq.build_transaction(S, ops)
    assert sql.startswith("BEGIN\n  BEGIN TRANSACTION;") and "COMMIT TRANSACTION;" in sql and "ROLLBACK TRANSACTION;" in sql
    sql = plain(sql)
    assert "version = version + 1" in sql and "WHERE source = @p1 AND line_id = @p2 AND version = @p3" in sql
    assert "IF @@row_count = 0 THEN RAISE USING MESSAGE = 'app_store_conflict'; END IF;" in sql
    assert sql.index("UPDATE") < sql.index("RAISE") < sql.index("INSERT")
    assert [p[2] for p in params][:4] == ["x", "s", "L", 3]
    where_null = bq.build_select(S, "users", [("source", "=", None)], None, None)[0]
    assert "source IS NULL" in plain(where_null)


def test_many_rows_travel_as_one_array_parameter():
    rows = [{"source": "s", "month": "2026-10", "line_id": f"L{i}", "division": "MMP", "customer_id": "C", "planned_fy": 2026,
             "planned_week": 3, "value": 1.5} for i in range(1000)]
    sql, params = bq.build_transaction(S, [Op("delete", "plan_baselines", where=eq(source="s", month="2026-10")),
                                           Op("insert_many", "plan_baselines", rows=tuple(rows))])
    assert "FROM UNNEST(@p2)" in sql and sum(1 for p in params if p[1] == "STRUCT_ARRAY") == 1
    assert sql.count("INSERT INTO") == 1  # one statement, not a thousand


def test_upsert_is_a_merge_on_the_key():
    p = bq._Params()
    sql = bq._upsert_sql(S, TABLES["department_member"], {"email": "a@b.co", "department": "MMP", "display_name": "A", "role": "planner",
                                                           "active": True}, p)
    sql = plain(sql)
    assert "ON T.email = S.email AND T.department = S.department" in sql and "WHEN MATCHED THEN UPDATE SET" in sql
    assert "display_name = S.display_name" in sql and "email = S.email," not in sql


# ------------------------------------------------------------------------------------------------ the real backend
def test_the_backend_caps_every_query_and_never_streams():
    c = Client()
    b = bq.BigQueryBackend(c, S)
    b.insert("users", {"id": "u", "email": "e"})
    b.update("users", eq(id="u"), {"disabled": True})
    b.delete("users", eq(id="u"))
    b.upsert("store_meta", {"key": "k", "value": "v"})
    b.transaction([Op("delete", "plan_freezes", where=eq(source="s"))])
    assert len(c.queries) == 5
    for sql, cfg, location in c.queries:
        assert cfg.maximum_bytes_billed == bq.MAX_BYTES and location == "asia-south1"
    assert not any(hasattr(c, n) for n in ("insert_rows", "insert_rows_json"))


def test_a_conflict_and_an_outage_are_told_apart_and_nothing_internal_leaks():
    with pytest.raises(Conflict):
        bq.BigQueryBackend(Client(RuntimeError("400 app_store_conflict at [1:1]")), S).transaction([Op("delete", "plan_freezes")])
    with pytest.raises(StoreError) as e:
        bq.BigQueryBackend(Client(ConnectionError("secret-token-xyz unreachable")), S).rows("users")
    assert "secret-token" not in str(e.value) and not isinstance(e.value, Conflict)


# ------------------------------------------------------------------------------------------------------ the fake
def test_the_fake_runs_a_transaction_all_or_nothing():
    f = FakeBackend()
    f.insert("plan_line_state", {"source": "s", "line_id": "L", "version": 1, "remarks": "a"})
    stale = [Op("update", "plan_line_state", values={"remarks": "b", "version": Inc(1)},
                where=eq(source="s", line_id="L") + [("version", "=", 0)], must_change=True),
             Op("insert", "plan_line_audit", row={"id": "x"})]
    with pytest.raises(Conflict):
        f.transaction(stale)
    assert f.table("plan_line_state")[0]["remarks"] == "a" and f.table("plan_line_audit") == []
    fresh = [Op("update", "plan_line_state", values={"remarks": "b", "version": Inc(1)},
                where=eq(source="s", line_id="L") + [("version", "=", 1)], must_change=True),
             Op("insert", "plan_line_audit", row={"id": "x"})]
    f.transaction(fresh)
    assert f.table("plan_line_state")[0]["version"] == 2 and len(f.table("plan_line_audit")) == 1


def test_the_fake_modified_time_moves_on_every_change_and_failures_can_be_injected():
    f = FakeBackend()
    f.ensure_schema()
    before = f.modified("users")
    f.insert("users", {"id": "u"})
    assert f.modified("users") > before and f.modified("personas") == before
    f.upsert("store_meta", {"key": "k", "value": "1"})
    f.upsert("store_meta", {"key": "k", "value": "2"})
    assert [r["value"] for r in f.table("store_meta")] == ["2"]
    f.fail = StoreError("down")
    with pytest.raises(StoreError):
        f.rows("users")


def plain(sql: str) -> str:
    """Column names are backquoted (`at` is a reserved word); drop the quotes to compare the shape."""
    return re.sub(r"`(\w+)`", r"\1", sql)
