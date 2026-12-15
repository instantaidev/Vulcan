"""Directory users: fail-closed persona, initial passwords and the credential file, handoff, email safety, login source."""

import os
import stat

import pytest

from app import config
from app.auth import cli as auth_cli
from app.auth.container import build_container, set_container
from app.auth.models import User
from app.auth.services.common import InvalidCredentials
from app.auth.settings import AuthSettings
from app.personas import effective_persona
from app.planning import freeze
from app.planning.services import Scope, scoped
from tests.fakes import FakeClock, RecordingChannel


@pytest.fixture
def c(tmp_path):
    settings = AuthSettings(auth_mode="local", secret="s" * 40, db_path=str(tmp_path / "t.db"),
                            argon2_memory_kib=1024, argon2_time_cost=1, forgot_min_seconds=0)
    cont = build_container(settings, clock=FakeClock(), channel=RecordingChannel(), sleep=lambda s: None)
    set_container(cont)
    yield cont
    set_container(None)


def directory_user(c, email, name, depts, **kw):
    u = User(id=email.split("@")[0], email=email, display_name=name, persona_id="department-planner",
             scope={"divisions": depts}, created_at=c.clock.now(), source="directory", directory_departments=depts, **kw)
    c.store.users.add(u)
    return u


def cli(c, *argv):
    lines = []
    code = auth_cli.run(list(argv), container=c, out=lines.append)
    return code, "\n".join(lines)


# ------------------------------------------------------------------------------------------------ fail closed
def test_planner_without_departments_sees_nothing(c):
    base = c.personas.get("department-planner")
    for scope in (None, {}, {"divisions": []}):
        persona = effective_persona(base, "No Depts", scope)
        s = Scope.of(persona)
        assert s.divisions == () and not s.allows("MMP") and not s.allows("DAC")
        assert scoped([], s) == []


def test_empty_scope_is_nothing_but_a_missing_key_is_everything():
    class P:
        capabilities, name = (), "x"
    p = P()
    p.scope = {"divisions": []}
    assert Scope.of(p).divisions == ()
    p.scope = {}
    assert Scope.of(p).divisions is None


def test_planner_scope_is_the_users_departments_and_label_is_joined(c):
    persona = effective_persona(c.personas.get("department-planner"), "G", {"divisions": ["TRD", "BHT"]})
    assert Scope.of(persona).divisions == ("TRD", "BHT") and persona.scope_label == "TRD · BHT"
    assert Scope.of(persona).allows("TRD") and not Scope.of(persona).allows("MMP")


# ------------------------------------------------------------------------------------------------ credentials
def test_issue_writes_a_0600_file_prints_no_password_and_passwords_work(c, tmp_path, capsys):
    path = tmp_path / "credential.md"
    a = directory_user(c, "a@viecl.com", "Anita", ["DAC"])
    directory_user(c, "b@viecl.com", "Bala", ["TRD", "BHT"])
    code, out = cli(c, "issue-initial-passwords", "--out", str(path))
    assert code == 0 and "2 initial passwords issued" in out
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    text = path.read_text()
    assert text.startswith("# Initial passwords (LOCAL ONLY)") and "Do not commit" in text and text.count("| a@viecl.com") == 1
    assert "TRD + BHT" in text
    password = text.split("| a@viecl.com |")[1].split("`")[1]
    assert password not in out and password not in capsys.readouterr().out
    assert c.login.login("a@viecl.com", password, False).user.id == a.id
    assert c.store.users.get_by_email("a@viecl.com").password_issued_by == "initial"
    assert password not in c.store.dump_text()  # only the hash is stored


def test_issued_passwords_pass_the_policy(c, tmp_path):
    for i in range(15):
        directory_user(c, f"p{i}@viecl.com", f"P{i}", ["DAC"])
    cli(c, "issue-initial-passwords", "--out", str(tmp_path / "x.md"))
    assert all(u.password_hash for u in c.store.users.list())
    text = (tmp_path / "x.md").read_text()
    for line in text.splitlines():
        if line.startswith("| p"):
            email, pw = line.split("|")[2].strip(), line.split("`")[1]
            assert c.policy.check(pw, email) is None


