"""Management > Users & Departments (change management-layout-v2-and-user-admin). A fake member table: BigQuery is never
reached, and no email is sent."""

from datetime import datetime, timezone

import pytest

from app.auth.container import set_container
from app.directory.models import MemberRow
from app.directory.sync import DirectorySyncer
from app.planning.config import get as planning_config
from tests.api_helpers import HEADERS, PASSWORD, make_api
from tests.test_planning_api import client_for
from tests.test_directory import FakeRepo

PATH = "/api/management/members"
T0 = datetime(2026, 11, 1, 9, 0, tzinfo=timezone.utc)


def mrow(email, dept, name="Pat Planner", role="planner", active=True):
    return MemberRow(email, name, dept, role, active, T0, "seed")


@pytest.fixture
def world():
    """A management user who is in the table (and so can be edited by the sync) and a fake member table."""
    api = make_api()
    repo = FakeRepo([mrow("boss@example.com", "ALL", "Bo Boss", "management"),
                     mrow("pat@example.com", "MMP"), mrow("pat@example.com", "IGS")])
    api.c.directory_repo = repo
    api.c.directory_syncer = DirectorySyncer(repo, api.c, planning_config().division_ids())
    api.add_user("boss@example.com", "management", "Bo Boss", source="directory", directory_departments=[])
    api.add_user("ana@example.com", "mmp-planner", "Ana Planner")
    api.add_user("outside@example.com", "mmp-planner", "Out Side")  # created by hand: the sync does not manage it
    repo.set(mrow("outside@example.com", "MMP", "Out Side"))
    api.c.directory_syncer.run_now()  # creates pat from the table
    api.repo = repo
    yield api
    set_container(None)


@pytest.fixture
def boss(world):
    return client_for(world, "boss@example.com", "management")


def members(client):
    return {m["email"]: m for m in client.get(PATH).json()["members"]}


def patch(client, email, **body):
    return client.patch(f"{PATH}/{email}", json=body, headers=HEADERS)


def post(client, **body):
    return client.post(PATH, json=body, headers=HEADERS)


# ----------------------------------------------------------------------------------------------------- who may use it
def test_only_management_with_the_capability_may_use_it(world, boss):
    assert world.client.get(PATH).status_code == 401  # nobody signed in
    ana = client_for(world, "ana@example.com")
    assert ana.get(PATH).status_code == 403
    assert post(ana, email="x@example.com", name="X", departments=["MMP"]).status_code == 403
    assert patch(ana, "pat@example.com", expectedVersion="").status_code == 403
    assert boss.get(PATH).status_code == 200


def test_management_persona_has_the_capability(boss):
    assert "manage-members" in boss.get("/api/planning/context").json()["capabilities"]


# ----------------------------------------------------------------------------------------------------------- reading
def test_list_reads_the_table_every_time_and_groups_by_email(world, boss):
    before = world.repo.query_count
    data = boss.get(PATH).json()
    assert world.repo.query_count == before + 1
    pat = {m["email"]: m for m in data["members"]}["pat@example.com"]
    assert pat["role"] == "planner" and pat["active"] and pat["activeDepartments"] == ["MMP", "IGS"]  # planning.yaml order
    assert pat["updatedBy"] == "seed" and pat["version"] and pat["managedOutside"] is False
    world.repo.set(mrow("new@example.com", "FAB", "Newcomer"))  # changed behind the app's back: seen at once
    assert "new@example.com" in members(boss) and world.repo.query_count == before + 2
    assert {d["id"] for d in data["departments"]} == set(planning_config().division_ids())
    assert data["roles"] == ["planner", "admin", "management"] and data["syncEnabled"] is True
    assert {m["email"] for m in data["members"] if m["isYou"]} == {"boss@example.com"}


def test_users_outside_the_directory_are_marked_and_read_only(world, boss):
    m = members(boss)
    assert m["outside@example.com"]["managedOutside"] is True and m["pat@example.com"]["managedOutside"] is False
    r = patch(boss, "outside@example.com", expectedVersion=m["outside@example.com"]["version"], departments=["IGS"])
    assert r.status_code == 409 and "outside the directory" in r.json()["detail"]["message"]
    assert not world.repo.writes or all(w[0].email != "outside@example.com" for w in world.repo.writes)


