"""Directory role `management`: every department, no personal scope; role precedence; planners still need a department."""

from datetime import datetime, timezone

from app.directory.models import MemberRow, group_by_email, problem
from app.directory.sync import apply_sync, plan_sync, persona_for_role
from tests.test_directory import DEPTS, FakeRepo, c, row, syncer  # noqa: F401  (fixtures)


def users_by_email(c):
    return {u.email: u for u in c.store.users.list()}


def test_management_row_may_have_a_blank_department_or_all():
    for dept in ("", "ALL", "all", "  "):
        assert problem(row("ceo@x.com", dept, role="management").normalised(), DEPTS) is None


def test_management_row_may_also_name_a_known_department_but_not_a_bogus_one():
    assert problem(row("ceo@x.com", "MMP", role="management").normalised(), DEPTS) is None
    assert problem(row("ceo@x.com", "ZZZ", role="management").normalised(), DEPTS) == "unknown department"


def test_planner_and_admin_rows_still_need_a_department():
    assert problem(row("a@b.co", "", role="planner").normalised(), DEPTS) == "unknown department"
    assert problem(row("a@b.co", "ALL", role="admin").normalised(), DEPTS) == "unknown department"


def test_role_precedence_management_over_admin_over_planner():
    members, skipped = group_by_email([row("a@b.co", "MMP"), row("a@b.co", "DAC", role="admin"),
                                       row("a@b.co", "", role="management")], DEPTS)
    assert not skipped and members["a@b.co"].role == "management"
    members, _ = group_by_email([row("a@b.co", "MMP"), row("a@b.co", "DAC", role="admin")], DEPTS)
    assert members["a@b.co"].role == "admin"


def test_blank_department_is_not_counted_as_a_department():
    members, _ = group_by_email([row("a@b.co", "", role="management")], DEPTS)
    assert members["a@b.co"].departments == ()


def test_persona_for_role():
    assert persona_for_role("management") == "management"
    assert persona_for_role("admin") == "department-admin" and persona_for_role("planner") == "department-planner"


def test_sync_creates_management_user_with_no_scope(c):
    rows = [row("ceo@x.com", "", "The CEO", role="management")]
    result = apply_sync(plan_sync(rows, c.store.users.list(), DEPTS), c)
    user = users_by_email(c)["ceo@x.com"]
    assert result.created == 1 and user.persona_id == "management" and user.scope is None
    assert user.source == "directory" and user.directory_departments == []
    assert plan_sync(rows, c.store.users.list(), DEPTS) == []  # nothing to do on the next run


def test_promoting_a_planner_removes_the_department_scope_and_demoting_restores_it(c):
    planner = [row("p@x.com", "MMP", "Pat")]
    apply_sync(plan_sync(planner, c.store.users.list(), DEPTS), c)
    assert users_by_email(c)["p@x.com"].scope == {"divisions": ["MMP"]}

    promoted = planner + [row("p@x.com", "", "Pat", role="management")]
    apply_sync(plan_sync(promoted, c.store.users.list(), DEPTS), c)
    user = users_by_email(c)["p@x.com"]
    assert user.persona_id == "management" and user.scope is None

    apply_sync(plan_sync(planner, c.store.users.list(), DEPTS), c)
    user = users_by_email(c)["p@x.com"]
    assert user.persona_id == "department-planner" and user.scope == {"divisions": ["MMP"]}


def test_management_user_with_no_departments_is_not_reenabled_after_an_admin_disables_them(c):
    rows = [row("ceo@x.com", "", "The CEO", role="management")]
    apply_sync(plan_sync(rows, c.store.users.list(), DEPTS), c)
    user = users_by_email(c)["ceo@x.com"]
    user.disabled = True  # disabled by an administrator: directory_departments stays []
    c.store.users.update(user)
    assert not [a for a in plan_sync(rows, c.store.users.list(), DEPTS) if a.kind == "enable"]


def test_syncer_creates_management_login_from_the_table(c):
    repo = FakeRepo([row("ceo@x.com", "ALL", "The CEO", role="management")])
    syncer(c, repo).run_once(force=True)
    assert users_by_email(c)["ceo@x.com"].persona_id == "management"
