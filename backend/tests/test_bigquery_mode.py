"""The whole app in APP_STORE=bigquery mode, on the in-memory BigQuery: no SQLite file, live access config, fail-closed sign-in."""

import sqlite3

import pytest

from app.auth.adapters.bigquery_store import BigQueryAuthStore
from app.auth.container import build_container, set_container
from app.auth.settings import AuthSettings
from app.planning import lines as plan_lines
from tests.api_helpers import HEADERS, PASSWORD, make_api
from tests.fakes import FakeClock, RecordingChannel
from tests.fakes.bq_fake import FakeBackend
from tests.test_planning_api import client_for, get, patch


@pytest.fixture
def world():
    plan_lines.forget_seeding()
    backend = FakeBackend()
    api = make_api(backend=backend)
    api.backend = backend
    api.add_user("ana@example.com", "mmp-planner", "Ana Planner")
    api.add_user("boss@example.com", "management", "Bo Boss")
    yield api
    set_container(None)
    plan_lines.forget_seeding()


def other_process(world) -> BigQueryAuthStore:
    """A second process (the CLI, another instance) writing to the same BigQuery."""
    return BigQueryAuthStore(world.backend, background_audit=False)


# ---------------------------------------------------------------------------------------------------- no SQLite
def test_no_sqlite_file_is_opened_or_created(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    def boom(*a, **k):
        raise AssertionError("sqlite3.connect was called")

    monkeypatch.setattr(sqlite3, "connect", boom)
    settings = AuthSettings(auth_mode="local", secret="s" * 40, db_path=str(tmp_path / "must-not-exist.db"), app_store="bigquery",
                            argon2_memory_kib=1024, argon2_time_cost=1)
    c = build_container(settings, clock=FakeClock(), channel=RecordingChannel(), backend=FakeBackend(), check_personas=False)
    assert type(c.store).__name__ == "BigQueryAuthStore" and type(c.planning).__name__ == "BigQueryPlanningRepository"
    assert list(tmp_path.iterdir()) == [] and c.refresher is not None


def test_sqlite_stays_the_default_for_one_more_release():
    c = build_container(AuthSettings(auth_mode="local", secret="s" * 40, db_path=":memory:"), clock=FakeClock(), channel=RecordingChannel())
    assert type(c.store).__name__ == "SqliteStore" and c.refresher is None


# ------------------------------------------------------------------------------------- the app works end to end
def test_sign_in_edit_and_a_stale_edit_work_on_bigquery(world):
    ana = client_for(world, "ana@example.com")
    assert get(ana, "context").status_code == 200
    line = next(i for i in get(ana, "lines", pageSize=50, month="2026-09").json()["items"] if not i["dispatched"])
    ok = patch(ana, line["lineId"], expectedVersion=line["version"], remarks="Ready")
    assert ok.status_code == 200 and ok.json()["line"]["version"] == line["version"] + 1
    stale = patch(ana, line["lineId"], expectedVersion=line["version"], remarks="Hold")
    assert stale.status_code == 409
    assert world.backend.table("plan_line_state")[0]["remarks"] == "Ready"
    world.c.store.audit.flush()
    assert any(e.event == "login_success" for e in world.c.store.audit.list(20))
    assert "password" not in world.c.store.dump_text().lower().replace("password_issued_by", "")


def test_a_password_reset_works_and_the_old_sessions_end(world):
    ana = client_for(world, "ana@example.com")
    assert ana.get("/api/auth/session").status_code == 200
    world.post("/api/auth/password/forgot", {"email": "ana@example.com"})
    code = world.channel.last_code()
    token = world.post("/api/auth/password/otp/verify", {"email": "ana@example.com", "code": code}).json()["resetToken"]
    new = "a brand new long passphrase 2026"
    assert world.post("/api/auth/password/reset", {"resetToken": token, "newPassword": new, "confirmPassword": new}).status_code in (200, 204)
    assert ana.get("/api/auth/session").status_code == 401  # the version moved: every old cookie is dead
    assert world.backend.table("user_secrets")  # and the new hash is in the secure table only


# --------------------------------------------------------------------------------------- live access config (6.5)
def test_a_persona_change_in_bigquery_applies_after_a_refresh_tick_without_a_restart(world):
    ana = client_for(world, "ana@example.com")
    assert "plan-edit" in get(ana, "context").json()["capabilities"]
    store = other_process(world)
    persona = store.personas.get("mmp-planner")
    persona["capabilities"] = [c for c in persona["capabilities"] if c != "plan-edit"]
    store.personas.save(persona)
    assert "plan-edit" in get(ana, "context").json()["capabilities"]  # not seen until the next tick
    assert "personas" in world.c.refresher.tick()
    world.c.personas.invalidate()
    caps = get(ana, "context").json()["capabilities"]
    assert "plan-edit" not in caps
    line = next(iter(get(ana, "lines", pageSize=25, month="2026-09").json()["items"]))
    assert patch(ana, line["lineId"], expectedVersion=line["version"], status="design").status_code == 403  # refused on the next request


def test_a_department_move_changes_the_scope_after_a_tick(world):
    ana = client_for(world, "ana@example.com")
    before = {d["id"] for d in get(ana, "context").json()["divisions"]}
    other = other_process(world)
    user = other.users.get_by_email("ana@example.com")
    user.scope = {"divisions": ["GEARS"]}
    other.users.update(user)
    world.c.refresher.tick()
    after = {d["id"] for d in get(ana, "context").json()["divisions"]}
    assert after == {"GEARS"} and before != after


def test_a_user_disabled_in_bigquery_is_signed_out_after_a_tick(world):
    ana = client_for(world, "ana@example.com")
    assert ana.get("/api/auth/session").status_code == 200
    other = other_process(world)
    user = other.users.get_by_email("ana@example.com")
    user.disabled = True
    other.users.update(user)
    world.c.refresher.tick()
    assert ana.get("/api/auth/session").status_code == 401


def test_sign_in_is_unavailable_when_no_personas_can_be_read():
    plan_lines.forget_seeding()
    api = make_api(backend=FakeBackend())  # seeds personas for the helper...
    try:
        api.backend = None
        for p in list(api.c.store.personas.list()):  # ...then they vanish
            api.c.store._personas.pop(p["id"])
        api.c.personas.invalidate()
        api.add_user("ana@example.com", "mmp-planner", "Ana")
        r = api.login("ana@example.com")
        assert r.status_code == 503 and "unavailable" in r.json()["detail"].lower()
        assert api.c.personas.available is False
    finally:
        set_container(None)


def test_startup_without_personas_does_not_seed_and_does_not_crash():
    c = build_container(AuthSettings(auth_mode="local", secret="s" * 40, app_store="bigquery"), clock=FakeClock(),
                        channel=RecordingChannel(), backend=FakeBackend())  # check_personas on: it must not raise or seed
    assert c.store.personas.count() == 0 and c.personas.available is False and "import-personas" in c.personas.unavailable_reason


def test_a_user_whose_persona_was_removed_gets_403(world):
    ana = client_for(world, "ana@example.com")
    other = other_process(world)
    other.b.delete("personas", [("id", "=", "mmp-planner")])
    world.c.refresher.tick()
    world.c.personas.invalidate()
    assert get(ana, "context").status_code == 403


def test_import_personas_upserts_into_bigquery(world):
    from app import persona_config
    items = persona_config.load_yaml(persona_config.SEED_FILE)
    items[0]["scope_label"] = "Edited in the import"
    world.c.personas.import_items(items)
    assert any(json_row["body"].find("Edited in the import") >= 0 for json_row in world.backend.table("personas"))
    assert len(world.backend.table("personas")) == len(items)
