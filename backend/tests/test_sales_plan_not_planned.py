"""Sales Plan: the Month filter's "Not planned yet" option (client, 5 Dec 2026: SO 14060 was released but not yet planned)."""

from datetime import date
from types import SimpleNamespace as NS

import pytest

from app.planning import pages
from app.planning.config import get as planning_config
from app.planning.models import LineSource, LineState, build_line
from app.planning.services import Scope

CFG = planning_config()
AS_OF = date(2026, 12, 5)


def line(so, week=None, done=False, delivery=date(2027, 4, 1)):
    s = LineSource(so, "10", "1", "C1", "Cust", "MPD", "M", "P", 2, "ST", 100.0, "INR", delivery, open_qty=0 if done else 2,
                   completed=done, dispatch_date=date(2026, 12, 2) if done else None, delay_from_customer_week=True)
    state = LineState(planned_fy=2026, planned_week=week) if week else LineState()
    return build_line(s, state, AS_OF, CFG)


@pytest.fixture
def loaded():
    lines = [line("PLANNED", week=50), line("NEW"), line("OLD", delivery=date(2026, 12, 20)), line("SHIPPED", done=True)]
    return NS(source="bigquery", lines=lines, as_of=AS_OF, cfg=CFG)


def ids(page):
    return [r["salesOrder"] for r in page["rows"]]


def test_months_alone_leave_unplanned_lines_out_as_before(loaded):
    page = pages.sales_planning(loaded, Scope(None), None, None, "2026-12")
    assert ids(page) == ["PLANNED"] and page["months"] == ["2026-12"]


def test_not_planned_yet_lists_the_open_unplanned_lines(loaded):
    page = pages.sales_planning(loaded, Scope(None), None, None, "none")
    assert ids(page) == ["OLD", "NEW"]  # by delivery date; the dispatched unplanned line stays out
    assert page["months"] == ["none"] and page["label"] == "Not planned yet"
    assert all(r["plannedWeekDisplay"] == "Not planned" for r in page["rows"])
    assert page["total"]["value"] == 400.0


def test_with_months_planned_lines_come_first(loaded):
    page = pages.sales_planning(loaded, Scope(None), None, None, ["2026-12,none"])
    assert ids(page) == ["PLANNED", "OLD", "NEW"]
    assert page["months"] == ["2026-12", "none"] and page["label"] == "December 2026, Not planned yet"


def test_the_option_is_offered_last(loaded):
    opts = pages.sales_planning(loaded, Scope(None), None, None, None)["monthOptions"]
    assert opts[-1] == {"month": "none", "label": "Not planned yet"} and opts[0]["month"] == "2026-12"


def test_division_filter_still_applies(loaded):
    assert pages.sales_planning(loaded, Scope(None), "MMP", None, "none")["rows"] == []
