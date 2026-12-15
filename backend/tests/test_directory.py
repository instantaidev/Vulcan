"""Department member directory: seed file, push, sync into users. Fake repository: BigQuery is never reached."""

from datetime import datetime, timedelta, timezone

import pytest

from app.auth.container import build_container
from app.auth.settings import AuthSettings
from app.directory import cli as dcli
from app.directory import seed as seed_mod
from app.directory.models import MemberRow, group_by_email, problem
from app.auth.services.session_service import SessionInvalid
from app.directory.sync import DirectorySyncer, apply_sync, plan_sync
from tests.fakes import FakeClock, RecordingChannel

DEPTS = ["MMP", "MPD", "IGS", "FAB", "FDR", "TRD", "BHT", "PNB", "UNC", "DAC", "GEARS"]
NOW = datetime(2026, 11, 12, 9, 0, tzinfo=timezone.utc)


def row(email, dept, name="Test Person", role="planner", active=True):
    return MemberRow(email, name, dept, role, active, NOW, "test")


class FakeRepo:
    def __init__(self, rows=None, table=True):
        self.data = {r.normalised().key(): r.normalised() for r in (rows or [])}
        self.table, self.version, self.fail, self.writes, self.query_count = table, 1, None, [], 0

    def ensure_table(self):
        self.table = True

    def modified_at(self):
        if self.fail:
            raise self.fail
        return NOW + timedelta(minutes=self.version) if self.table else None

    def rows(self):
        if self.fail:
            raise self.fail
        self.query_count += 1
        return list(self.data.values())

    def upsert(self, rows):
        self.writes.append(list(rows))
        for r in rows:
            self.data[r.key()] = r
        self.version += 1

    def delete(self, email):
        self.writes.append(("delete", email))
        self.data = {k: r for k, r in self.data.items() if r.email != email}
        self.version += 1

    def set(self, *rows):
        for r in rows:
            self.data[r.normalised().key()] = r.normalised()
        self.version += 1


@pytest.fixture
def c(tmp_path):
    settings = AuthSettings(auth_mode="local", secret="s" * 40, db_path=str(tmp_path / "t.db"),
                            argon2_memory_kib=1024, argon2_time_cost=1, forgot_min_seconds=0)
    return build_container(settings, clock=FakeClock(), channel=RecordingChannel(), sleep=lambda s: None)


def syncer(c, repo):
    return DirectorySyncer(repo, c, DEPTS)


# ---------------------------------------------------------------------------------------------------- the model
def test_grouping_collects_departments_per_email_and_lowercases():
    members, skipped = group_by_email([row("Gaurav@Viecl.com", "TRD"), row("gaurav@viecl.com", "BHT"),
                                       row("x@y.co", "DAC", role="admin")], DEPTS)
    assert members["gaurav@viecl.com"].departments == ("TRD", "BHT") and members["x@y.co"].role == "admin" and not skipped


@pytest.mark.parametrize("r,why", [(row("nope", "MMP"), "malformed email"), (row("a@b.co", "ZZZ"), "unknown department"),
                                   (row("a@b.co", "MMP", role="boss"), "unknown role"), (row("a@b.co", "MMP", name=" "), "missing name")])
def test_problem_reasons(r, why):
    assert problem(r.normalised(), DEPTS) == why


def test_the_shipped_seed_file_is_valid_and_has_ten_rows_for_eight_people():
    rows = seed_mod.load_seed()
    members, skipped = group_by_email(rows, DEPTS)
    assert len(rows) == 10 and not skipped and len(members) == 8
    assert members["gauravthakur@viecl.com"].departments == ("TRD", "BHT")
    assert members["unc@radiantdrilling.com"].departments == ("PNB", "UNC")
    assert all(r.email == r.email.lower() for r in rows)


# ---------------------------------------------------------------------------------------------------- push
def push(repo, *flags, file=None):
    lines = []
    code = dcli.run(["push", *flags, *(["--file", file] if file else [])], repo=repo, out=lines.append)
    return code, "\n".join(lines)


def test_push_creates_table_inserts_rows_and_second_run_changes_nothing():
    repo = FakeRepo(table=False)
    code, out = push(repo)
    assert code == 0 and repo.table and "10 inserted, 0 updated" in out
    assert {r.updated_by for r in repo.data.values()} == {"seed-file"}
    code, out = push(repo)
    assert code == 0 and "0 inserted, 0 updated, 0 deactivated, 10 unchanged" in out and len(repo.writes) == 1


def test_push_keeps_rows_added_in_bigquery_unless_deactivate_missing():
    repo = FakeRepo([row("extra@viecl.com", "DAC", "Extra")])
    push(repo)
    assert repo.data[("extra@viecl.com", "DAC")].active
    code, out = push(repo, "--deactivate-missing")
    extra = repo.data[("extra@viecl.com", "DAC")]
    assert code == 0 and not extra.active and "1 deactivated" in out and ("extra@viecl.com", "DAC") in repo.data


