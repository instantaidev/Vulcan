import threading

import pytest

from app.auth.adapters.sqlite_store import SqliteStore
from app.planning.models import LineState
from app.planning.repository import BaselineLine, BigQueryPlanningRepository, SqlitePlanningRepository, VersionConflict
from tests.fakes.bq_fake import FakeBackend


@pytest.fixture(params=["sqlite", "bigquery-fake"])
def repo(request, tmp_path):
    """Every contract test below runs on both stores: the BigQuery one on the in-memory backend."""
    if request.param == "bigquery-fake":
        yield BigQueryPlanningRepository(FakeBackend())
        return
    store = SqliteStore(str(tmp_path / "p.db"))
    yield SqlitePlanningRepository(store)
    store.close()


def edit(repo, source="simulated", line="1/10/1", version=0, **changes):
    base = repo.get_state(source, line) or LineState()
    return repo.apply_edit(source, line, base, version, changes, [(k, getattr(base, k), v) for k, v in changes.items()],
                           "Ana", "2026-09-24T10:00:00")


def test_first_edit_creates_version_one_and_audits(repo):
    s = edit(repo, planned_fy=2026, planned_week=29, remarks="rush")
    assert s.version == 1 and s.updated_by == "Ana" and s.planned_week == 29
    assert repo.get_state("simulated", "1/10/1").remarks == "rush"
    entries = repo.audit_entries("simulated", "1/10/1")
    assert {(e.field, e.old, e.new) for e in entries} == {("planned_fy", None, "2026"), ("planned_week", None, "29"), ("remarks", "", "rush")}


def test_stale_version_conflicts_and_changes_nothing(repo):
    edit(repo, remarks="a")  # -> v1
    with pytest.raises(VersionConflict) as e:
        edit(repo, version=0, remarks="b")
    assert e.value.current.remarks == "a" and e.value.current.version == 1
    assert repo.get_state("simulated", "1/10/1").remarks == "a"
    assert len(repo.audit_entries("simulated")) == 1
    assert edit(repo, version=1, remarks="c").version == 2


def test_two_writers_one_wins(repo):
    results = []

    def write(name):
        try:
            base = repo.get_state("simulated", "9/9/9") or LineState()
            repo.apply_edit("simulated", "9/9/9", base, 0, {"remarks": name}, [("remarks", "", name)], name, "t")
            results.append("ok")
        except VersionConflict:
            results.append("conflict")

    threads = [threading.Thread(target=write, args=(f"u{i}",)) for i in range(6)]
    [t.start() for t in threads]; [t.join() for t in threads]
    assert sorted(results) == ["conflict"] * 5 + ["ok"]
    assert repo.get_state("simulated", "9/9/9").version == 1


def test_sources_are_separate(repo):
    edit(repo, source="simulated", remarks="sim")
    assert repo.get_state("sap", "1/10/1") is None
    edit(repo, source="sap", remarks="sap")
    assert repo.get_state("simulated", "1/10/1").remarks == "sim" and repo.get_state("sap", "1/10/1").remarks == "sap"
    assert set(repo.get_states("sap")) == {"1/10/1"}


def baseline_lines():
    return [BaselineLine("1/10/1", "MMP", "C1", 2026, 29, 100.0), BaselineLine("2/10/1", "GEARS", "C2", 2026, 30, 250.5)]


def test_freeze_is_idempotent_and_force_replaces(repo):
    assert repo.freeze("simulated", "2026-10", baseline_lines(), "2026-09-28T06:00", "system") is True
    assert repo.freeze("simulated", "2026-10", baseline_lines()[:1], "2026-09-29T06:00", "someone") is False
    assert len(repo.baseline("simulated", "2026-10")) == 2
    info = repo.freezes("simulated")["2026-10"]
    assert info.frozen_at == "2026-09-28T06:00" and info.frozen_by == "system" and not info.forced
    assert repo.freeze("simulated", "2026-10", baseline_lines()[:1], "2026-09-30T06:00", "cli", force=True) is True
    assert len(repo.baseline("simulated", "2026-10")) == 1 and repo.freezes("simulated")["2026-10"].forced
    assert repo.freezes("sap") == {} and repo.baseline("sap", "2026-10") == []


