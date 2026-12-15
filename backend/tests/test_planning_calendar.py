from datetime import date

import pytest

from app import config, data_source
from app.planning import calendar as cal


def test_design_week():
    # 24 Sep 2026 is a Thursday in ISO week 39 (Mon 21 Sep - Sun 27 Sep)
    assert cal.week_of(date(2026, 9, 24)) == (2026, 39)
    assert cal.week_start(2026, 39) == date(2026, 9, 21) and cal.week_end(2026, 39) == date(2026, 9, 27)
    assert cal.week_range_label(2026, 39) == "21 Sep — 27 Sep"
    assert cal.week_full_label(2026, 39) == "W39 · 21 Sep — 27 Sep"
    assert cal.week_year_label(2026, 39) == "W39 2026"


def test_iso_year_boundaries():
    assert cal.week_of(date(2026, 1, 1)) == (2026, 1)  # a Thursday: W1 of 2026
    assert cal.week_of(date(2027, 1, 1)) == (2026, 53)  # a Friday: still the last week of 2026
    assert cal.week_of(date(2027, 1, 4)) == (2027, 1)
    assert cal.weeks_in_year(2026) == 53 and cal.weeks_in_year(2027) == 52
    assert cal.week_end(2026, 53) == date(2027, 1, 3)


def test_weeks_run_monday_to_sunday():
    for n in range(1, cal.weeks_in_year(2026) + 1):
        start = cal.week_start(2026, n)
        assert start.weekday() == 0 and (cal.week_end(2026, n) - start).days == 6
        assert cal.week_of(start) == (2026, n) == tuple(start.isocalendar()[:2])


def test_planned_month_is_the_month_of_the_weeks_thursday():
    # W49 2026 runs Mon 30 Nov - Sun 6 Dec: its Thursday (3 Dec) puts it in December
    assert cal.week_start(2026, 49) == date(2026, 11, 30) and cal.planned_month(2026, 49) == "2026-12"
    # W44 2026 runs Mon 26 Oct - Sun 1 Nov: Thursday 29 Oct, so October
    assert cal.planned_month(2026, 44) == "2026-10"
    assert cal.planned_month(2026, 53) == "2026-12"  # Thursday 31 Dec 2026
    assert cal.fy_of_week(2027, 2) == 2026 and cal.fy_of_week(2026, 15) == 2026 and cal.fy_of_week(2026, 13) == 2025


def test_labels():
    assert cal.fy_label(2026) == "FY 26-27" and cal.fy_label(2099) == "FY 99-00"
    assert cal.month_label("2026-09") == "Sep 26"


def test_quarters_and_months():
    assert [cal.quarter_of_month(m) for m in (4, 6, 7, 9, 10, 12, 1, 3)] == [1, 1, 2, 2, 3, 3, 4, 4]
    assert cal.quarter_months(2026, 4) == ["2027-01", "2027-02", "2027-03"]
    assert cal.months_of_fy(2026)[0] == "2026-04" and cal.months_of_fy(2026)[-1] == "2027-03"


def test_month_arithmetic_and_freeze_date():
    assert cal.add_months("2026-11", 3) == "2027-02" and cal.add_months("2026-01", -2) == "2025-11"
    assert cal.freeze_date_for("2026-10") == date(2026, 9, 28)
    assert cal.freeze_date_for("2027-01") == date(2026, 12, 28)


def test_week_distance_and_next_week():
    assert cal.week_distance((2026, 26), (2026, 29)) == 3
    assert cal.week_distance((2026, 53), (2027, 1)) == 1
    assert cal.week_distance((2025, 52), (2026, 1)) == 1  # 2025 has 52 ISO weeks
    assert cal.next_week(2026, 53) == (2027, 1) and cal.next_week(2025, 52) == (2026, 1)
    assert cal.week_from_index(cal.week_index(2026, 49)) == (2026, 49)


def test_as_of_per_source(monkeypatch):
    assert cal.as_of("simulated") == date(2026, 9, 24) and cal.as_of_pinned("simulated")
    monkeypatch.setattr(config, "DEMO_AS_OF", "2026-10-01")
    assert cal.as_of("simulated") == date(2026, 10, 1)
    assert cal.as_of("sap") == cal.datetime.now(cal.IST).date() and not cal.as_of_pinned("sap")
    token = data_source.bind("sap")
    try:
        assert not cal.as_of_pinned()
    finally:
        data_source.reset(token)
