"""The SQLite -> BigQuery migration, on a temporary SQLite file and the in-memory BigQuery."""

import json
import sqlite3

import pytest

from app.auth.adapters.bigquery_store import BigQueryAuthStore
from app.auth.adapters.sqlite_store import SqliteStore
from app.auth.models import AuditEvent, OtpChallenge, ResetToken, User
from app.planning.models import LineState
from app.planning.repository import BaselineLine, BigQueryPlanningRepository, SqlitePlanningRepository
from app.store import migrate
from tests.fakes.bq_fake import FakeBackend


@pytest.fixture
def old_db(tmp_path):
    """A SQLite app database with a bit of everything, including a session row that must not travel."""
    path = str(tmp_path / "app.db")
    s = SqliteStore(path)
    s.users.add(User(id="u1", email="a@x.co", display_name="Ana", persona_id="mmp-planner", password_hash="$argon2id$SECRET1",
                     scope={"divisions": ["MMP"]}, created_at=1000.0, source="directory", directory_departments=["MMP"]))
    s.users.add(User(id="u2", email="b@x.co", display_name="Bo", persona_id="management", password_hash=None, created_at=1001.0, is_admin=True))
    s.users.add_password_history("u1", "$argon2id$OLD1", 900.0)
    s.users.add_password_history("u1", "$argon2id$OLD2", 950.0)
    s.users.mark_lockout_cleared("a@x.co", 1100.0)
    s.otp.add_challenge(OtpChallenge(id="c1", user_id="u1", code_hmac="HM", created_at=1.0, expires_at=2.0, attempts=2))
    s.otp.add_reset_token(ResetToken(id="t1", token_hash="TH", user_id="u1", challenge_id="c1", created_at=1.0, expires_at=2.0))
    s.personas.save({"id": "mmp-planner", "audience": "employee", "views": ["delays"]})
    s.personas.save({"id": "management", "audience": "management"})
    for i in range(3):
        s.audit.write(AuditEvent(event="login_success", user_id="u1", at=1000.0 + i, detail={"n": i}))
    repo = SqlitePlanningRepository(s)
    repo.apply_edit("simulated", "L/1/1", LineState(), 0, {"remarks": "hi", "status": "design"}, [("remarks", "", "hi"), ("status", "planned", "design")], "Ana", "t")
    repo.freeze("simulated", "2026-10", [BaselineLine(f"L{i}", "MMP", "C", 2026, 3, 1.5) for i in range(40)], "t", "Bo")
    s._db.execute("INSERT INTO sessions (id,token_hash,user_id,created_at,last_seen,idle_expires_at,absolute_expires_at,remember)"
                  " VALUES ('s1','h','u1',1,1,9,9,0)")
    s.close()
    return path


def _ro(path):
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    return db


MEMBERS = [{"email": "a@x.co", "display_name": "Ana", "department": "MMP", "role": "planner", "active": True, "updated_at": None, "updated_by": "seed"},
           {"email": "a@x.co", "display_name": "Ana", "department": "IGS", "role": "planner", "active": True, "updated_at": None, "updated_by": "seed"}]


def run(path, backend, **kw):
    lines = []
    code = migrate.run(path, backend, old_members=lambda: list(MEMBERS), out=lines.append, **kw)
    return code, "\n".join(lines)


def test_every_table_is_copied_and_the_counts_match(old_db):
    b = FakeBackend()
    code, text = run(old_db, b)
    assert code == 0 and "MISMATCH" not in text and "Migrated." in text
    counts = {t: len(b.table(t)) for t in ("users", "user_secrets", "password_history", "otp_challenges", "reset_tokens", "lockout_clears",
                                           "personas", "auth_events", "plan_line_state", "plan_line_audit", "plan_freezes", "plan_baselines",
                                           "department_member")}
    assert counts == {"users": 2, "user_secrets": 2, "password_history": 2, "otp_challenges": 1, "reset_tokens": 1, "lockout_clears": 1,
                      "personas": 2, "auth_events": 3, "plan_line_state": 1, "plan_line_audit": 2, "plan_freezes": 1, "plan_baselines": 40,
                      "department_member": 2}
    assert b.table("store_meta") and any(r["key"] == "migrated_at" for r in b.table("store_meta"))