def test_replanning_does_not_change_a_baseline(repo):
    repo.freeze("simulated", "2026-10", baseline_lines(), "t", "system")
    edit(repo, planned_fy=2026, planned_week=40)
    assert repo.baseline("simulated", "2026-10")[0].planned_week == 29


def test_reset_clears_only_one_source(repo):
    edit(repo, source="simulated", remarks="x")
    edit(repo, source="sap", remarks="y")
    repo.freeze("simulated", "2026-10", baseline_lines(), "t", "system")
    repo.freeze("sap", "2026-10", baseline_lines(), "t", "system")
    repo.reset("simulated")
    assert repo.get_states("simulated") == {} and repo.audit_entries("simulated") == [] and repo.freezes("simulated") == {}
    assert repo.get_states("sap") and repo.freezes("sap") and repo.baseline("sap", "2026-10")


# ---------------------------------------------------------------------------------------------- BigQuery specifics
def test_two_instances_editing_the_same_line_exactly_one_wins():
    backend = FakeBackend()
    a, b = BigQueryPlanningRepository(backend), BigQueryPlanningRepository(backend)  # two app instances, one BigQuery
    base = LineState()
    a.apply_edit("simulated", "L/1/1", base, 0, {"remarks": "from a"}, [("remarks", "", "from a")], "A", "t1")
    # b has not refreshed: it still thinks the line is new and tries to create it
    with pytest.raises(VersionConflict) as e:
        b.apply_edit("simulated", "L/1/1", base, 0, {"remarks": "from b"}, [("remarks", "", "from b")], "B", "t2")
    assert e.value.current.remarks == "from a" and e.value.current.version == 1
    assert len(backend.table("plan_line_state")) == 1 and len(backend.table("plan_line_audit")) == 1  # nothing of b's was written
    # b now knows version 1; a stale update (b read v1, a saves v2 first) is refused by the UPDATE's own WHERE
    b.refresh()
    a.apply_edit("simulated", "L/1/1", a.get_state("simulated", "L/1/1"), 1, {"remarks": "a2"}, [("remarks", "from a", "a2")], "A", "t3")
    with pytest.raises(VersionConflict) as e:
        b.apply_edit("simulated", "L/1/1", b.get_state("simulated", "L/1/1"), 1, {"remarks": "b2"}, [("remarks", "from a", "b2")], "B", "t4")
    assert e.value.current.remarks == "a2" and e.value.current.version == 2
    assert [r["version"] for r in backend.table("plan_line_state")] == [2]


def test_a_failed_write_changes_neither_bigquery_nor_memory():
    from app.store.bq import StoreError
    backend = FakeBackend()
    repo = BigQueryPlanningRepository(backend)
    backend.fail = StoreError("down")
    with pytest.raises(StoreError):
        repo.apply_edit("simulated", "L/1/1", LineState(), 0, {"remarks": "x"}, [("remarks", "", "x")], "A", "t")
    backend.fail = None
    assert repo.get_state("simulated", "L/1/1") is None and backend.table("plan_line_audit") == []


def test_the_edit_and_its_audit_are_one_transaction_and_use_no_streaming():
    backend = FakeBackend()
    repo = BigQueryPlanningRepository(backend)
    repo.apply_edit("simulated", "L/1/1", LineState(), 0, {"remarks": "x", "status": "design"}, [("remarks", "", "x"), ("status", "planned", "design")], "A", "t")
    assert [k for k, _ in backend.log].count("transaction") == 1 and not [k for k, _ in backend.log if k == "insert"]


def test_a_thousand_baseline_lines_are_one_insert_inside_one_transaction():
    backend = FakeBackend()
    repo = BigQueryPlanningRepository(backend)
    lines = [BaselineLine(f"L{i}", "MMP", "C", 2026, 3, 10.0) for i in range(1000)]
    assert repo.freeze("simulated", "2026-10", lines, "t", "boss") is True
    assert backend.log == [("transaction", "plan_freezes,plan_baselines,plan_baselines")]
    assert len(backend.table("plan_baselines")) == 1000 and len(BigQueryPlanningRepository(backend).baseline("simulated", "2026-10")) == 1000