def test_table_failure_is_a_clear_502(world, boss):
    world.repo.fail = ConnectionError("secret-token-xyz unreachable")
    r = boss.get(PATH)
    assert r.status_code == 502 and "secret-token" not in r.text


def test_not_configured_is_503(world, boss):
    world.c.directory_repo = None
    assert boss.get(PATH).status_code == 503


# ------------------------------------------------------------------------------------------------------------- adding
def test_add_writes_one_row_per_department_and_the_sync_creates_the_user(world, boss):
    r = post(boss, email=" New.Person@Example.com ", name="New  Person", departments=["FAB", "TRD"], role="planner")
    assert r.status_code == 201, r.text
    written = world.repo.writes[-1]
    assert [(w.email, w.department, w.role, w.active, w.updated_by) for w in written] == [
        ("new.person@example.com", "FAB", "planner", True, "boss@example.com"),
        ("new.person@example.com", "TRD", "planner", True, "boss@example.com")]
    assert {w.display_name for w in written} == {"New Person"}
    user = world.c.store.users.get_by_email("new.person@example.com")
    assert user.persona_id == "department-planner" and user.scope == {"divisions": ["FAB", "TRD"]}
    assert user.source == "directory" and user.password_hash is None
    assert r.json()["applied"]["created"] == 1 and r.json()["member"]["activeDepartments"] == ["FAB", "TRD"]


def test_add_a_management_user_without_a_department(world, boss):
    assert post(boss, email="ceo@example.com", name="The CEO", role="management").status_code == 201
    assert [(w.department, w.role) for w in world.repo.writes[-1]] == [("ALL", "management")]
    user = world.c.store.users.get_by_email("ceo@example.com")
    assert user.persona_id == "management" and user.scope is None


@pytest.mark.parametrize("body, status, field", [
    ({"email": "pat@example.com", "name": "Pat", "departments": ["MMP"]}, 409, "email"),
    ({"email": "PAT@example.com", "name": "Pat", "departments": ["MMP"]}, 409, "email"),
    ({"email": "z@example.com", "name": "Z", "departments": ["NOPE"]}, 422, "departments"),
    ({"email": "z@example.com", "name": "Z", "departments": []}, 422, "departments"),
    ({"email": "not-an-email", "name": "Z", "departments": ["MMP"]}, 422, "email"),
    ({"email": "z@example.com", "name": "  ", "departments": ["MMP"]}, 422, "name"),
    ({"email": "z@example.com", "name": "Z", "departments": ["MMP"], "role": "owner"}, 422, "role"),
])
def test_add_refusals_name_the_field_and_write_nothing(world, boss, body, status, field):
    writes = len(world.repo.writes)
    r = post(boss, **body)
    assert r.status_code == status and r.json()["detail"]["field"] == field
    assert len(world.repo.writes) == writes


# ----------------------------------------------------------------------------------------------------------- changing
def test_moving_a_department_deactivates_the_old_row_and_updates_the_scope(world, boss):
    pat = members(boss)["pat@example.com"]
    assert world.c.store.users.get_by_email("pat@example.com").scope == {"divisions": ["MMP", "IGS"]}
    r = patch(boss, "pat@example.com", expectedVersion=pat["version"], departments=["MMP", "FAB"])
    assert r.status_code == 200, r.text
    rows = {w.department: w for w in world.repo.writes[-1]}
    assert rows["IGS"].active is False and rows["FAB"].active is True and "MMP" not in rows  # MMP did not change
    table = {(r.email, r.department): r for r in world.repo.rows()}
    assert table[("pat@example.com", "IGS")].active is False and table[("pat@example.com", "FAB")].active is True
    assert all(w.updated_by == "boss@example.com" for w in world.repo.writes[-1])
    user = world.c.store.users.get_by_email("pat@example.com")
    assert user.scope == {"divisions": ["MMP", "FAB"]} and r.json()["applied"]["updated"] == 1
    assert members(boss)["pat@example.com"]["activeDepartments"] == ["MMP", "FAB"]


