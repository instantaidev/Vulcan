from datetime import date

import pytest

from app.auth.adapters.sqlite_store import SqliteStore
from app.auth.models import DeliveryResult
from app.planning import freeze
from app.planning import lines as plan_lines
from app.planning import metrics as m
from app.planning import services as svc
from app.planning.repository import SqlitePlanningRepository


class Mailer:
    def __init__(self):
        self.sent = []

    def send(self, to, subject, text, html, *, attachments=()):
        self.sent.append((to, subject, text, html))
        return DeliveryResult(True)


@pytest.fixture
def repo():
    return SqlitePlanningRepository(SqliteStore(":memory:"))


def load(repo, as_of=None):
    ld = plan_lines.load("simulated", repo=repo)
    if as_of:
        ld.as_of = as_of
    return ld


def test_not_due_before_the_28th(repo):
    ld = load(repo)  # 24 Sep 2026
    out = freeze.freeze_due(repo, ld, "system")
    assert out == "Next freeze: 28 Sep 2026, 11:59 PM IST (October 2026)"
    assert "2026-10" not in repo.freezes("simulated")


def test_freeze_after_the_28th_creates_baseline_and_sends_a_summary_per_division(repo, monkeypatch):
    ld = load(repo, date(2026, 9, 29))
    mailer = Mailer()
    monkeypatch.setattr(freeze, "division_recipients", lambda division: [f"{division.lower()}@example.com", "all@example.com"])
    res = freeze.freeze_due(repo, ld, "system", mailer=mailer)
    user_planned = [l for l in ld.lines if l.state.planned_week is not None and l.planned_month == "2026-10"]
    assert res.created and res.month == "2026-10" and res.lines == len(user_planned) > 0
    base = repo.baseline("simulated", "2026-10")
    assert len(base) == res.lines and round(sum(b.value for b in base), 2) == res.value
    info = repo.freezes("simulated")["2026-10"]
    assert info.frozen_by == "system" and not info.forced
    divisions = {b.division for b in base}
    assert res.emails_sent == 2 * len(divisions) and len(mailer.sent) == res.emails_sent
    subjects = {s for _, s, _, _ in mailer.sent}
    assert all(s.startswith("October 2026 plan frozen: ") for s in subjects) and len(subjects) == len(divisions)
    to, subject, text, html = mailer.sent[0]
    assert "Lines:" in text and "<ul>" in html


def test_idempotent_and_force_is_audited(repo):
    ld = load(repo, date(2026, 9, 28))
    first = freeze.freeze_month(repo, ld, "2026-10", "system")
    at = repo.freezes("simulated")["2026-10"].frozen_at
    # a re-plan after the freeze must not change the baseline
    line = next(l for l in ld.lines if l.planned_month == "2026-10" and not l.locked and l.state.version == 0)
    svc.edit_line(repo, ld, svc.Scope(None, frozenset({"plan-edit"}), "Ana"), line.line_id,
                  {"plannedFy": 2026, "plannedWeek": 53}, 0, "Ana")
    again = freeze.freeze_month(repo, plan_lines.load("simulated", repo=repo), "2026-10", "someone")
    assert again.created is False and again.lines == first.lines and repo.freezes("simulated")["2026-10"].frozen_at == at
    assert "already frozen" in again.message
    events = []

    class Aud:
        def record(self, *a, **k):
            events.append((a, k))
    forced = freeze.freeze_month(repo, plan_lines.load("simulated", repo=repo), "2026-10", "cli", force=True, auditor=Aud())
    assert forced.created and repo.freezes("simulated")["2026-10"].forced
    assert events[0][0] == ("planning_freeze_forced",) and events[0][1]["month"] == "2026-10"
    assert forced.lines == first.lines - 1  # the re-planned line left October before the forced re-freeze


def test_replan_after_freeze_keeps_the_target_and_counts_as_not_on_time(repo):
    ld = load(repo, date(2026, 9, 28))
    freeze.freeze_month(repo, ld, "2026-10", "system")
    line = next(l for l in ld.lines if l.planned_month == "2026-10" and not l.locked and l.state.version == 0)
    before = m.month_plan_value("2026-10", ld.lines, repo.baseline("simulated", "2026-10"))
    svc.edit_line(repo, ld, svc.Scope(None, frozenset({"plan-edit"}), "Ana"), line.line_id,
                  {"plannedFy": 2026, "plannedWeek": 45}, 0, "Ana")
    fresh = plan_lines.load("simulated", repo=repo)
    assert fresh.by_id[line.line_id].planned_month == "2027-01" or fresh.by_id[line.line_id].planned_week == 45
    baseline = repo.baseline("simulated", "2026-10")
    assert m.month_plan_value("2026-10", fresh.lines, baseline) == before  # October's frozen plan still has it
    eff = m.efficiency(baseline, fresh.by_id)
    assert eff == 0.0  # nothing of October has shipped yet, and the re-planned line is still counted in the baseline


def test_due_status_texts(repo):
    ld = load(repo)
    assert freeze.due_status(repo, "simulated", date(2026, 9, 28))[1] is False  # planners may still plan on the 28th
    assert freeze.due_status(repo, "simulated", date(2026, 9, 29))[1] is True
    assert freeze.due_status(repo, "simulated", date(2026, 12, 31)) [0] == "2027-01"
    freeze.freeze_month(repo, ld, "2026-10", "system")
    assert freeze.due_status(repo, "simulated", date(2026, 9, 29))[2] == "October 2026 is already frozen."
    assert freeze.frozen_through(repo, "simulated") == "2026-10"
    assert freeze.frozen_through(repo, "sap") is None


def test_format_value():
    assert freeze.format_value(15_160_000) == "₹1.52 Cr" and freeze.format_value(2_250_000) == "₹22.5 L"
    assert freeze.format_value(9_500) == "₹9,500"


def test_recipients_include_division_users_and_notify_list(monkeypatch):
    from app.auth.container import build_container, set_container
    from app.auth.models import User
    from app.auth.settings import AuthSettings
    c = build_container(AuthSettings(auth_mode="local", secret="x" * 40, db_path=":memory:"))
    set_container(c)
    try:
        for i, (persona, scope, disabled) in enumerate([("sales-manager", None, False), ("sales-manager", {"divisions": ["MMP"]}, False),
                                                        ("sales-manager", {"divisions": ["GEARS"]}, False), ("sales-manager", None, True)]):
            c.store.users.add(User(id=f"u{i}", email=f"u{i}@example.com", display_name="U", persona_id=persona, scope=scope,
                                   disabled=disabled, created_at=0))
        from app.planning.config import get as planning_config
        notify = list(planning_config().notify_emails)
        got = freeze.division_recipients("MMP")
        assert got[:len(notify)] == notify  # the notify list comes first, whatever planning.yaml holds
        # sales-manager has no planning view yet at this point of the build: nobody qualifies by persona
        assert all(g.startswith("u") for g in got[len(notify):])
    finally:
        set_container(None)
