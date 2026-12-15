import pytest
from fastapi import HTTPException

from app.auth.adapters.sqlite_store import SqliteStore
from app.planning import columns, services
from app.planning import lines as plan_lines
from app.planning.repository import SqlitePlanningRepository
from app.planning.services import Filters, Scope


@pytest.fixture(scope="module")
def loaded():
    return plan_lines.load("simulated", repo=SqlitePlanningRepository(SqliteStore(":memory:")))


def rows(loaded, **cols):
    return services.apply(services.scoped(loaded.lines, Scope(None)), Filters(columns=cols))


def test_parse_keeps_col_entries_only_and_drops_blanks():
    assert columns.parse({"col.customer": " abc ", "col.status": "", "page": "2", "q": "x"}) == {"customer": "abc"}


@pytest.mark.parametrize("bad", [{"col.salary": "1"}, {"col.": "x"}, {"col.customer": "x" * 101}])
def test_parse_rejects_unknown_columns_and_long_values(bad):
    with pytest.raises(HTTPException) as e:
        columns.parse(bad)
    assert e.value.status_code == 422


def test_text_columns_match_a_case_insensitive_substring(loaded):
    name = loaded.lines[0].customer_name
    hits = rows(loaded, customer=name[:3].upper())
    assert hits and all(name[:3].lower() in l.customer_name.lower() for l in hits)
    po = loaded.lines[0].src.customer_po
    assert loaded.lines[0] in rows(loaded, customerPo=po[3:].lower())


def test_exact_columns_match_exactly_and_filters_combine(loaded):
    released = rows(loaded, status="ready")
    assert released and all(l.status == "ready" for l in released)
    first = released[0]
    both = rows(loaded, status="ready", customer=first.customer_name)
    assert both and all(l.status == "ready" and l.customer_name == first.customer_name for l in both)
    assert rows(loaded, plannedWeek=f"W{first.planned_week}") and all(l.planned_week == first.planned_week for l in rows(loaded, plannedWeek=f"W{first.planned_week}"))


def test_number_columns_compare_by_value(loaded):
    l = next(x for x in loaded.lines if not x.dispatched)
    assert l in rows(loaded, orderQty=f"{l.src.qty:g}") and l in rows(loaded, openQty=str(l.src.qty))
    assert rows(loaded, orderQty="not a number") == []


def test_delay_week_and_reason_filters(loaded):
    late = next(x for x in loaded.lines if x.is_delayed)
    assert late in rows(loaded, delayWeek=str(round(late.late_by_weeks)))
    none = rows(loaded, reason="none")
    assert none and all(l.state.delay_reason is None for l in none)


def test_scope_is_applied_before_the_filters(loaded):
    gears = next(l for l in loaded.lines if l.division == "GEARS")
    hits = services.apply(services.scoped(loaded.lines, Scope(("MMP",))), Filters(columns={"customer": gears.customer_name}))
    assert all(l.division == "MMP" for l in hits)


def test_injection_looking_values_are_just_text(loaded):
    for v in ("'; DROP TABLE users; --", "<script>alert(1)</script>", "%", "*", ".*"):
        assert rows(loaded, customer=v) == []


def test_totals_cover_the_filtered_set(loaded):
    subset = rows(loaded, status="ready")
    t = columns.totals(subset)
    assert t["orderQty"] == round(sum(l.src.qty for l in subset), 3)
    assert t["openQty"] == round(sum(l.src.qty for l in subset if not l.dispatched), 3)
    assert t["totalPrice"] == round(sum(l.value for l in subset), 2)
    assert columns.totals([]) == {"orderQty": 0, "openQty": 0, "totalPrice": 0}
