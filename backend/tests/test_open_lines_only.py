"""R1 (change move-app-store-to-bigquery): the Planning week and Delays lists, and their exports, show only lines SAP has
not completed (GBSTA is not C). Figures keep every line."""

from dataclasses import replace
from datetime import date

import pytest

from app.auth.container import set_container
from app.planning import lines as plan_lines
from app.planning import pages, services
from app.planning.models import LineSource, LineState, build_line
from app.planning.services import Filters, Scope
from tests.api_helpers import make_api

ALL = Scope(None)


@pytest.fixture
def world():
    plan_lines.forget_seeding()
    api = make_api()
    loaded = plan_lines.load()
    cfg, as_of = loaded.cfg, loaded.as_of

    def line(so, delivery, completed, dispatched=None, status="A"):
        src = LineSource(so, "10", "1", "C-9", "Probe Customer", "MMP", "M", "Probe", 1, "ST", 1000.0, "INR", delivery,
                         dispatch_date=dispatched, sap_status="C" if completed else status, completed=completed,
                         delay_from_customer_week=True)
        return build_line(src, LineState(), as_of, cfg)

    done = line("PROBE-DONE", date(2026, 9, 1), True, dispatched=date(2026, 9, 15))        # completed, shipped late this month
    old_open = line("PROBE-OLD", date(2024, 8, 12), False)                                 # open since August 2024
    with_probes = replace(loaded, lines=[*loaded.lines, done, old_open])
    yield loaded, with_probes, done, old_open
    set_container(None)
    plan_lines.forget_seeding()


def ids(lines):
    return {l.line_id for l in lines}


def test_a_completed_line_is_not_in_the_planning_week_list_or_its_exports(world):
    loaded, with_probes, done, old_open = world
    f = Filters()
    page = services.list_lines(with_probes, ALL, f, None, 1, 100)
    listed = {i["lineId"] for i in page["items"]}
    assert done.line_id not in listed
    assert old_open.line_id in ids(services.listed_lines(with_probes, ALL, f, None))
    assert done.line_id not in ids(services.listed_lines(with_probes, ALL, f, None))  # the CSV and Excel rows
    assert page["total"] == services.list_lines(loaded, ALL, f, None, 1, 100)["total"] + 1  # only the old open one was added
    month = services.list_lines(with_probes, ALL, Filters(month="2026-09"), None, 1, 100)
    assert done.line_id not in {i["lineId"] for i in month["items"]}  # whatever month is selected


def test_an_old_open_line_is_listed(world):
    _, with_probes, _, old_open = world
    rows = services.listed_lines(with_probes, ALL, Filters(), None)
    assert old_open.line_id in ids(rows)


def test_a_completed_line_is_not_in_the_delays_list_or_its_exports_but_still_counts_in_the_figures(world):
    loaded, with_probes, done, old_open = world
    f = Filters()
    page = pages.delays(with_probes, ALL, f, None, None, 1, 100)
    listed = {i["lineId"] for i in page["items"]}
    assert done.line_id not in listed and old_open.line_id in listed
    assert done.line_id not in ids(pages.delay_rows_for_csv(with_probes, ALL, f, None, None, open_only=True))
    assert old_open.line_id in ids(pages.delay_rows_for_csv(with_probes, ALL, f, None, None, open_only=True))
    before = pages.delays(loaded, ALL, f, None, None, 1, 100)
    assert page["kpis"]["dispatchedLate"] == before["kpis"]["dispatchedLate"] + 1  # the completed line still counts
    assert page["kpis"]["openDelays"] == before["kpis"]["openDelays"] + 1
    assert page["total"] == before["total"] + 1


def test_figures_still_count_the_completed_line(world):
    loaded, with_probes, done, _ = world
    repo = plan_lines.repository()
    before = pages.overview(loaded, repo, ALL, None, None, None, None, management=True)
    after = pages.overview(with_probes, repo, ALL, None, None, None, None, management=True)
    assert after["cards"]["invoicedYtd"]["value"] == round(before["cards"]["invoicedYtd"]["value"] + done.value, 2)  # sales
    eff = lambda l: pages.frozen_plan(l, repo, ALL, None, None, None, None)["efficiency"]
    assert eff(with_probes)["total"]["plannedValue"] == eff(loaded)["total"]["plannedValue"]  # planned reads the frozen baselines
    cust = pages.customer_delays(with_probes, ALL, None, None, None)["kpis"]["dispatchedLate"]
    assert cust == pages.customer_delays(loaded, ALL, None, None, None)["kpis"]["dispatchedLate"] + 1