def test_push_dry_run_writes_and_creates_nothing():
    repo = FakeRepo(table=False)
    code, out = push(repo, "--dry-run")
    assert code == 0 and not repo.table and not repo.writes and "Nothing would be written" in out and "insert" in out


def test_push_updates_changed_name_and_skips_unknown_department(tmp_path):
    f = tmp_path / "m.yaml"
    f.write_text("members:\n  - {email: A@B.co, name: New Name, department: DAC}\n  - {email: c@d.co, name: C, department: NOPE}\n")
    repo = FakeRepo([row("a@b.co", "DAC", "Old Name")])
    code, out = push(repo, file=str(f))
    assert code == 0 and repo.data[("a@b.co", "DAC")].display_name == "New Name"
    assert "unknown department" in out and ("c@d.co", "NOPE") not in repo.data


def test_push_without_credentials_exits_1_with_the_hint(capsys):
    class NoCreds(FakeRepo):
        def ensure_table(self):
            raise type("DefaultCredentialsError", (Exception,), {})("no adc")
    assert push(NoCreds())[0] == 1
    assert "gcloud auth application-default login" in capsys.readouterr().err


def test_list_flags_rows_the_app_will_skip():
    lines = []
    repo = FakeRepo([row("a@b.co", "MMP"), row("c@d.co", "ZZZ")])
    assert dcli.run(["list"], repo=repo, out=lines.append) == 0
    text = "\n".join(lines)
    assert "skipped: unknown department" in text and "2 rows, 1 skipped" in text


# ---------------------------------------------------------------------------------------------------- sync
def test_new_member_becomes_an_invited_user_without_a_password(c):
    repo = FakeRepo([row("dac@viecl.com", "DAC", "Siddharth")])
    result = syncer(c, repo).run_once(force=True)
    u = c.store.users.get_by_email("dac@viecl.com")
    assert result.created == 1 and u.persona_id == "department-planner" and u.source == "directory"
    assert u.scope == {"divisions": ["DAC"]} and u.password_hash is None and not u.is_admin and not u.disabled


def test_departments_follow_planning_yaml_order_whatever_order_rows_arrive_in(c):
    members, _ = group_by_email([row("g@viecl.com", "BHT"), row("g@viecl.com", "TRD")], DEPTS)
    assert members["g@viecl.com"].departments == ("TRD", "BHT")  # TRD, the one with data, opens first


def test_member_in_two_departments_is_one_user_with_both(c):
    syncer(c, FakeRepo([row("g@viecl.com", "TRD", "Gaurav"), row("g@viecl.com", "BHT", "Gaurav")])).run_once(force=True)
    users = [u for u in c.store.users.list() if u.email == "g@viecl.com"]
    assert len(users) == 1 and users[0].scope == {"divisions": ["TRD", "BHT"]}


def test_admin_role_uses_the_admin_persona(c):
    syncer(c, FakeRepo([row("boss@viecl.com", "DAC", "Boss", role="admin")])).run_once(force=True)
    assert c.store.users.get_by_email("boss@viecl.com").persona_id == "department-admin"


def test_changes_are_picked_up_without_restart_only_when_the_table_changed(c):
    repo = FakeRepo([row("a@viecl.com", "DAC", "Old")])
    s = syncer(c, repo)
    s.run_once(force=True)
    queries = repo.query_count
    s.run_once()
    assert repo.query_count == queries  # unchanged table: metadata only
    repo.set(row("a@viecl.com", "DAC", "New"), row("a@viecl.com", "MMP", "New"))
    result = s.run_once()
    u = c.store.users.get_by_email("a@viecl.com")
    assert result.updated == 1 and u.display_name == "New" and u.scope == {"divisions": ["MMP", "DAC"]}  # planning.yaml order


def test_update_keeps_existing_sessions(c):
    repo = FakeRepo([row("a@viecl.com", "DAC")])
    s = syncer(c, repo)
    s.run_once(force=True)
    u = c.store.users.get_by_email("a@viecl.com")
    token, _ = c.sessions.create(u.id)
    repo.set(row("a@viecl.com", "DAC", "Renamed"))
    s.run_once()
    assert c.sessions.resolve(token).user_id == u.id


def test_removed_member_is_disabled_with_sessions_revoked_and_not_deleted(c):
    repo = FakeRepo([row("a@viecl.com", "DAC"), row("b@viecl.com", "MMP", "Bee")])
    s = syncer(c, repo)
    s.run_once(force=True)
    u = c.store.users.get_by_email("a@viecl.com")
    token, _ = c.sessions.create(u.id)
    repo.set(row("a@viecl.com", "DAC", active=False))
    result = s.run_once()
    u = c.store.users.get_by_email("a@viecl.com")
    assert result.disabled == 1 and u.disabled
    with pytest.raises(SessionInvalid):
        c.sessions.resolve(token)
    assert not c.store.users.get_by_email("b@viecl.com").disabled
    assert any(e.event == "user_disabled" and e.detail.get("via") == "directory" for e in c.store.audit.list())


