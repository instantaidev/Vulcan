"""A customer with lines in several departments is listed under each of them (client, 5 Dec 2026: 4M Solutions)."""

from types import SimpleNamespace as NS

from app.planning import search as plan_search
from app.planning.pages import customer_options
from app.planning.services import Scope


def ln(cid, name, division, so="1"):
    return NS(customer_id=cid, customer_name=name, division=division,
              src=NS(sales_order=so, material="M", product="P", item="10"), line_id=f"{so}/10/1")


LINES = [ln("21155", "4M Solutions Inc", "MMP"), *[ln("21155", "4M Solutions Inc", "UNC") for _ in range(3)],
         ln("21155", "4M Solutions Inc", "MPD"), ln("21155", "4M Solutions Inc", "MPD"), ln("9", "Acme", "FAB")]


def test_every_department_most_lines_first():
    got = customer_options(LINES)
    assert got["21155"] == {"id": "21155", "name": "4M Solutions Inc", "division": "UNC", "divisions": ["UNC", "MPD", "MMP"]}
    assert got["9"]["divisions"] == ["FAB"] and got["9"]["division"] == "FAB"


def test_labels_for_the_search():
    got = customer_options(LINES, lambda d: d.lower())
    assert got["21155"]["divisionLabel"] == "unc" and got["21155"]["divisionLabels"] == ["unc", "mpd", "mmp"]


def test_search_returns_every_department(monkeypatch):
    monkeypatch.setattr(plan_search, "scoped", lambda lines, scope: lines)
    loaded = NS(lines=LINES, cfg=NS(division_label=lambda d: d))
    found = plan_search.search(loaded, Scope(None), "4M")["customers"]
    assert [c["id"] for c in found] == ["21155"] and found[0]["divisions"] == ["UNC", "MPD", "MMP"]