def test_no_overwrite_without_force_and_nothing_changes(c, tmp_path, capsys):
    path = tmp_path / "credential.md"
    path.write_text("keep me")
    directory_user(c, "a@viecl.com", "Anita", ["DAC"])
    code, _ = cli(c, "issue-initial-passwords", "--out", str(path))
    assert code == 2 and "already exists" in capsys.readouterr().err
    assert path.read_text() == "keep me" and c.store.users.get_by_email("a@viecl.com").password_hash is None


def test_existing_passwords_are_unchanged_and_not_listed_with_a_password(c, tmp_path):
    own = directory_user(c, "own@viecl.com", "Owner", ["MMP"], password_hash=None)
    own.password_hash = c.hasher.hash("my own long passphrase")
    c.store.users.update(own)
    directory_user(c, "new@viecl.com", "Newbie", ["DAC"])
    path = tmp_path / "c.md"
    code, out = cli(c, "issue-initial-passwords", "--out", str(path))
    assert "1 initial passwords issued, 1 unchanged" in out
    assert c.store.users.get_by_email("own@viecl.com").password_hash == own.password_hash
    text = path.read_text()
    assert "| own@viecl.com" not in text and "Owner (own@viecl.com)" in text


def test_non_directory_and_disabled_users_get_no_password(c, tmp_path):
    auth_cli.create_user(c, "demo@viecl.com", "Demo", "department-admin")
    off = directory_user(c, "off@viecl.com", "Off", ["DAC"])
    off.disabled = True
    c.store.users.update(off)
    code, out = cli(c, "issue-initial-passwords", "--out", str(tmp_path / "c.md"))
    assert "0 initial passwords issued" in out
    assert c.store.users.get_by_email("demo@viecl.com").password_hash is None
    assert c.store.users.get_by_email("off@viecl.com").password_hash is None


def test_expire_clears_only_initial_passwords_and_deletes_the_file(c, tmp_path):
    path = tmp_path / "c.md"
    directory_user(c, "a@viecl.com", "Anita", ["DAC"])
    directory_user(c, "b@viecl.com", "Bala", ["MMP"])
    cli(c, "issue-initial-passwords", "--out", str(path))
    pw_a = path.read_text().split("| a@viecl.com |")[1].split("`")[1]
    ua = c.store.users.get_by_email("a@viecl.com")
    token, _ = c.sessions.create(ua.id)
    # Bala resets her password herself before the handoff
    c.reset.forgot("b@viecl.com")
    token = c.reset.verify("b@viecl.com", c.channel.last_code())
    c.reset.reset(token, "purple walrus drives a tractor", "purple walrus drives a tractor")
    assert c.store.users.get_by_email("b@viecl.com").password_issued_by is None
    code, out = cli(c, "expire-initial-passwords", "--out", str(path))
    assert code == 0 and "Cleared 1 initial passwords and deleted" in out and not path.exists()
    ua = c.store.users.get_by_email("a@viecl.com")
    assert ua.password_hash is None
    with pytest.raises(Exception):
        c.sessions.resolve(token)  # the handoff ends those sessions
    with pytest.raises(InvalidCredentials):
        c.login.login("a@viecl.com", pw_a, False)
    assert c.login.login("b@viecl.com", "purple walrus drives a tractor", False)  # kept
    # the cleared user sets a new password through the normal reset flow
    c.reset.forgot("a@viecl.com")
    token = c.reset.verify("a@viecl.com", c.channel.last_code())
    c.reset.reset(token, "another long phrase for anita", "another long phrase for anita")
    assert c.login.login("a@viecl.com", "another long phrase for anita", False)