def test_restored_member_is_enabled_and_keeps_the_password(c):
    repo = FakeRepo([row("a@viecl.com", "DAC"), row("b@viecl.com", "MMP", "Bee")])
    s = syncer(c, repo)
    s.run_once(force=True)
    u = c.store.users.get_by_email("a@viecl.com")
    u.password_hash = c.hasher.hash("a long enough secret phrase")
    c.store.users.update(u)
    repo.set(row("a@viecl.com", "DAC", active=False))
    s.run_once()
    repo.set(row("a@viecl.com", "DAC"))
    result = s.run_once()
    again = c.store.users.get_by_email("a@viecl.com")
    assert result.enabled == 1 and not again.disabled and again.password_hash == u.password_hash
    assert again.scope == {"divisions": ["DAC"]}


def test_a_user_an_administrator_disabled_stays_disabled(c):
    repo = FakeRepo([row("a@viecl.com", "DAC")])
    s = syncer(c, repo)
    s.run_once(force=True)
    u = c.store.users.get_by_email("a@viecl.com")
    u.disabled = True
    c.store.users.update(u)
    repo.set(row("a@viecl.com", "DAC", "Renamed"))
    s.run_once()
    assert c.store.users.get_by_email("a@viecl.com").disabled


def test_users_not_created_by_the_directory_are_untouched(c, caplog):
    from app.auth.cli import create_user
    create_user(c, "demo@viecl.com", "Demo Admin", "department-admin", admin=True)
    before = c.store.users.get_by_email("demo@viecl.com")
    with caplog.at_level("WARNING", logger="directory"):
        result = syncer(c, FakeRepo([row("demo@viecl.com", "DAC", "Changed"), row("x@viecl.com", "MMP", "X")])).run_once(force=True)
    after = c.store.users.get_by_email("demo@viecl.com")
    assert after == before and result.skipped == 1 and result.created == 1
    assert "demo@viecl.com" in caplog.text
    # and a directory table without it never disables it either
    syncer(c, FakeRepo([row("x@viecl.com", "MMP", "X")])).run_once(force=True)
    assert not c.store.users.get_by_email("demo@viecl.com").disabled


def test_rows_with_unknown_department_or_bad_email_are_skipped(c):
    result = syncer(c, FakeRepo([row("a@viecl.com", "ZZZ"), row("bad", "MMP")])).run_once(force=True)
    assert result.created == 0 and result.skipped == 2 and c.store.users.list() == []


def test_bigquery_error_keeps_users_and_logs_once_per_streak(c, caplog):
    repo = FakeRepo([row("a@viecl.com", "DAC")])
    s = syncer(c, repo)
    s.run_once(force=True)
    repo.fail = RuntimeError("network down")
    with caplog.at_level("WARNING", logger="directory"):
        assert s.run_once() is None and s.run_once(force=True) is None
    assert caplog.text.count("could not read BigQuery") == 1
    assert not c.store.users.get_by_email("a@viecl.com").disabled
    repo.fail = None
    repo.set(row("a@viecl.com", "DAC", "Back"))
    assert s.run_once().updated == 1  # the next interval retries


def test_an_empty_table_does_not_disable_everyone(c):
    repo = FakeRepo([row("a@viecl.com", "DAC")])
    s = syncer(c, repo)
    s.run_once(force=True)
    repo.data.clear()
    repo.version += 1
    s.run_once()
    assert not c.store.users.get_by_email("a@viecl.com").disabled


def test_check_lists_actions_and_changes_nothing(c):
    lines = []
    repo = FakeRepo([row("a@viecl.com", "DAC")])
    assert dcli.run(["check"], repo=repo, container=c, out=lines.append) == 0
    assert "create" in "\n".join(lines) and "1 to create" in lines[-1] and c.store.users.list() == []


def test_no_password_or_secret_is_written_to_the_table():
    repo = FakeRepo(table=False)
    push(repo)
    assert all(set(vars(r)) == {"email", "display_name", "department", "role", "active", "updated_at", "updated_by"}
               for r in repo.data.values())


def test_adding_a_member_row_needs_no_code_change_for_a_new_department(c):
    """Shape proof: a new person in any planning.yaml department becomes a login with only a row."""
    syncer(c, FakeRepo([row("new@viecl.com", "FAB", "New Person")])).run_once(force=True)
    assert c.store.users.get_by_email("new@viecl.com").scope == {"divisions": ["FAB"]}
