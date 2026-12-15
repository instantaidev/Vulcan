"""The value / quantity efficiency in the planning APIs, beside the old figure (efficiency-by-value-and-qty, task 5.1)."""

import pytest

from app import config
from app.auth.container import set_container
from app.planning import lines as plan_lines
from tests.api_helpers import make_api
from tests.test_planning_api import client_for, get



@pytest.fixture(autouse=True)
def _old_efficiency_rule(monkeypatch):
    """These tests cover the rules before 2 Dec 2026 (still selectable with EFFICIENCY_RULE=v2)."""
    from app import config
    monkeypatch.setattr(config, "EFFICIENCY_RULE", "v2")

@pytest.fixture
def api():
    plan_lines.forget_seeding()
    a = make_api()
    a.add_user("ana@example.com", "mmp-planner", "Ana Planner")
    a.add_user("boss@example.com", "management", "Bo Boss")
    yield a
    set_container(None)
    plan_lines.forget_seeding()


def test_opening_card_carries_both_figures_and_the_mode(api, monkeypatch):
    ana = client_for(api, "ana@example.com")
    card = get(ana, "opening").json()["cards"]["efficiency"]
    assert card["mode"] == "lines" and "value" in card and {"efficiencyValue", "efficiencyQty"} <= set(card)
    monkeypatch.setattr(config, "EFFICIENCY_V2_EMPLOYEE", True)
    assert get(ana, "opening").json()["cards"]["efficiency"]["mode"] == "v2"


def test_monthly_list_and_quarters_carry_both_figures(api):
    boss = client_for(api, "boss@example.com", "management")
    data = get(boss, "opening").json()
    frozen = [e for e in data["efficiency"] if e["frozen"]]
    assert frozen and all(e["efficiencyValue"] is not None and e["efficiencyQty"] is not None for e in frozen)
    assert all(e["efficiencyValue"] is None for e in data["efficiency"] if not e["frozen"])
    assert data["efficiencyMode"] == "lines"
    quarters = get(boss, "overview").json()["quarters"]
    assert all("efficiencyValue" in q and "efficiencyQty" in q for q in quarters)


def test_management_efficiency_switches_to_value_and_quantity(api, monkeypatch):
    boss = client_for(api, "boss@example.com", "management")
    e = get(boss, "frozen-plan").json()["efficiency"]
    assert e["rule"] == "status" and "efficiencyQty" not in e["total"]
    monkeypatch.setattr(config, "EFFICIENCY_V2_MANAGEMENT", True)
    e = get(boss, "frozen-plan").json()["efficiency"]
    assert e["rule"] == "v2" and "ZFD" in e["basis"]
    for r in [*e["rows"], e["total"]]:
        assert {"plannedQty", "actualQty", "efficiencyQty", "efficiencyValue"} <= set(r)
    t = e["total"]
    assert t["efficiencyValue"] == round(t["actualValue"] / t["plannedValue"] * 100, 1)
    assert boss.get("/api/planning/frozen-plan", params={"format": "xlsx"}).status_code == 200


def test_table_export_holds_exactly_the_rows_sent(api):
    import io
    from openpyxl import load_workbook
    boss = client_for(api, "boss@example.com", "management")
    from tests.test_planning_api import HEADERS
    r = boss.post("/api/planning/table-xlsx", headers=HEADERS,
                  json={"title": "Frozen Orders – Dec 26", "columns": ["SO", "Customer", "Value"],
                        "rows": [["13022", "Metso India", 1.0], ["13703", "=HYPERLINK(1)", 5]]})
    assert r.status_code == 200
    ws = load_workbook(io.BytesIO(r.content)).active
    assert [c.value for c in ws[1]] == ["SO", "Customer", "Value"] and ws.max_row == 3
    assert not str(ws["B3"].value).startswith("=")  # formula guard
    too_big = {"title": "x", "columns": ["a"] * 41, "rows": []}
    assert boss.post("/api/planning/table-xlsx", headers=HEADERS, json=too_big).status_code == 422


def test_management_can_show_quantity_only(api, monkeypatch):
    boss = client_for(api, "boss@example.com", "management")
    monkeypatch.setattr(config, "EFFICIENCY_V2_MANAGEMENT", True)
    monkeypatch.setattr(config, "EFFICIENCY_MANAGEMENT_SHOW", "qty")
    e = get(boss, "frozen-plan").json()["efficiency"]
    assert e["show"] == "qty" and "unit price" not in e["basis"]