def test_freezing_twice_from_two_instances_keeps_the_first_unless_forced():
    backend = FakeBackend()
    a, b = BigQueryPlanningRepository(backend), BigQueryPlanningRepository(backend)
    assert a.freeze("simulated", "2026-10", [BaselineLine("L1", "MMP", "C", 2026, 3, 1.0)], "t1", "A")
    assert b.freeze("simulated", "2026-10", [BaselineLine("L2", "MMP", "C", 2026, 3, 2.0)], "t2", "B") is False  # b was stale
    assert [r["line_id"] for r in backend.table("plan_baselines")] == ["L1"]
    assert a.freeze("simulated", "2026-10", [BaselineLine("L3", "MMP", "C", 2026, 3, 3.0)], "t3", "A", force=True)
    assert [r["line_id"] for r in backend.table("plan_baselines")] == ["L3"] and a.freezes("simulated")["2026-10"].forced


def test_another_instances_changes_appear_after_a_refresh_and_a_restart_reloads_everything():
    backend = FakeBackend()
    a, b = BigQueryPlanningRepository(backend), BigQueryPlanningRepository(backend)
    a.apply_edit("simulated", "L/1/1", LineState(), 0, {"remarks": "x"}, [("remarks", "", "x")], "A", "t")
    assert b.get_state("simulated", "L/1/1") is None
    assert b.refresh() == ["plan_line_state"] and b.get_state("simulated", "L/1/1").remarks == "x"
    assert BigQueryPlanningRepository(backend).get_state("simulated", "L/1/1").version == 1


def test_ready_opening_is_stored_once_and_read_back(repo):
    from app.planning.repository import ReadyOpenLine
    assert repo.ready_open("bigquery", "2026-12") is None
    rows = [ReadyOpenLine("1/10/1", "MMP", "C1", 4.0, 2.5)]
    assert repo.save_ready_open("bigquery", "2026-12", rows, "2026-12-01T05:00:00") is True
    assert repo.save_ready_open("bigquery", "2026-12", [], "2026-12-02T05:00:00") is False
    got = repo.ready_open("bigquery", "2026-12")
    assert got == rows and got[0].value == 10.0
    assert repo.save_ready_open("bigquery", "2027-01", [], "x") is True and repo.ready_open("bigquery", "2027-01") == []
    repo.reset("bigquery")
    assert repo.ready_open("bigquery", "2026-12") is None


def test_a_doubled_opening_counts_each_line_once_and_a_racing_save_is_refused():
    """3 Dec 2026: two runs at once stored December's opening twice, doubling it. Reads count a line once; a save that
    loses the race to another instance changes nothing."""
    from app.planning.repository import READY_OPEN_MARK, ReadyOpenLine, _ready_open
    row = lambda lid: {"line_id": lid, "division": "MMP", "customer_id": "C1", "ready_qty": 2.0, "unit_price": 5.0}
    got = _ready_open([row(READY_OPEN_MARK), row("A"), row("B"), row(READY_OPEN_MARK), row("A"), row("B")])
    assert [x.line_id for x in got] == ["A", "B"] and sum(x.value for x in got) == 20.0
    backend = FakeBackend()
    first, second = BigQueryPlanningRepository(backend), BigQueryPlanningRepository(backend)
    rows = [ReadyOpenLine("A", "MMP", "C1", 2.0, 5.0)]
    real = backend.rows
    backend.rows = lambda table, where=None, **k: [] if table == "plan_ready_open" else real(table, where, **k)  # both see "not taken"
    assert first.save_ready_open("bigquery", "2026-12", rows, "t1") is True
    assert second.save_ready_open("bigquery", "2026-12", rows, "t2") is False  # the mark already exists: nothing stored
    backend.rows = real
    stored = [r for r in backend.rows("plan_ready_open") if r["month"] == "2026-12"]
    assert len(stored) == 2  # the mark and line A, once
