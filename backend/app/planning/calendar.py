"""The planning calendar.

Financial year: 1 April to 31 March, named by its start year (quarters, months, targets and reports use it).
Planned weeks: ISO 8601 calendar weeks (client, 26 Nov 2026): Monday to Sunday, W1 is the week holding the first
Thursday of January, so a year has 52 or 53 weeks. A week is written (week_year, week); `week_year` is the ISO year
(the stored `planned_fy` column holds it). A week belongs to the month of its Thursday (ISO convention).
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from .. import config, data_source

IST = ZoneInfo("Asia/Kolkata")
MONTH_NAMES = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
FY_MONTHS = [4, 5, 6, 7, 8, 9, 10, 11, 12, 1, 2, 3]  # Apr .. Mar


def fy_of(d: date) -> int:
    """Start year of the fiscal year containing `d`."""
    return d.year if d.month >= 4 else d.year - 1


def fy_start(fy: int) -> date:
    return date(fy, 4, 1)


def fy_end(fy: int) -> date:
    return date(fy + 1, 3, 31)


def fy_label(fy: int) -> str:
    return f"FY {fy % 100:02d}-{(fy + 1) % 100:02d}"


def weeks_in_year(year: int) -> int:
    """52 or 53: the ISO week of 28 December is always the year's last week."""
    return date(year, 12, 28).isocalendar()[1]


weeks_in_fy = weeks_in_year  # older name; the argument is the ISO week-year


def week_of(d: date) -> tuple[int, int]:
    """(ISO year, ISO week) of a date."""
    iso = d.isocalendar()
    return iso[0], iso[1]


def week_start(year: int, week: int) -> date:
    """The Monday of the week."""
    return date.fromisocalendar(year, week, 1)


def week_end(year: int, week: int) -> date:
    """The Sunday of the week."""
    return date.fromisocalendar(year, week, 7)


def week_label(week: int) -> str:
    return f"W{week}"


def week_year_label(year: int, week: int) -> str:
    """A week with its year, e.g. W49 2026: the same week number recurs every year."""
    return f"W{week} {year}"


def short_date(d: date) -> str:
    return f"{d.day} {MONTH_NAMES[d.month - 1]}"


def week_range_label(fy: int, week: int) -> str:
    return f"{short_date(week_start(fy, week))} — {short_date(week_end(fy, week))}"


def week_full_label(fy: int, week: int) -> str:
    return f"W{week} · {week_range_label(fy, week)}"


def planned_month(year: int, week: int) -> str:
    """'YYYY-MM' of the planned week: the month of its Thursday (ISO convention)."""
    t = date.fromisocalendar(year, week, 4)
    return f"{t.year}-{t.month:02d}"


def quarter_of_month(month: int) -> int:
    """Fiscal quarter 1-4 of a calendar month number."""
    return FY_MONTHS.index(month) // 3 + 1


def quarter_months(fy: int, quarter: int) -> list[str]:
    out = []
    for m in FY_MONTHS[(quarter - 1) * 3:(quarter - 1) * 3 + 3]:
        out.append(f"{fy if m >= 4 else fy + 1}-{m:02d}")
    return out


def months_of_fy(fy: int) -> list[str]:
    return [f"{fy if m >= 4 else fy + 1}-{m:02d}" for m in FY_MONTHS]


def month_label(ym: str, long: bool = False) -> str:
    y, m = int(ym[:4]), int(ym[5:])
    return f"{MONTH_NAMES[m - 1]} {y % 100:02d}" if not long else f"{MONTH_NAMES[m - 1]} {y}"


LONG_MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
               "November", "December"]


def month_long(ym: str) -> str:
    """'October 2026'."""
    return f"{LONG_MONTHS[int(ym[5:]) - 1]} {ym[:4]}"


def add_months(ym: str, n: int) -> str:
    y, m = int(ym[:4]), int(ym[5:])
    idx = y * 12 + (m - 1) + n
    return f"{idx // 12}-{idx % 12 + 1:02d}"


def month_of(d: date) -> str:
    return f"{d.year}-{d.month:02d}"


_EPOCH = date(2000, 1, 3)  # a Monday (ISO 2000-W01)


def week_index(year: int, week: int) -> int:
    """A running week number for arithmetic across years (consecutive weeks differ by 1)."""
    return (week_start(year, week) - _EPOCH).days // 7


def week_distance(a: tuple[int, int], b: tuple[int, int]) -> int:
    """Weeks from week a to week b (b - a), across fiscal years."""
    return week_index(*b) - week_index(*a)


def next_week(year: int, week: int, n: int = 1) -> tuple[int, int]:
    return week_of(week_start(year, week) + timedelta(days=7 * n))


def week_from_index(idx: int) -> tuple[int, int]:
    return week_of(_EPOCH + timedelta(days=7 * idx))


def fy_of_week(year: int, week: int) -> int:
    """The financial year a planned week falls in (by the month it belongs to)."""
    ym = planned_month(year, week)
    return int(ym[:4]) if int(ym[5:]) >= 4 else int(ym[:4]) - 1


def freeze_date_for(ym: str) -> date:
    """The 28th of the month before `ym`: when `ym` is frozen."""
    prev = add_months(ym, -1)
    return date(int(prev[:4]), int(prev[5:]), 28)


def as_of(source: str | None = None) -> date:
    """'Today' for planning: DEMO_AS_OF for simulated sessions, the real date in India for SAP sessions."""
    source = source or data_source.current()
    if source == "simulated":
        return date.fromisoformat(config.DEMO_AS_OF)
    return datetime.now(IST).date()


def as_of_pinned(source: str | None = None) -> bool:
    return (source or data_source.current()) == "simulated"
