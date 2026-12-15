import os

import pytest

from app.auth import cli
from app.auth.container import build_container
from app.auth.settings import AuthSettings
from tests.fakes import FakeClock, RecordingChannel


@pytest.fixture
def c(tmp_path):
    settings = AuthSettings(auth_mode="local", secret="s" * 40, db_path=str(tmp_path / "t.db"),
                            argon2_memory_kib=1024, argon2_time_cost=1, forgot_min_seconds=0)
    return build_container(settings, clock=FakeClock(), channel=RecordingChannel(), sleep=lambda s: None)


def run(c, *argv):
    lines = []
    code = cli.run(list(argv), container=c, out=lines.append)
    return code, "\n".join(lines)


def test_create_user_has_no_password_and_must_use_reset_flow(c):
    code, out = run(c, "create-user", "--email", " New@Example.com ", "--name", "Nina Patel", "--persona",
                    "finance-controller", "--scope", "plants=1010,1020", "--admin")
    assert code == 0 and "no password" in out
    u = c.store.users.get_by_email("new@example.com")
    assert u.password_hash is None and u.is_admin and u.scope == {"plants": ["1010", "1020"]}
    from app.auth.services.common import InvalidCredentials
    with pytest.raises(InvalidCredentials):
        c.login.login("new@example.com", "whatever password here", False)
    c.reset.forgot("new@example.com")
    code_ = c.channel.last_code()
    token = c.reset.verify("new@example.com", code_)
    c.reset.reset(token, "purple walrus drives a tractor", "purple walrus drives a tractor")
    assert c.login.login("new@example.com", "purple walrus drives a tractor", False).user.id == u.id


@pytest.mark.parametrize("args,fragment", [
    (["--email", "not-an-email", "--name", "A", "--persona", "sales-manager"], "valid email"),
    (["--email", "a@b.co", "--name", "A", "--persona", "nope"], "Unknown or invalid persona"),
    (["--email", "a@b.co", "--name", "A", "--persona", "sales-manager", "--scope", "region=x"], "unknown scope key"),
])
def test_create_user_errors(c, args, fragment, capsys):
    code, _ = run(c, "create-user", *args)
    assert code == 2 and fragment in capsys.readouterr().err


def test_duplicate_user_refused(c, capsys):
    args = ["create-user", "--email", "a@b.co", "--name", "A", "--persona", "sales-manager"]
    assert run(c, *args)[0] == 0 and run(c, *args)[0] == 2
    assert "already exists" in capsys.readouterr().err


def test_seed_demo_is_idempotent_and_prints_passwords_once(c, monkeypatch, tmp_path):
    monkeypatch.delenv("DEMO_USER_PASSWORD", raising=False)
    code, out = run(c, "seed-demo")
    assert code == 0
    users = c.store.users.list()
    assert len(users) == 8 and sum(u.is_admin for u in users) == 1  # one per persona plus the admin
    assert {u.persona_id for u in users} == {"sales-manager", "finance-controller", "production-manager", "management", "mmp-planner",
                                             "gears-planner", "department-admin"}
    lines = [l for l in out.splitlines() if l.startswith("  ") and "@" in l]
    assert len(lines) == 8
    email, password = lines[0].split()
    assert c.login.login(email, password, False)  # the printed password works
    code, out2 = run(c, "seed-demo")
    assert len(c.store.users.list()) == 8 and "created" not in out2 and out2.count("exists") == 8
    assert password not in c.store.dump_text()


def test_seed_demo_with_shared_password_from_env(c, monkeypatch):
    monkeypatch.setenv("DEMO_USER_PASSWORD", "shared demo passphrase 2026")
    code, out = run(c, "seed-demo")
    assert "shared demo passphrase" not in out and "DEMO_USER_PASSWORD" in out
    assert c.login.login("maya.chen@example.com", "shared demo passphrase 2026", False)


def test_seed_demo_rejects_weak_shared_password(c, monkeypatch, capsys):
    monkeypatch.setenv("DEMO_USER_PASSWORD", "password")
    assert run(c, "seed-demo")[0] == 2 and "Password rejected" in capsys.readouterr().err


def test_no_password_is_written_to_the_repository(c, monkeypatch):
    monkeypatch.setenv("DEMO_USER_PASSWORD", "unique-sentinel-passphrase-xyz")
    run(c, "seed-demo")
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for base, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in (".pytest_cache", "__pycache__", "data")]
        for f in files:
            if f.endswith((".py", ".yaml", ".md", ".txt", ".example")) and f != "test_auth_cli.py":
                assert "unique-sentinel-passphrase-xyz" not in open(os.path.join(base, f), errors="ignore").read()


def test_list_disable_enable(c):
    run(c, "seed-demo")
    token, _ = c.sessions.create(c.store.users.get_by_email("maya.chen@example.com").id)
    code, out = run(c, "list-users")
    assert "maya.chen@example.com" in out and "admin" in out
    assert run(c, "disable-user", "MAYA.chen@example.com")[0] == 0
    assert c.store.users.get_by_email("maya.chen@example.com").disabled
    from app.auth.services.session_service import SessionInvalid
    with pytest.raises(SessionInvalid):
        c.sessions.resolve(token)  # sessions of a disabled user are revoked
    assert "enabled" in run(c, "enable-user", "maya.chen@example.com")[1]
    assert run(c, "disable-user", "nobody@example.com")[0] == 2


def test_list_users_empty_hint(c):
    assert "seed-demo" in run(c, "list-users")[1]


def test_clear_lockout(c):
    run(c, "seed-demo")
    from app.auth.services.common import InvalidCredentials, TooManyAttempts
    for _ in range(5):
        with pytest.raises(InvalidCredentials):
            c.login.login("maya.chen@example.com", "wrong wrong wrong", False)
    with pytest.raises(TooManyAttempts):
        c.login.login("maya.chen@example.com", "wrong wrong wrong", False)
    assert run(c, "clear-lockout", "Maya.Chen@example.com")[0] == 0
    with pytest.raises(InvalidCredentials):
        c.login.login("maya.chen@example.com", "wrong wrong wrong", False)


def test_personas_export_import_round_trip(c, tmp_path):
    f = tmp_path / "personas.yaml"
    before = c.store.personas.list()
    assert run(c, "export-personas", str(f))[0] == 0
    assert run(c, "import-personas", str(f))[0] == 0
    assert c.store.personas.list() == before
    # export to the screen too
    assert "sales-manager" in run(c, "export-personas")[1]


def test_import_rejects_bad_file_and_changes_nothing(c, tmp_path, capsys):
    f = tmp_path / "bad.yaml"
    f.write_text("personas:\n  - id: sales-manager\n    role: X\n")
    before = c.store.personas.list()
    assert run(c, "import-personas", str(f))[0] == 2
    assert c.store.personas.list() == before and "is required" in capsys.readouterr().err
    assert run(c, "import-personas", str(tmp_path / "missing.yaml"))[0] == 2
