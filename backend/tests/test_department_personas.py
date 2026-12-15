import copy

import pytest
from fastapi.testclient import TestClient

from app import live
from app import persona_config as pc
from app import personas_catalog as catalog
from app.auth.container import build_container, set_container
from app.auth.settings import AuthSettings
from app.personas import PERSONAS
from main import app

PLANNING_VIEWS = ["plan-overview", "sales-plan", "reports", "delays", "customer-delays"]
SHEET_VIEWS = ["opening-sheet", "sales-plan", "delays"]  # the three sheets of the spreadsheet


def planner(**kw):
    base = {"id": "fab-planner", "role": "FAB Planner", "description": "d", "audience": "employee",
            "views": SHEET_VIEWS, "query_tool": "query_sales_plan",
            "default_scope": {"divisions": ["GEARS"]}, "scope_label": "Gears", "assistant_text": "x",
            "capabilities": ["plan-edit", "delay-edit", "email-reports"]}
    base.update(kw)
    return base


def test_catalog_entries():
    assert catalog.VIEWS["plan-overview"].path == "/planning/sales-overview"
    assert catalog.VIEWS["opening-sheet"].path == "/planning/sales-summary" and catalog.VIEWS["opening-sheet"].label == "Sales Summary"
    assert [catalog.VIEWS[v].label for v in SHEET_VIEWS] == ["Sales Summary", "Planning Week update", "Delay"]
    assert all(catalog.VIEWS[v].group is None for v in SHEET_VIEWS)  # three plain sidebar items, no accordion
    assert not any(v.status == "coming-soon" for v in catalog.VIEWS.values())
    assert "overview" not in catalog.VIEWS and "non-conformity" not in catalog.VIEWS
    assert catalog.QUERY_TOOLS["query_sales_plan"] == "sales-plan" and "divisions" in catalog.SCOPE_KEYS
    assert catalog.CAPABILITIES == ("plan-edit", "delay-edit", "email-reports", "all-departments", "manage-members")
    assert all(v.icon for v in catalog.VIEWS.values())


def test_valid_department_persona():
    assert pc.validate(planner()) == []
    cfg = pc.parse(planner())
    assert cfg.capabilities == ("plan-edit", "delay-edit", "email-reports") and cfg.default_scope == {"divisions": ["GEARS"]}
    assert pc.parse(planner()).to_dict()["capabilities"] == ["plan-edit", "delay-edit", "email-reports"]


@pytest.mark.parametrize("change,fragment", [
    ({"capabilities": ["plan-delete"]}, "unknown capability 'plan-delete'. Valid: plan-edit, delay-edit, email-reports, all-departments"),
    ({"default_scope": {"divisions": ["NOPE"]}}, "unknown division 'NOPE'"),
    ({"default_scope": {"divisions": "MMP"}}, "non-empty list"),
    ({"query_tool": "query_orders"}, "uses the 'sales-plan' data but tool 'query_orders' serves 'orders'"),
    ({"capabilities": "plan-edit"}, "capabilities must be a list"),
])
def test_validation_failures(change, fragment):
    errors = pc.validate(planner(**change))
    assert any(fragment in e for e in errors), errors


def test_division_error_lists_the_valid_ones():
    (error,) = pc.validate(planner(default_scope={"divisions": ["NOPE"]}))
    assert "MMP" in error and "GEARS" in error


def test_seeded_department_personas():
    mmp, gears, head = PERSONAS["mmp-planner"], PERSONAS["gears-planner"], PERSONAS["department-admin"]
    assert (mmp.audience, mmp.scope, mmp.capabilities) == ("employee", {"divisions": ["MMP"]}, ("plan-edit", "delay-edit", "email-reports"))
    assert (gears.audience, gears.scope) == ("employee", {"divisions": ["GEARS"]})
    assert (head.audience, head.scope, head.capabilities, head.scope_label, head.role) == (
        "management", {}, ("all-departments", "email-reports"), "All departments", "Admin")
    for p in (mmp, gears):
        assert [v.id for v in p.views] == SHEET_VIEWS + ["settings"] and p.home == "/planning/sales-summary"  # Settings: 4th page
    # the admin (management design) has no Sales Summary since 10 Dec 2026: the old management page is removed
    assert [v.id for v in head.views] == ["sales-plan", "delays"] and head.home == "/planning/sales-plan"
    for p in (mmp, gears, head):
        assert p.query_tool == "query_sales_plan" and p.entities == ["sales-plan"]
        assert [v.id for v in p.active_views] == [v.id for v in p.views]
    assert "all-departments" not in mmp.capabilities and "all-departments" not in gears.capabilities


