"""Client feedback, Nov 2026: sort by Total Price and Delay by Week, the delivery year/month filter, the Remarks list."""

import pytest

from tests.test_planning_api import HEADERS, api, ana, client_for, get, patch  # noqa: F401 (fixtures)

OPTIONS = ["Design Release Pending", "Process Release Pending", "RM Pending", "In Process", "Under Assembly", "Under Painting",
           "Ready", "Hold", "Under Final Inspection"]


def rows(c, path, **params):
    return get(c, path, pageSize=100, **params).json()["items"]


def prices(items):
    return [round(i["totalPrice"], 2) for i in items]


# ----------------------------------------------------------------------------------------------------------- sorting
@pytest.mark.parametrize("path", ["lines", "delays"])
def test_total_price_sorts_both_ways_over_every_row(ana, path):
    desc, asc = rows(ana, path, sort="totalPrice:desc"), rows(ana, path, sort="totalPrice:asc")
    assert len(desc) > 3 and len(desc) == len(asc)
    assert prices(desc) == sorted(prices(desc), reverse=True) and prices(asc) == sorted(prices(asc))
    assert get(ana, path, sort="totalPrice:desc", pageSize=25).json()["items"][0]["totalPrice"] == max(prices(desc))


def test_delay_week_sorts_delayed_lines_first_in_both_directions(ana):
    for direction in ("asc", "desc"):
        items = rows(ana, "lines", sort=f"delayWeek:{direction}")  # the planning list holds delayed and on-time lines
        weeks = [i["lateByWeeks"] for i in items if i["isDelayed"]]
        assert weeks and weeks == sorted(weeks, reverse=direction == "desc")
        flags = [i["isDelayed"] for i in items]
        assert flags == sorted(flags, reverse=True), "not-delayed lines come after the delayed ones"
        assert not all(flags)  # there are lines of both kinds, so the test means something


def test_delays_sort_applies_to_the_export_and_bad_sorts_are_refused(ana):
    import io
    from openpyxl import load_workbook
    r = get(ana, "delays", sort="totalPrice:desc", format="xlsx")
    wb = load_workbook(io.BytesIO(r.content))
    sheet = [row for row in wb.active.iter_rows(values_only=True)]
    header = list(sheet[0])
    col = next(i for i, h in enumerate(header) if h and "Total Price" in str(h))
    values = [row[col] for row in sheet[1:] if isinstance(row[col], (int, float))]
    assert values and values == sorted(values, reverse=True)
    assert get(ana, "delays", sort="nope:asc").status_code == 422


# ------------------------------------------------------------------------------------------- delivery year / month filter
def test_delivery_date_filter_matches_a_month_a_year_and_a_day(ana):
    every = rows(ana, "lines")
    sample = every[0]["customerDeliveryDate"] if "customerDeliveryDate" in every[0] else every[0]["deliveryDate"]
    key = "customerDeliveryDate" if "customerDeliveryDate" in every[0] else "deliveryDate"
    month, year = sample[:7], sample[:4]
    in_month = rows(ana, "lines", **{"col.deliveryDate": month})
    assert in_month and all(i[key].startswith(month) for i in in_month)
    in_year = rows(ana, "lines", **{"col.deliveryDate": year})
    assert len(in_year) >= len(in_month) and all(i[key].startswith(year) for i in in_year)
    assert len(in_year) == sum(1 for i in every if i[key].startswith(year))
    assert {i["lineId"] for i in rows(ana, "lines", **{"col.deliveryDate": sample})} == {i["lineId"] for i in every if i[key] == sample}
    totals = get(ana, "lines", pageSize=100, **{"col.deliveryDate": month}).json()["totals"]["totalPrice"]
    assert totals == round(sum(i["totalPrice"] for i in in_month), 2)


@pytest.mark.parametrize("bad", ["2026-13", "26", "2026-1", "20260", "abc", "2026-12-32"])
def test_a_bad_delivery_value_matches_nothing(ana, bad):
    body = get(ana, "lines", **{"col.deliveryDate": bad}).json()
    assert body["items"] == [] and body["total"] == 0


def test_the_delays_export_follows_the_month_filter(ana):
    import io
    from openpyxl import load_workbook
    first = rows(ana, "delays")[0]
    key = "customerDeliveryDate" if "customerDeliveryDate" in first else "deliveryDate"
    month = first[key][:7]
    expected = len(rows(ana, "delays", **{"col.deliveryDate": month}))
    wb = load_workbook(io.BytesIO(get(ana, "delays", format="xlsx", **{"col.deliveryDate": month}).content))
    data = [r for r in wb.active.iter_rows(min_row=2, values_only=True) if r[0] is not None]
    assert expected > 0 and expected <= len(data) <= expected + 1  # the lines, plus a possible totals row


