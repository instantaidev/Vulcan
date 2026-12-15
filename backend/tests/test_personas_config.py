"""Catalog, config validation, registry, effective persona. The SNAPSHOT is what personas.py hard-coded before
the move to data; the seeded personas must be identical."""

import copy

import pytest

from app import persona_config as pc
from app import personas_catalog as catalog
from app.auth.adapters.sqlite_store import SqliteStore
from app.personas import PersonaRegistry, PersonaStartupError, effective_persona, initials_of

SNAPSHOT = {
    "sales-manager": dict(
        name="Maya Chen", role="Sales Manager", initials="MC", query_tool="query_orders", scope={}, scope_label="All data",
        views=[("sales-overview", "Sales Overview", "/sales/overview", "orders", "dashboard"),
               ("orders", "Orders", "/sales/orders", "orders", "table"),
               ("customers", "Customers", "/sales/customers", "orders", "dashboard")],
        assistant_text="You help Maya Chen, a Sales Manager, who oversees sales orders for all sales organizations."),
    "finance-controller": dict(
        name="Daniel Ortiz", role="Finance Controller", initials="DO", query_tool="query_billing", scope={},
        scope_label="All data",
        views=[("revenue-overview", "Revenue Overview", "/finance/revenue", "billing", "dashboard"),
               ("billing-documents", "Billing Documents", "/finance/billing", "billing", "table")],
        assistant_text="You help Daniel Ortiz, a Finance Controller, who tracks billed revenue and billing documents."),
    "production-manager": dict(
        name="Arjun Rao", role="Production Manager", initials="AR", query_tool="query_production_orders",
        scope={"plants": ["1710"]}, scope_label="Plant 1710",
        views=[("production-overview", "Production Overview", "/production/overview", "production-orders", "dashboard"),
               ("production-orders", "Production Orders", "/production/orders", "production-orders", "table")],
        assistant_text="You help Arjun Rao, a Production Manager responsible for plant 1710 only."),
}


@pytest.fixture
def registry():
    store = SqliteStore(":memory:")
    reg = PersonaRegistry(store.personas, monotonic=lambda: 0.0)
    reg.startup_check()
    return reg, store


def test_seed_file_matches_the_previous_hard_coded_personas(registry):
    reg, _ = registry
    personas = reg.all()
    assert list(personas)[:3] == list(SNAPSHOT)  # the three original personas come first and are unchanged
    for pid, want in SNAPSHOT.items():
        p = personas[pid]
        assert (p.name, p.role, p.initials, p.query_tool, p.scope, p.scope_label, p.assistant_text) == \
               (want["name"], want["role"], want["initials"], want["query_tool"], want["scope"], want["scope_label"],
                want["assistant_text"].replace("{name}", want["name"]))
        assert [(v.id, v.label, v.path, v.entity, v.kind) for v in p.views] == want["views"]
        assert p.audience == "management"


def test_every_item_personas_use_exists_in_the_catalog():
    for item in pc.load_seed(pc.DEV_SEED_FILES):
        assert not pc.validate(item)
        assert set(item["views"]) <= set(catalog.VIEWS)
        assert item["query_tool"] in catalog.QUERY_TOOLS
    assert set(catalog.QUERY_TOOLS.values()) == set(catalog.ENTITIES)
    assert set(catalog.KPI_NAMES) == set(catalog.ENTITIES)
    for view in catalog.VIEWS.values():
        assert view.kind in ("dashboard", "table", "page")
        assert view.entity in catalog.ENTITIES or (view.entity is None and view.status == "coming-soon")


def valid() -> dict:
    return copy.deepcopy(next(p for p in pc.load_seed(pc.DEV_SEED_FILES) if p["id"] == "finance-controller"))


@pytest.mark.parametrize("change,fragment", [
    ({"views": ["revenue-overview", "no-such-view"]}, "unknown view 'no-such-view'"),
    ({"views": []}, "at least one view"),
    ({"query_tool": "query_everything"}, "unknown tool 'query_everything'"),
    ({"query_tool": "query_orders"}, "uses the 'billing' data but tool 'query_orders' serves 'orders'"),
    ({"audience": "visitor"}, "audience 'visitor'"),
    ({"id": "Bad Id"}, "id must be"),
    ({"default_scope": {"region": ["x"]}}, "unknown scope key 'region'"),
    ({"default_scope": {"plants": "1710"}}, "non-empty list"),
    ({"surprise": 1}, "unknown field 'surprise'"),
    ({"views": ["revenue-overview", "revenue-overview"]}, "listed twice"),
    ({"role": ""}, "'role' is required"),
])
def test_validation_rejects_with_clear_messages(change, fragment):
    item = {**valid(), **change}
    errors = pc.validate(item)
    assert errors and any(fragment in e for e in errors), errors


def test_unknown_view_message_lists_valid_ids():
    errors = pc.validate({**valid(), "views": ["nope"]})
    assert "revenue-overview" in errors[0]


def test_registry_import_is_all_or_nothing(registry):
    reg, store = registry
    bad = {**valid(), "id": "new-persona", "views": ["nope"]}
    good = {**valid(), "id": "another"}
    with pytest.raises(pc.PersonaConfigError):
        reg.import_items([good, bad])
    assert store.personas.get("another") is None