def test_existing_personas_have_no_capabilities_and_keep_their_views():
    for pid in ("sales-manager", "finance-controller", "production-manager"):
        assert PERSONAS[pid].capabilities == () and all(v.status == "active" for v in PERSONAS[pid].views)
    assert [v.id for v in PERSONAS["finance-controller"].views] == ["revenue-overview", "billing-documents"]


def test_profile_carries_group_icon_status_and_capabilities():
    profile = PERSONAS["mmp-planner"].profile()
    assert profile["capabilities"] == ["plan-edit", "delay-edit", "email-reports"]
    by_id = {v["id"]: v for v in profile["views"]}
    assert by_id["delays"] == {"id": "delays", "label": "Delay", "path": "/planning/delays", "entity": "sales-plan",
                               "kind": "dashboard", "group": None, "icon": "alert", "status": "active"}
    assert profile["entities"] == ["sales-plan"]
    assert PERSONAS["sales-manager"].profile()["views"][0]["group"] == "Sales"


def test_assistant_tools_for_planning_personas():
    names = {d["name"] for d in live.tool_declarations(PERSONAS["mmp-planner"])}
    assert "query_sales_plan" in names and "query_orders" not in names
    nav = next(d for d in live.tool_declarations(PERSONAS["mmp-planner"]) if d["name"] == "navigate_to")
    assert nav["parameters_json_schema"]["properties"]["view"]["enum"] == SHEET_VIEWS + ["settings"]
    kpi = next(d for d in live.tool_declarations(PERSONAS["mmp-planner"]) if d["name"] == "get_kpi")
    assert {"lineCount", "totalValue", "overdueLines", "openDelays"} <= set(kpi["parameters_json_schema"]["properties"]["name"]["enum"])
    apply_filter = next(d for d in live.tool_declarations(PERSONAS["mmp-planner"]) if d["name"] == "apply_filter")
    assert "plannedMonth" in apply_filter["parameters_json_schema"]["properties"]["field"]["enum"]
    rec = next(d for d in live.tool_declarations(PERSONAS["mmp-planner"]) if d["name"] == "open_record")
    assert rec["parameters_json_schema"]["properties"]["type"]["enum"] == ["plan-line"]
    text = live.system_instruction(PERSONAS["mmp-planner"])
    assert "Anita Desai" in text and "division MMP" in text and "Non - Conformity" not in text


def test_generic_query_and_kpi_endpoints_work_for_sales_plan_and_scope_by_division():
    c = TestClient(app)
    mmp = {"X-Persona": "mmp-planner"}
    rows = c.post("/api/query/sales-plan", headers=mmp, json={"top": 500}).json()
    assert rows["total"] > 100 and {r["division"] for r in rows["rows"]} == {"MMP"} and rows["poolLimited"] is False
    wide = c.post("/api/query/sales-plan", headers=mmp, json={"filters": [{"field": "division", "op": "eq", "value": "GEARS"}]}).json()
    assert wide["total"] == 0
    head = c.post("/api/query/sales-plan", headers={"X-Persona": "department-admin"}, json={"top": 1}).json()
    assert head["total"] > rows["total"]
    kpi = c.get("/api/kpi?name=totalValue", headers=mmp).json()
    assert kpi["ok"] and kpi["entity"] == "sales-plan" and kpi["value"] > 0
    rec = c.get("/api/records/plan-line/45000982/010/1", headers=mmp)
    assert rec.status_code in (200, 404)  # line ids contain slashes: the route takes the first segment only
    assert c.post("/api/query/sales-plan", headers={"X-Persona": "finance-controller"}, json={}).status_code == 403
    assert c.get("/api/dashboard", headers=mmp).status_code == 400  # planning pages have their own endpoints


