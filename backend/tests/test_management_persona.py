"""A management session sees every department and cannot edit anything."""

import pytest

from tests.test_department_dashboards import DEPTS, api, session  # noqa: F401  (fixture)
from tests.test_planning_api import client_for, get, patch


@pytest.fixture
def boss(api):
    api.add_user("boss@viecl.com", "management", "Anita Rao")  # no personal scope, like a directory management user
    return client_for(api, "boss@viecl.com", as_="management", source="bigquery")


def test_management_sees_every_department_in_the_context(boss):
    ctx = get(boss, "context").json()
    assert {d["id"] for d in ctx["divisions"]} == set(DEPTS)
    assert {c["name"] for c in ctx["customers"]} == {f"Customer {d}" for d in DEPTS}


def test_management_sees_every_departments_lines(boss):
    items = get(boss, "lines", pageSize=25).json()["items"]
    assert {i["customerName"] for i in items} == {f"Customer {d}" for d in DEPTS}


def test_management_cannot_edit_a_line(boss, api):
    item = get(boss, "lines", pageSize=25).json()["items"][0]
    before = item["plannedWeek"] if "plannedWeek" in item else None
    r = patch(boss, item["lineId"], expectedVersion=0, plannedFy=2026, plannedWeek=50)
    assert r.status_code == 403
    again = next(i for i in get(boss, "lines", pageSize=25).json()["items"] if i["lineId"] == item["lineId"])
    assert (again.get("plannedWeek") if "plannedWeek" in again else None) == before


def test_management_persona_has_no_edit_capability(boss):
    caps = get(boss, "context").json()["capabilities"]
    assert "plan-edit" not in caps and "delay-edit" not in caps and "all-departments" in caps