def test_name_and_role_go_on_every_row_and_a_role_change_changes_the_persona(world, boss):
    pat = members(boss)["pat@example.com"]
    r = patch(boss, "pat@example.com", expectedVersion=pat["version"], name="Patricia Planner", role="admin")
    assert r.status_code == 200
    assert {(w.display_name, w.role) for w in world.repo.writes[-1]} == {("Patricia Planner", "admin")}
    assert len(world.repo.writes[-1]) == 2
    user = world.c.store.users.get_by_email("pat@example.com")
    assert user.persona_id == "department-admin" and user.display_name == "Patricia Planner"


def test_promoting_to_management_drops_the_department_scope(world, boss):
    pat = members(boss)["pat@example.com"]
    assert patch(boss, "pat@example.com", expectedVersion=pat["version"], role="management").status_code == 200
    user = world.c.store.users.get_by_email("pat@example.com")
    assert user.persona_id == "management" and user.scope is None


def test_deactivating_and_reactivating(world, boss):
    pat = members(boss)["pat@example.com"]
    assert patch(boss, "pat@example.com", expectedVersion=pat["version"], active=False).status_code == 200
    assert all(not w.active for w in world.repo.writes[-1]) and members(boss)["pat@example.com"]["active"] is False
    assert world.c.store.users.get_by_email("pat@example.com").disabled is True
    again = members(boss)["pat@example.com"]
    r = patch(boss, "pat@example.com", expectedVersion=again["version"], active=True, departments=["MMP"])
    assert r.status_code == 200 and members(boss)["pat@example.com"]["activeDepartments"] == ["MMP"]
    assert world.c.store.users.get_by_email("pat@example.com").disabled is False
    no_dept = members(boss)["pat@example.com"]
    assert patch(boss, "pat@example.com", expectedVersion=no_dept["version"], active=False).status_code == 200
    back = members(boss)["pat@example.com"]
    assert patch(boss, "pat@example.com", expectedVersion=back["version"], active=True).status_code == 422  # needs a department


def test_a_stale_version_is_409_with_the_current_values(world, boss):
    pat = members(boss)["pat@example.com"]
    other = [MemberRow("pat@example.com", "Pat Planner", "FAB", "planner", True, datetime(2026, 11, 2, tzinfo=timezone.utc), "someone")]
    world.repo.upsert(other)  # someone else saves first
    writes = len(world.repo.writes)
    r = patch(boss, "pat@example.com", expectedVersion=pat["version"], departments=["IGS"])
    assert r.status_code == 409
    detail = r.json()["detail"]
    assert "changed by someone else" in detail["message"] and "FAB" in detail["current"]["activeDepartments"]
    assert detail["current"]["version"] != pat["version"]
    assert len(world.repo.writes) == writes  # nothing was written


def test_unknown_user_is_404_and_no_change_writes_nothing(world, boss):
    assert patch(boss, "nobody@example.com", expectedVersion="").status_code == 404
    pat = members(boss)["pat@example.com"]
    writes = len(world.repo.writes)
    r = patch(boss, "pat@example.com", expectedVersion=pat["version"], name="Pat Planner")
    assert r.status_code == 200 and r.json()["note"] == "Nothing changed." and len(world.repo.writes) == writes


def test_nobody_can_lock_themselves_out(world, boss):
    me = members(boss)["boss@example.com"]
    r = patch(boss, "boss@example.com", expectedVersion=me["version"], role="planner", departments=["MMP"])
    assert r.status_code == 422 and r.json()["detail"]["field"] == "role"
    r = patch(boss, "boss@example.com", expectedVersion=me["version"], active=False)
    assert r.status_code == 422 and r.json()["detail"]["field"] == "active"
    assert patch(boss, "boss@example.com", expectedVersion=me["version"], name="Bo B. Boss").status_code == 200