def test_force_reissues_initial_passwords_but_never_self_chosen(c, tmp_path):
    path = tmp_path / "c.md"
    directory_user(c, "a@viecl.com", "Anita", ["DAC"])
    cli(c, "issue-initial-passwords", "--out", str(path))
    first = path.read_text().split("| a@viecl.com |")[1].split("`")[1]
    code, out = cli(c, "issue-initial-passwords", "--out", str(path), "--force")
    second = path.read_text().split("| a@viecl.com |")[1].split("`")[1]
    assert code == 0 and "1 initial passwords issued" in out and first != second
    assert c.login.login("a@viecl.com", second, False)


def test_credential_file_is_git_ignored():
    root = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
    with open(os.path.join(root, ".gitignore")) as fh:
        assert "credential.md" in fh.read().split()


# ------------------------------------------------------------------------------------------------ email safety
def test_freeze_notices_skip_directory_users_by_default(c, monkeypatch):
    directory_user(c, "trd@viecl.com", "Gaurav", ["TRD", "BHT"])
    monkeypatch.setattr(config, "DIRECTORY_EMAILS_ENABLED", False)
    assert "trd@viecl.com" not in freeze.division_recipients("TRD")


def test_freeze_notices_include_directory_users_when_enabled(c, monkeypatch):
    directory_user(c, "trd@viecl.com", "Gaurav", ["TRD", "BHT"])
    monkeypatch.setattr(config, "DIRECTORY_EMAILS_ENABLED", True)
    assert "trd@viecl.com" in freeze.division_recipients("TRD") and "trd@viecl.com" in freeze.division_recipients("BHT")
    assert "trd@viecl.com" not in freeze.division_recipients("MMP")  # only departments in their scope


def test_planner_without_departments_is_never_a_recipient(c, monkeypatch):
    monkeypatch.setattr(config, "DIRECTORY_EMAILS_ENABLED", True)
    u = directory_user(c, "none@viecl.com", "None", ["DAC"])
    u.scope, u.directory_departments = None, None
    c.store.users.update(u)
    assert "none@viecl.com" not in freeze.division_recipients("DAC")


def test_a_directory_users_own_password_reset_email_is_still_sent(c, monkeypatch):
    monkeypatch.setattr(config, "DIRECTORY_EMAILS_ENABLED", False)
    directory_user(c, "a@viecl.com", "Anita", ["DAC"])
    c.reset.forgot("a@viecl.com")
    assert c.channel.last_code()


# ------------------------------------------------------------------------------------------------ login source
def test_directory_users_default_to_bigquery_when_enabled(monkeypatch):
    from fastapi.testclient import TestClient
    from app import data_source
    from main import app
    monkeypatch.setattr(data_source, "usable", lambda s: s in ("simulated", "bigquery"))
    cont = build_container(AuthSettings(auth_mode="local", secret="s" * 40, db_path=":memory:", argon2_memory_kib=1024,
                                        argon2_time_cost=1), clock=FakeClock(), channel=RecordingChannel())
    set_container(cont)
    try:
        cont.store.users.add(User(id="d", email="d@viecl.com", display_name="D", persona_id="department-planner",
                                  password_hash=cont.hasher.hash("long enough passphrase"), scope={"divisions": ["DAC"]},
                                  created_at=0, source="directory", directory_departments=["DAC"]))
        cont.store.users.add(User(id="o", email="o@viecl.com", display_name="O", persona_id="department-planner",
                                  password_hash=cont.hasher.hash("long enough passphrase"), scope={"divisions": ["DAC"]},
                                  created_at=0))
        client = TestClient(app)
        body = lambda e, **kw: {"email": e, "password": "long enough passphrase", "remember": False, **kw}
        hdr = {"X-Requested-With": "fetch"}
        r = client.post("/api/auth/login", json=body("d@viecl.com"), headers=hdr)
        assert r.status_code == 200 and r.json()["dataSource"] == "bigquery"
        r = client.post("/api/auth/login", json=body("o@viecl.com"), headers=hdr)
        assert r.status_code == 200 and r.json()["dataSource"] == config.DEFAULT_DATA_SOURCE
        r = client.post("/api/auth/login", json=body("d@viecl.com", dataSource="simulated"), headers=hdr)
        assert r.json()["dataSource"] == "simulated"  # an explicit choice still wins
    finally:
        set_container(None)