def test_invalid_stored_persona_is_skipped_and_logged(registry, caplog):
    reg, store = registry
    broken = {**valid(), "id": "broken", "views": ["nope"]}
    store.personas.save(broken)
    reg.invalidate()
    assert set(reg.all()) == set(SNAPSHOT) | {"mmp-planner", "gears-planner", "department-admin", "department-planner", "management"}
    assert "broken" in reg.skipped and "Persona skipped" in caplog.text
    assert reg.audience_of("broken") is None


def test_startup_refuses_when_nothing_is_valid(tmp_path):
    store = SqliteStore(":memory:")
    store.personas.save({**valid(), "views": ["nope"]})
    empty_seed = tmp_path / "p.yaml"  # nothing to add from the seed file either
    empty_seed.write_text("personas: []")
    with pytest.raises(PersonaStartupError, match="No valid personas"):
        PersonaRegistry(store.personas, seed_path=empty_seed).startup_check()


def test_startup_refuses_when_seed_file_is_broken(tmp_path):
    bad = tmp_path / "p.yaml"
    bad.write_text("personas: not-a-list")
    with pytest.raises(PersonaStartupError, match="seed"):
        PersonaRegistry(SqliteStore(":memory:").personas, seed_path=bad).startup_check()


def test_cache_ttl_and_invalidation():
    store = SqliteStore(":memory:")
    now = [0.0]
    reg = PersonaRegistry(store.personas, monotonic=lambda: now[0])
    reg.startup_check()
    first = reg.all()
    store.personas.save({**valid(), "role": "Changed"})  # behind the registry's back
    assert reg.all() is first  # cached
    now[0] = 59
    assert reg.get("finance-controller").role == "Finance Controller"
    now[0] = 61
    assert reg.get("finance-controller").role == "Changed"
    store.personas.save({**valid(), "role": "Again"})
    reg.invalidate()
    assert reg.get("finance-controller").role == "Again"


def test_seeding_happens_only_when_empty(registry):
    reg, store = registry
    store.personas.save({**valid(), "role": "Edited by admin"})
    assert reg.seed_if_empty() is False
    reg.invalidate()
    assert reg.get("finance-controller").role == "Edited by admin"


def test_yaml_export_import_round_trip(registry, tmp_path):
    reg, store = registry
    before = store.personas.list()
    path = tmp_path / "out.yaml"
    path.write_text(pc.dump_yaml(before))
    store2 = SqliteStore(":memory:")
    reg2 = PersonaRegistry(store2.personas, seed_path=path)
    reg2.startup_check()
    assert store2.personas.list() == before


# ---------------------------------------------------------------- effective persona
def test_default_scope_applies_without_personal_scope(registry):
    reg, _ = registry
    p = effective_persona(reg.get("production-manager"), "Priya Nair", None)
    assert p.scope == {"plants": ["1710"]} and p.scope_label == "Plant 1710"
    assert p.name == "Priya Nair" and p.initials == "PN"
    assert p.assistant_text == "You help Priya Nair, a Production Manager responsible for plant 1710 only."


def test_two_production_managers_on_different_plants(registry):
    reg, _ = registry
    base = reg.get("production-manager")
    a = effective_persona(base, "Arjun Rao", {"plants": ["1710"]})
    b = effective_persona(base, "Bela Singh", {"plants": ["1010"]})
    assert a.scope == {"plants": ["1710"]} and b.scope == {"plants": ["1010"]}
    assert b.scope_label == "Plant 1010" and "plant 1010" in b.assistant_text and "1710" not in b.assistant_text
    assert base.scope == {"plants": ["1710"]}  # the shared persona is not mutated


def test_personal_scope_on_a_persona_without_default(registry):
    reg, _ = registry
    p = effective_persona(reg.get("sales-manager"), "S T", {"plants": ["1010", "1020"]})
    assert p.scope_label == "Plants 1010, 1020"


def test_initials():
    assert initials_of("Maya Chen") == "MC" and initials_of("madonna") == "MA" and initials_of("") == "?"
    assert initials_of("Anne-Marie Van Der Berg") == "AB"


def test_startup_adds_seed_personas_missing_from_an_existing_database(tmp_path):
    """A database seeded before a persona was added to the YAML gets it at startup; existing personas are kept."""
    from app.auth.adapters.sqlite_store import SqliteStore
    from app.personas import PersonaRegistry
    from app import persona_config
    store = SqliteStore(str(tmp_path / "p.db"))
    items = persona_config.load_yaml(persona_config.SEED_FILE)
    first = next(i for i in items if i["id"] != "management")
    reg = PersonaRegistry(store.personas)
    reg.import_items([first])
    changed = dict(store.personas.get(first["id"]), name="Edited by an admin")
    store.personas.save(changed)
    reg.startup_check()
    assert reg.get("management") is not None
    assert store.personas.get(first["id"])["name"] == "Edited by an admin"


def test_production_role_list_holds_only_the_roles_that_work_on_bigquery():
    """FUN-002 (10 Dec 2026): the SAP-sandbox roles are in personas.sandbox.yaml, never in the production list."""
    production = {p["id"] for p in pc.load_yaml()}
    sandbox = {p["id"] for p in pc.load_yaml(pc.SANDBOX_FILE)}
    assert production == {"department-planner", "management", "department-admin", "mmp-planner", "gears-planner"}
    assert sandbox == {"sales-manager", "finance-controller", "production-manager"}
    assert not production & sandbox