def test_sessions_are_skipped(old_db):
    b = FakeBackend()
    run(old_db, b)
    from app.store.bq import TABLES
    assert "sessions" not in TABLES and "sessions" not in migrate.convert(_ro(old_db))  # there is nowhere for them to go
    assert all("s1" not in json.dumps(b.table(t), default=str) for t in TABLES)


def test_hashes_go_to_the_secure_tables_only(old_db):
    b = FakeBackend()
    run(old_db, b)
    assert {r["user_id"]: r["password_hash"] for r in b.table("user_secrets")} == {"u1": "$argon2id$SECRET1", "u2": None}
    assert all("password_hash" not in r for r in b.table("users"))
    app_text = "".join(json.dumps(b.table(t), default=str) for t in ("users", "personas", "auth_events", "otp_challenges", "plan_line_state"))
    assert "SECRET1" not in app_text and "OLD1" not in app_text


def test_the_migrated_data_is_what_the_app_reads(old_db):
    b = FakeBackend()
    run(old_db, b)
    store, planning = BigQueryAuthStore(b, background_audit=False), BigQueryPlanningRepository(b)
    u = store.users.get_by_email("a@x.co")
    assert (u.password_hash, u.scope, u.source, u.directory_departments, u.session_version) == ("$argon2id$SECRET1", {"divisions": ["MMP"]}, "directory", ["MMP"], 0)
    assert store.users.get_by_email("b@x.co").is_admin and store.users.get_by_email("b@x.co").password_hash is None
    assert store.users.password_history("u1", 5) == ["$argon2id$OLD2", "$argon2id$OLD1"]
    assert store.users.lockout_cleared_at("a@x.co") == 1100.0 and store.personas.count() == 2
    assert [e.detail["n"] for e in store.audit.list(10)] == [2, 1, 0]
    assert planning.get_state("simulated", "L/1/1").remarks == "hi" and len(planning.baseline("simulated", "2026-10")) == 40
    assert planning.freezes("simulated")["2026-10"].frozen_by == "Bo"


def test_a_rerun_is_refused_unless_forced(old_db):
    b = FakeBackend()
    assert run(old_db, b)[0] == 0
    b.insert("lockout_clears", {"email": "later@x.co", "at": None})  # something written after the switch
    code, text = run(old_db, b)
    assert code == 2 and "Already migrated" in text and len(b.table("lockout_clears")) == 2
    assert run(old_db, b, force=True)[0] == 0 and len(b.table("lockout_clears")) == 1  # replaced from the source


def test_a_dry_run_writes_nothing(old_db):
    b = FakeBackend()
    code, text = run(old_db, b, dry_run=True)
    assert code == 0 and "Dry run" in text and "users=2" in text and "sessions" not in text
    assert all(b.table(t) == [] for t in ("users", "plan_baselines", "store_meta")) and not b.schema_ready


def test_a_count_mismatch_fails_and_is_not_recorded(old_db):
    class Lossy(FakeBackend):
        def replace_all(self, table, rows):
            super().replace_all(table, rows[:-1] if table == "plan_baselines" else rows)

    b = Lossy()
    code, text = run(old_db, b)
    assert code == 1 and "plan_baselines" in text and "MISMATCH" in text
    assert not any(r["key"] == "migrated_at" for r in b.table("store_meta"))


def test_a_missing_file_and_the_source_is_never_written(tmp_path, old_db):
    assert run(str(tmp_path / "nope.db"), FakeBackend())[0] == 2
    before = open(old_db, "rb").read()
    run(old_db, FakeBackend())
    assert open(old_db, "rb").read() == before  # opened read-only
