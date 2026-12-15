"""Freeze emails (client, 28 Nov 2026): each planner gets their own department's summary; management one combined summary."""

from types import SimpleNamespace

import pytest

from app import config
from app.auth.container import set_container
from app.planning import freeze
from app.planning import lines as plan_lines
from app.planning.repository import BaselineLine
from tests.api_helpers import make_api


class Mailer:
    def __init__(self):
        self.sent = []

    def send(self, to, subject, text, html):
        self.sent.append((to, subject, text))
        return SimpleNamespace(sent=True)


@pytest.fixture
def api(monkeypatch):
    plan_lines.forget_seeding()
    monkeypatch.setattr(config, "DIRECTORY_EMAILS_ENABLED", True)
    a = make_api()
    a.add_user("mmp@example.com", "mmp-planner", "Mo Planner")
    a.add_user("gears@example.com", "gears-planner", "Gia Planner")
    a.add_user("boss@example.com", "management", "Bo Boss")
    a.add_user("gone@example.com", "management", "Old Boss")
    u = a.c.store.users.get_by_email("gone@example.com"); u.disabled = True; a.c.store.users.update(u)
    yield a
    set_container(None)
    plan_lines.forget_seeding()


def lines():
    return [BaselineLine("a", "MMP", "C1", 2026, 49, 300000.0), BaselineLine("b", "MMP", "C2", 2026, 50, 200000.0),
            BaselineLine("c", "GEARS", "C3", 2026, 51, 1000000.0)]


def test_planners_get_their_department_and_management_one_combined_summary(api, monkeypatch):
    monkeypatch.setattr(freeze, "planning_config", lambda: SimpleNamespace(
        divisions=[SimpleNamespace(id="MMP", label="MMP"), SimpleNamespace(id="GEARS", label="Gears")], notify_emails=[]))
    m = Mailer()
    freeze.send_freeze_emails(None, "2026-12", lines(), m)
    by = {}
    for to, subject, text in m.sent:
        by.setdefault(to, []).append((subject, text))
    assert [s for s, _ in by["mmp@example.com"]] == ["December 2026 plan frozen: MMP"]
    assert [s for s, _ in by["gears@example.com"]] == ["December 2026 plan frozen: Gears"]
    assert [s for s, _ in by["boss@example.com"]] == ["December 2026 sales plan frozen: all departments"]  # one email
    text = by["boss@example.com"][0][1]
    assert "MMP: 2 lines, ₹5.0 L" in text and "Gears: 1 lines, ₹10.0 L" in text and "Total: 3 lines, ₹15.0 L" in text
    assert "11:59 PM IST" in text
    assert "gone@example.com" not in by  # disabled users get nothing


def test_directory_users_get_nothing_while_the_switch_is_off(api, monkeypatch):
    monkeypatch.setattr(config, "DIRECTORY_EMAILS_ENABLED", False)
    for email in ("mmp@example.com", "boss@example.com"):
        u = api.c.store.users.get_by_email(email); u.source = "directory"; api.c.store.users.update(u)
    assert "mmp@example.com" not in freeze.division_recipients("MMP")
    assert all(e != "boss@example.com" for e, _ in freeze.management_recipients())
