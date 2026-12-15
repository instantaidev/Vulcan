import hashlib
from datetime import date

import pytest

from app.auth.adapters.sqlite_store import SqliteStore
from app.planning import calendar as cal
from app.planning import metrics as m
from app.planning import simulated as sim
from app.planning.config import get as planning_config
from app.planning.models import build_line
from app.planning.repository import SqlitePlanningRepository

AS_OF = date(2026, 9, 24)
CR = 10_000_000


@pytest.fixture(scope="module")
def ds():
    return sim.dataset()


@pytest.fixture(scope="module")
def lines(ds):
    cfg = planning_config()
    return [build_line(s, ds.states.get(s.line_id), AS_OF, cfg) for s in ds.lines]


def baselines(ds, q):
    return {ym: ds.baselines[ym] for ym in cal.quarter_months(2026, q) if ym in ds.baselines}


def test_quarter_plans_match_the_design_exactly(ds, lines):
    got = [round(m.quarter_plan(2026, q, lines, baselines(ds, q)) / CR, 2) for q in (1, 2, 3, 4)]
    assert got == [10.80, 15.16, 12.25, 7.73]
    assert round(m.fy_plan(2026, lines, ds.baselines) / CR, 2) == 45.94


def test_dispatched_matches_the_design(lines):
    assert round(m.quarter_dispatched(2026, 1, lines) / CR, 2) == 10.79
    assert round(m.quarter_dispatched(2026, 2, lines) / CR, 2) == 10.98
    assert m.quarter_dispatched(2026, 3, lines) == 0 and m.quarter_dispatched(2026, 4, lines) == 0
    assert round(m.dispatched_ytd(lines, 2026, AS_OF) / CR, 2) == 21.77


def test_year_on_year_is_plus_12_4_percent(lines):
    now, before = m.dispatched_ytd(lines, 2026, AS_OF), m.dispatched_ytd_previous(lines, 2026, AS_OF)
    assert round((now / before - 1) * 100, 1) == 12.4


def test_efficiency_matches_the_design(ds, lines):
    by_id = {l.line_id: l for l in lines}
    q = lambda n: [b for ym in cal.quarter_months(2026, n) for b in ds.baselines.get(ym, [])]
    assert round(m.efficiency(q(1), by_id)) == 99 and round(m.efficiency(q(2), by_id)) == 73
    assert m.efficiency(q(3), by_id) is None  # Q3 is not frozen at the design date


def test_months_to_september_are_pre_frozen(ds):
    assert max(ds.baselines) == "2026-09" and "2026-10" not in ds.baselines
    assert all(len(v) > 20 for ym, v in ds.baselines.items() if ym >= "2026-04")


def test_nothing_ships_after_the_as_of_date_or_in_the_future_quarters(lines):
    assert all(l.dispatch_date <= AS_OF for l in lines if l.dispatch_date)
    assert not any(l.dispatch_date for l in lines if l.planned_month >= "2026-10")


def test_sales_plan_design_rows_are_in_october(lines):
    october = {l.line_id: l for l in lines if l.planned_month == "2026-10"}
    first = october["45000982/010/1"]
    assert (first.customer_name, first.src.design_no, first.src.repeat, first.src.product, first.src.qty, first.src.unit) == (
        "MPP Industries", "DSN-2490-A", "R", "Insulated Panel V2", 1200, "Sq Ft")
    assert first.value == 2_250_000 and first.status == "in-production" and first.state.remarks == "Critical batch"
    design = ["45000982/010/1", "45001004/020/1", "45001015/010/1", "45001022/040/1", "45001030/010/1", "45001042/020/1",
              "45001055/010/1", "45001060/010/1"]
    assert all(d in october for d in design)
    assert round(sum(october[d].value for d in design) / CR, 2) == 1.50
    assert october["45001042/020/1"].state.remarks == "Rush order" and october["45001030/010/1"].value == 3_450_000
    # the design lines sort first by SO number, like the design's table
    assert sorted(october)[:8] == design


def test_current_deadlines_are_the_designs_four_rows(lines):
    top = m.current_deadlines(lines, AS_OF)
    assert [(l.customer_name, l.line_id, l.planned_week, round(l.value / CR, 2)) for l in top] == [
        ("Tata Steel Limited", "SO-48292/1/1", 39, 0.45), ("JSW Steel", "SO-48310/4/1", 39, 0.82),
        ("NMDC Limited", "SO-48522/2/1", 40, 0.38), ("Vedanta", "SO-48601/1/1", 40, 0.75)]  # ISO weeks