def test_adding_a_department_through_the_admin_api_needs_no_code():
    from tests.api_helpers import make_api, PASSWORD
    api = make_api()
    try:
        api.add_user("admin@example.com", "sales-manager", "Ada", is_admin=True)
        api.add_user("fab@example.com", "department-admin", "Fay Planner")
        api.login("admin@example.com")
        c = api.c
        base = c.store.personas.get("mmp-planner")
        c.personas.save({**base, "id": "fab-planner", "role": "FAB Planner", "default_scope": {"divisions": ["GEARS"]}, "scope_label": "Gears"})
        u = c.store.users.get_by_email("fab@example.com")
        u.persona_id = "fab-planner"
        c.store.users.update(u)
        api.client.cookies.clear()
        body = api.login("fab@example.com", as_="employee").json()
        assert body["role"] == "FAB Planner" and body["scopeLabel"] == "Gears"
        rows = api.post("/api/query/sales-plan", {"top": 500}).json()
        assert rows["total"] > 0 and {r["division"] for r in rows["rows"]} == {"GEARS"}
    finally:
        set_container(None)


def test_user_scope_override_on_sales_head():
    from tests.api_helpers import make_api
    api = make_api()
    try:
        api.add_user("head@example.com", "department-admin", "Head Person", scope={"divisions": ["MMP", "GEARS"]})
        body = api.login("head@example.com", as_="management").json()
        assert body["scopeLabel"] == "MMP · GEARS"
        rows = api.post("/api/query/sales-plan", {"top": 500}).json()
        assert {r["division"] for r in rows["rows"]} == {"MMP", "GEARS"}
    finally:
        set_container(None)


def test_settings_view_is_in_the_catalog_and_only_employee_and_management_personas_list_it():
    from app.personas_catalog import VIEWS
    v = VIEWS["settings"]
    assert (v.path, v.kind, v.label) == ("/settings", "page", "Settings")
    for pid, persona in PERSONAS.items():
        assert ("settings" in [x.id for x in persona.views]) == ((persona.audience == "employee" and pid.endswith("-planner")) or pid == "management"), pid


def test_a_planner_with_no_departments_sees_nothing_on_query_and_kpi():
    """SEC-002 (9 Dec 2026): an empty department list means no data, never all data, on the generic endpoints too."""
    c = TestClient(app)
    nobody = {"X-Persona": "department-planner"}  # requires_user_scope and no departments: scope {"divisions": []}
    rows = c.post("/api/query/sales-plan", headers=nobody, json={"top": 500}).json()
    assert rows["ok"] and rows["total"] == 0 and rows["rows"] == []
    kpi = c.get("/api/kpi?name=totalValue", headers=nobody).json()
    assert kpi["ok"] and not kpi["value"]
    # management and admin carry no department key: still everything
    head = c.post("/api/query/sales-plan", headers={"X-Persona": "department-admin"}, json={"top": 1}).json()
    assert head["total"] > 100


def test_no_scope_access_rules():
    from types import SimpleNamespace as NS
    from app.data import no_scope_access
    src = NS(DIVISION_FIELD="division", PLANT_FIELD=None)
    p = lambda scope: NS(scope=scope)
    assert no_scope_access(p({"divisions": []}), src) is True
    assert no_scope_access(p({"divisions": ["MMP"]}), src) is False
    assert no_scope_access(p({}), src) is False  # no key: not limited
    assert no_scope_access(p({"plants": []}), src) is False  # this source has no plant field
    assert no_scope_access(p({"plants": []}), NS(DIVISION_FIELD=None, PLANT_FIELD="plant")) is True


def test_a_planner_with_no_departments_cannot_load_a_single_record():
    """SEC-002: /api/records and the assistant's get_record tool load one record through data.load_rows with a key
    filter; for a planner with no departments that finds nothing, even for a line that exists."""
    from app import data
    from app.personas import effective_persona
    c = TestClient(app)
    line_id = c.post("/api/query/sales-plan", headers={"X-Persona": "department-admin"}, json={"top": 1}).json()["rows"][0]["lineId"]
    key = [{"field": "lineId", "op": "eq", "value": line_id}]
    nobody = effective_persona(PERSONAS["department-planner"], "Nobody", None)  # scope {"divisions": []}
    assert data.load_rows(nobody, "sales-plan", key)[0] == []
    assert data.load_rows(PERSONAS["department-admin"], "sales-plan", key)[0][0]["lineId"] == line_id