# --------------------------------------------------------------------------------------------------------------- remarks
def test_the_context_lists_the_remark_options_in_order(ana):
    assert get(ana, "context").json()["remarkOptions"] == OPTIONS


def test_remarks_accept_an_option_and_clearing_and_refuse_free_text(ana):
    line = rows(ana, "lines")[0]
    ok = patch(ana, line["lineId"], expectedVersion=line["version"], remarks="Under Assembly")
    assert ok.status_code == 200 and ok.json()["line"]["remarks"] == "Under Assembly"
    version = ok.json()["line"]["version"]
    bad = patch(ana, line["lineId"], expectedVersion=version, remarks="waiting for paint")
    assert bad.status_code == 422 and "Under Final Inspection" in bad.json()["detail"]
    assert get(ana, "lines", pageSize=100).json()["items"][0]["remarks"] == "Under Assembly"  # unchanged
    cleared = patch(ana, line["lineId"], expectedVersion=version, remarks="")
    assert cleared.status_code == 200 and cleared.json()["line"]["remarks"] == ""


def test_a_stored_free_text_remark_stays_visible_and_the_filter_is_exact(ana, api):
    line = rows(ana, "lines")[0]
    api.c.planning.apply_edit("simulated", line["lineId"], __import__("app.planning.models", fromlist=["LineState"]).LineState(), 0,
                              {"remarks": "awaiting drawing"}, [], "legacy", "2026-09-01T00:00:00Z")
    api.c.planning.refresh() if hasattr(api.c.planning, "refresh") else None
    from app.planning import lines as plan_lines
    plan_lines.forget_seeding()
    shown = {i["lineId"]: i["remarks"] for i in rows(ana, "lines")}
    assert shown.get(line["lineId"]) == "awaiting drawing"
    ready = patch(ana, line["lineId"], expectedVersion=1, remarks="Hold")
    assert ready.status_code == 200
    held = rows(ana, "lines", **{"col.remarks": "Hold"})
    assert held and all(i["remarks"] == "Hold" for i in held)
    assert rows(ana, "lines", **{"col.remarks": "Ho"}) == []  # exact, not a substring


# ------------------------------------------------------------------------------------- planned week month / week picker
def test_planned_week_filter_by_week_month_year_and_not_planned(ana):
    free = [i for i in rows(ana, "lines") if not i["locked"]][:3]
    assert len(free) == 3
    for line, week in zip(free, (49, 49, 50)):  # W49 and W50 2026 both have their Thursday in December
        assert patch(ana, line["lineId"], expectedVersion=line["version"], plannedFy=2026, plannedWeek=week).status_code == 200
    ids = lambda v: {i["lineId"] for i in rows(ana, "lines", **{"col.plannedWeek": v})}
    mine = {l["lineId"] for l in free}
    assert ids("2026-W49") & mine == {free[0]["lineId"], free[1]["lineId"]}
    assert all(i["plannedWeek"] == 49 and i["plannedFy"] == 2026 for i in rows(ana, "lines", **{"col.plannedWeek": "2026-W49"}))
    assert mine <= ids("2026-12") and mine <= ids("2026")
    assert all(i["plannedMonth"] == "2026-12" and not i["notPlanned"] for i in rows(ana, "lines", **{"col.plannedWeek": "2026-12"}))
    assert not (mine & ids("2026-11")) and not (mine & ids("none"))
    assert all(i["notPlanned"] for i in rows(ana, "lines", **{"col.plannedWeek": "none"}))
    assert ids("W49") >= ids("2026-W49")  # the old label filter still works
    assert get(ana, "lines", **{"col.plannedWeek": "2026-W99"}).json()["total"] == 0


def test_planned_month_filter_by_month_year_and_not_planned(ana):
    every = rows(ana, "lines")
    planned = [i for i in every if not i["notPlanned"]]
    month = planned[0]["plannedMonth"]
    in_month = rows(ana, "lines", **{"col.plannedMonth": month})
    assert in_month and all(i["plannedMonth"] == month and not i["notPlanned"] for i in in_month)
    in_year = rows(ana, "lines", **{"col.plannedMonth": month[:4]})
    assert len(in_year) >= len(in_month) and all(i["plannedMonth"].startswith(month[:4]) for i in in_year)
    assert all(i["notPlanned"] for i in rows(ana, "lines", **{"col.plannedMonth": "none"}))
    for bad in ("2026-13", "abc"):
        assert get(ana, "lines", **{"col.plannedMonth": bad}).json()["total"] == 0