def test_delay_register_rows_are_present_and_delayed(lines):
    register = [l for l in lines if l.line_id.split("/")[0] in {"SO-4812", "SO-4905", "SO-5011", "SO-5122", "SO-4902", "SO-5201",
                                                                 "SO-5300", "SO-5411", "SO-5510", "SO-5602", "SO-5701", "SO-5820",
                                                                 "SO-5900", "SO-6011"}]
    assert len(register) == 16 and all(l.is_delayed for l in register)
    by = {l.line_id: l for l in register}
    row = by["SO-4812/10/1"]
    assert row.customer_name == "Siemens Energy" and row.src.design_no == "D-882-X9" and not row.dispatched
    assert row.state.delay_reason == "design-hold" and row.state.communicated_week == 38 and row.state.remarks == "Customer changed specs"
    assert by["SO-4812/20/1"].dispatch_date == date(2026, 9, 24)
    assert max(l.dispatch_date for l in register if l.dispatch_date) <= AS_OF  # the design's 25/26 Sep are clipped


def test_oldest_open_delays_of_lt_power(lines):
    mine = sorted((l for l in lines if l.customer_name == "L&T Ltd (Power)" and l.line_id.startswith("SO-2023")),
                  key=lambda l: l.planned_week)
    assert [l.line_id for l in mine] == ["SO-2023-994/10/1", "SO-2023-112/02/1", "SO-2023-445/01/1", "SO-2023-562/15/1",
                                         "SO-2023-871/01/1", "SO-2023-912/04/1", "SO-2023-002/09/1", "SO-2023-014/01/1"]
    assert all(not l.dispatched for l in mine) and mine[0].late_by_weeks > 20 and mine[-1].late_by_weeks < 1
    assert mine[0].state.delay_reason == "design-change" and mine[-1].state.delay_reason is None
    # added after the freeze: in no baseline, so the frozen plan keeps its numbers
    frozen_ids = {b.line_id for v in sim.dataset().baselines.values() for b in v}
    assert not any(l.line_id in frozen_ids for l in mine)


def test_all_customers_divisions_and_volume(ds, lines):
    assert len(ds.customers) == 24 and {c["division"] for c in ds.customers} == {"MMP", "GEARS"}
    assert len(ds.lines) > 1200
    assert {l.division for l in lines} == {"MMP", "GEARS"}
    assert {l.customer_name for l in lines} >= {"Sterling & Wilson", "TMEIC India", "L&T Ltd (Power)", "Customer D", "Customer G"}
    assert all(l.src.currency == "INR" and l.src.qty > 0 and l.src.unit_price > 0 for l in lines)


def test_there_are_delays_and_missing_reasons_for_the_bell(lines):
    assert len(m.open_delays(lines)) >= 10
    assert 1 <= sum(1 for l in m.open_delays(lines) if not l.state.delay_reason) <= 12
    assert any(l.is_delayed and not l.counted_delay for l in lines)  # grace or customer clearance rows exist


def test_line_ids_are_unique(ds):
    ids = [l.line_id for l in ds.lines]
    assert len(ids) == len(set(ids))


def test_deterministic(ds):
    def fingerprint(d):
        parts = [f"{l.line_id}|{l.customer_id}|{l.qty}|{l.unit_price}|{l.customer_delivery_date}|{l.dispatch_date}" for l in d.lines]
        parts += [f"{k}|{v}" for k, v in sorted(d.states.items())]
        return hashlib.sha256("\n".join(parts).encode()).hexdigest()

    first = fingerprint(ds)
    sim.dataset.cache_clear()
    assert fingerprint(sim.dataset()) == first


def test_seeding_the_repository(tmp_path):
    store = SqliteStore(str(tmp_path / "s.db"))
    repo = SqlitePlanningRepository(store)
    assert sim.seed_repository(repo) is True and sim.seed_repository(repo) is False
    freezes = repo.freezes("simulated")
    assert min(freezes) == "2025-04" and max(freezes) == "2026-09" and len(freezes) == 18
    assert freezes["2026-09"].frozen_at == "2026-08-28T06:00:00" and freezes["2026-09"].frozen_by == "system"
    assert len(repo.baseline("simulated", "2026-09")) == len(sim.dataset().baselines["2026-09"])
    assert repo.freezes("sap") == {}


def test_every_simulated_line_has_a_customer_po():
    lines = sim.dataset().lines
    assert all(l.customer_po and l.customer_po.startswith("PO-") for l in lines)
