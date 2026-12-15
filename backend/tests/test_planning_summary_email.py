import dataclasses
import re

import pytest

from app.auth.adapters.sqlite_store import SqliteStore
from app.planning import lines as plan_lines
from app.planning import report_pdf as rp
from app.planning import summary_email as se
from app.planning.repository import SqlitePlanningRepository
from app.planning.services import Scope

ALL = Scope(None, frozenset({"email-reports"}), "Head")
MMP = Scope(("MMP",), frozenset({"email-reports"}), "Ana")


@pytest.fixture(scope="module")
def ctx():
    repo = SqlitePlanningRepository(SqliteStore(":memory:"))
    return plan_lines.load("simulated", repo=repo), repo


def make(ctx, scope=ALL, screen="sales-summary", kind=None, who="Ada Admin", **filters):
    loaded, repo = ctx
    q = rp.parse_query(screen, kind, filters)
    return se.build(loaded, repo, scope, q, who)


def renamed(line, name):
    return dataclasses.replace(line, src=dataclasses.replace(line.src, customer_name=name))


def delays_in(ctx, scope=ALL, **filters):
    loaded, _ = ctx
    return se.delay_lines(loaded, scope, rp.parse_query("delays", None, filters))


def test_subject_follows_screen_department_and_period(ctx):
    subject, _, _ = make(ctx, MMP, "sales-summary", division="MMP")
    assert subject == "Sales Summary – MMP – Q2 FY 26-27"
    assert make(ctx, MMP, "delays")[0] == "Delay – MMP – September 2026"
    assert make(ctx, ALL, "sales-plan", "month")[0] == "Planning Week update – All departments – September 2026"


def test_html_sections_come_in_order_and_text_has_the_same_values(ctx):
    _, text, html = make(ctx, MMP, "delays", division="MMP")
    order = [html.index(x) for x in ("VULCAN", "Requested by Ada Admin", "Key figures", ">Delays<", "The attached PDF is the Delay screen")]
    assert order == sorted(order)
    assert html.index("Planned week") > html.index(">Delays<")
    for label in ("Plan", "Dispatched", "Efficiency", "Open delays", "Value at risk"):
        assert f">{label}<" in html and label in text
    first = delays_in(ctx, MMP, division="MMP")[0]
    assert f"{first.src.sales_order}/{first.src.item}" in html and f"{first.src.sales_order}/{first.src.item}" in text
    assert rp.inr(first.value) in html and rp.inr(first.value) in text


def test_delay_table_columns_and_order(ctx):
    _, text, html = make(ctx, ALL, "delays")
    for c in se.DELAY_COLUMNS:
        assert f">{c}<" in html and c in text
    rows = delays_in(ctx)
    assert [l.late_by_weeks for l in rows] == sorted((l.late_by_weeks for l in rows), reverse=True)
    assert all(l.counted_delay and not l.dispatched for l in rows)


def test_empty_reason_is_highlighted(ctx):
    _, _, html = make(ctx, ALL, "delays")
    assert "No reason" in html and "#FEF3C7" in html


def test_more_than_25_delays_shows_25_and_says_how_many_more(ctx, monkeypatch):
    loaded, _ = ctx
    base = delays_in(ctx)
    pool = (base * 40)[:31]
    pool = [dataclasses.replace(l) for l in pool]
    monkeypatch.setattr(se, "delay_lines", lambda *_: pool)
    _, text, html = make(ctx)
    assert html.count("<tr>") - html.count('<table') >= 25
    assert "and 6 more delays — see the attached PDF" in html and "and 6 more delays — see the attached PDF" in text
    assert len([ln for ln in text.splitlines() if re.match(r"\s+[\w-]+/\d+ ", ln)]) == 25


def test_no_open_delays(ctx, monkeypatch):
    monkeypatch.setattr(se, "delay_lines", lambda *_: [])
    _, text, html = make(ctx)
    assert "No open delays" in html and "No open delays" in text and ">Planned week<" not in html


def test_values_are_escaped(ctx, monkeypatch):
    loaded, _ = ctx
    l = renamed(delays_in(ctx)[0], "<script>alert(1)</script>")
    monkeypatch.setattr(se, "delay_lines", lambda *_: [l])
    _, text, html = make(ctx, who="<b>Mallory</b>")
    assert "<script>" not in html and "&lt;script&gt;" in html and "&lt;b&gt;Mallory&lt;/b&gt;" in html


def test_html_is_email_safe(ctx):
    _, _, html = make(ctx)
    assert "<style" not in html and "<img" not in html and "http" not in html and 'width="640"' in html


def test_long_cells_are_truncated_in_the_text_part(ctx, monkeypatch):
    l = renamed(delays_in(ctx)[0], "A very long customer name that does not fit a column")
    monkeypatch.setattr(se, "delay_lines", lambda *_: [l])
    _, text, html = make(ctx)
    assert se._trunc("A very long customer name that does not fit a column", 22) in text and "…" in text and "A very long customer name that does not fit a column" in html


def test_oversized_pdf_is_said_in_the_body(ctx):
    loaded, repo = ctx
    q = rp.parse_query("delays", None, {})
    _, text, html = se.build(loaded, repo, ALL, q, "x", pdf_note="The PDF was too large to attach. Open the screen for the full list.")
    assert "too large to attach" in text and "too large to attach" in html and "attached PDF is" not in html


def test_without_a_screen_there_is_no_attachment_line(ctx):
    loaded, repo = ctx
    q = rp.parse_query(None, "month", {}, allow_no_screen=True)
    subject, text, html = se.build(loaded, repo, ALL, q, "x")
    assert subject.startswith("Sales summary – ") and "attached" not in text.replace("— see the attached PDF", "")