# ---------------------------------------------------------------------------------------------- audit, sync, secrets
def test_every_write_is_audited_with_before_and_after(world, boss):
    pat = members(boss)["pat@example.com"]
    patch(boss, "pat@example.com", expectedVersion=pat["version"], departments=["MMP"])
    events = [e for e in world.c.store.audit.list(200) if e.event == "member.change"]
    assert len(events) == 1
    d = events[0].detail
    assert d["before"]["departments"] == ["MMP", "IGS"]
    assert d["after"]["departments"] == ["MMP"] and events[0].user_id == "boss"
    assert "pat@example.com" not in str(events[0].detail) and events[0].identifier_hash  # hashed, not stored


def test_when_the_sync_is_off_the_write_succeeds_and_says_so(world, boss):
    world.c.directory_syncer = None
    r = post(boss, email="late@example.com", name="Late", departments=["MMP"])
    assert r.status_code == 201 and r.json()["applied"] is None and "next sync" in r.json()["note"]
    assert world.c.store.users.get_by_email("late@example.com") is None
    assert boss.get(PATH).json()["syncEnabled"] is False


def test_no_password_or_secret_is_written_or_returned(world, boss):
    post(boss, email="safe@example.com", name="Safe", departments=["MMP"])
    row = world.repo.writes[-1][0]
    assert set(vars(row)) == {"email", "display_name", "department", "role", "active", "updated_at", "updated_by"}
    text = boss.get(PATH).text.lower()
    assert "password" not in text and "hash" not in text and PASSWORD not in text


# ------------------------------------------------------------------------------------ Remove user (client, 7 Dec 2026)
def delete(client, email, version):
    return client.delete(f"{PATH}/{email}", params={"expectedVersion": version}, headers=HEADERS)


def test_remove_deletes_the_rows_disables_the_login_and_is_audited(world, boss):
    pat = members(boss)["pat@example.com"]
    r = delete(boss, "pat@example.com", pat["version"])
    assert r.status_code == 200 and r.json()["removed"] == "pat@example.com" and r.json()["applied"]["disabled"] == 1
    assert world.repo.writes[-1] == ("delete", "pat@example.com")
    assert "pat@example.com" not in members(boss)
    assert world.c.store.users.get_by_email("pat@example.com").disabled is True  # signed out, cannot log in
    ev = [e for e in world.c.store.audit.list(200) if e.event == "member.remove"]
    assert len(ev) == 1 and ev[0].detail["before"]["departments"] == ["MMP", "IGS"] and ev[0].detail["after"] is None
    # can be added again later; the sync switches the same login back on
    assert post(boss, email="pat@example.com", name="Pat Planner", departments=["FAB"]).status_code == 201
    assert world.c.store.users.get_by_email("pat@example.com").disabled is False


def test_remove_refusals_write_nothing(world, boss):
    m = members(boss)
    writes = len(world.repo.writes)
    assert delete(boss, "boss@example.com", m["boss@example.com"]["version"]).status_code == 422  # never yourself
    assert delete(boss, "outside@example.com", m["outside@example.com"]["version"]).status_code == 409  # managed outside
    assert delete(boss, "pat@example.com", "stale").status_code == 409
    assert delete(boss, "nobody@example.com", "").status_code == 404
    assert len(world.repo.writes) == writes


def test_only_management_may_remove(world, boss):
    ana = client_for(world, "ana@example.com")
    assert delete(ana, "pat@example.com", members(boss)["pat@example.com"]["version"]).status_code == 403


def test_the_bigquery_delete_is_parameterised_and_capped():
    from types import SimpleNamespace as NS
    from app.directory.repository import BigQueryDirectory
    seen = []

    class Client:
        def query(self, sql, job_config=None, location=None):
            seen.append((sql, job_config, location))
            return NS(result=lambda: [])
    settings = NS(table_id="p.d.members", max_bytes=10 * 1024**2, location="asia-south1")
    BigQueryDirectory(Client(), settings).delete("x'; DROP TABLE t; --@example.com")
    sql, cfg, loc = seen[0]
    assert sql == "DELETE FROM `p.d.members` WHERE email = @email" and loc == "asia-south1"
    assert cfg.maximum_bytes_billed == 10 * 1024**2 and cfg.query_parameters[0].value == "x'; DROP TABLE t; --@example.com"
