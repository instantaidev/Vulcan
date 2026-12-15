import io
import time

import pytest
from pypdf import PdfReader

from app.auth.adapters.sqlite_store import SqliteStore
from app.planning import lines as plan_lines
from app.planning import pages, report_pdf as rp, services
from app.planning.repository import SqlitePlanningRepository
from app.planning.services import Filters, Scope


@pytest.fixture(scope="module")
def ctx():
    repo = SqlitePlanningRepository(SqliteStore(":memory:"))
    return plan_lines.load("simulated", repo=repo), repo


MMP = Scope(("MMP",), frozenset({"email-reports"}), "Ana")
ALL = Scope(None, frozenset({"email-reports"}), "Head")


def q(screen, kind=None, **filters):
    return rp.parse_query(screen, kind, filters)


def text_of(pdf: bytes) -> str:
    return "\n".join(p.extract_text() for p in PdfReader(io.BytesIO(pdf)).pages)


def table(report, title_part):
    return next(t for t in report.tables if title_part in t.title)


# ------------------------------------------------------------------------------------------------ parsing
def test_parse_defaults_and_validation():
    assert q("sales-summary").kind == "quarter" and q("delays").kind == "month" and q("reports").kind == "month"
    assert q("sales-plan", "month").kind == "month"
    for bad in (lambda: rp.parse_query("payroll", "month", {}), lambda: rp.parse_query("sales-plan", None, {}),
                lambda: rp.parse_query("delays", "year", {}), lambda: rp.parse_query("delays", None, {"month": "2026-13"}),
                lambda: rp.parse_query("delays", None, {"status": "weird"}), lambda: rp.parse_query("sales-plan", "month", {"sort": "nope:asc"})):
        with pytest.raises(Exception) as e:
            bad()
        assert getattr(e.value, "status_code", None) == 422


def test_unknown_filter_keys_are_ignored():
    assert q("delays", None, unknown="x", division="MMP").division == "MMP"


# ----------------------------------------------------------------------------------------------- formatting
def test_rupees_use_indian_grouping():
    assert rp.inr(1234567) == "₹12,34,567" and rp.inr(999) == "₹999" and rp.inr(100000) == "₹1,00,000"
    assert rp.inr(None) == "—" and rp.inr(-25000) == "-₹25,000"


def test_file_name_is_ascii_and_safe():
    assert rp.safe_name("VULCAN", "Planning Week update", "All departments", "Q2 FY 26-27", "2026-09-24") == \
        "VULCAN_Planning-Week-update_All-departments_Q2-FY-26-27_2026-09-24"
    assert "/" not in rp.safe_name("a/../b") and "\\" not in rp.safe_name("a\\b")
    assert all(c.isalnum() or c in "_-" for c in rp.safe_name("a b/c\\d:é€", "x"))


# -------------------------------------------------------------------------------------------- the builders
def test_sales_summary_matches_the_opening_endpoint(ctx):
    loaded, repo = ctx
    r = rp.build_report(loaded, repo, MMP, q("sales-summary", division="MMP"))
    d = pages.opening(loaded, repo, MMP, "MMP")
    figures = dict(r.key_figures)
    assert figures["Total Sales till date"] == rp.inr(d["totalSalesTillDate"])
    assert figures["Total Pending Sales for the year"] == rp.inr(d["totalPendingSales"])
    assert figures["No of Delay orders"] == str(d["delayOrders"])
    assert "Frozen target for current month" in figures and "Frozen target for Next month" in figures
    months = table(r, "Month [")
    assert [row[1] for row in months.rows] == [rp.inr(m["value"]) for m in d["months"]]
    assert [row[2] for row in table(r, "Quarterly").rows] == [rp.inr(x["value"]) for x in d["quarters"]]
    assert r.title == "Sales Summary" and r.department == "MMP"
    assert r.filename.startswith("VULCAN_Sales-Summary_MMP_") and r.filename.endswith("_2026-09-24.pdf")


def test_sales_plan_has_exactly_the_rows_of_the_lines_endpoint(ctx):
    loaded, repo = ctx
    customer = next(l.customer_name for l in loaded.lines if l.division == "GEARS")
    query = rp.parse_query("sales-plan", "month", {"division": "GEARS", "customer": customer})
    r = rp.build_report(loaded, repo, ALL, query)
    rows = services.sort_lines(services.apply(services.scoped(loaded.lines, ALL), Filters(customer=customer, division="GEARS")), None)
    t = r.tables[0]
    assert t.columns == ["Customer", "SO No.", "Line", "Design No.", "Repeat", "Product", "Qty", "Unit", "Planned", "Status",
                         "Value", "Remarks"]
    # no month filter: the "month" button restricts to the current month, a screen-less call (use_period=False) does not
    full = rp.sales_plan(loaded, repo, ALL, query, use_period=False)
    assert full.tables[0].total_rows == len(rows) and [r_[1] for r_ in full.tables[0].rows] == [l.src.sales_order for l in rows]
    assert t.total_rows == len([l for l in rows if l.planned_month == "2026-09"])


def test_sales_plan_follows_an_explicit_month_whatever_the_button(ctx):
    loaded, repo = ctx
    rows = services.apply(services.scoped(loaded.lines, MMP), Filters(month="2026-10"))
    r = rp.build_report(loaded, repo, MMP, rp.parse_query("sales-plan", "quarter", {"month": "2026-10"}))
    assert r.tables[0].total_rows == len(rows) and dict(r.key_figures)["Lines"] == str(len(rows))


def test_delays_has_the_kpis_and_every_row(ctx):
    loaded, repo = ctx
    query = q("delays", division="MMP")
    r = rp.build_report(loaded, repo, MMP, query)
    d = pages.delays(loaded, MMP, Filters(division="MMP"), None, None, 1, 25)
    rows = pages.delay_rows_for_csv(loaded, MMP, Filters(division="MMP"), None, None, open_only=True)
    assert r.tables[0].total_rows == len(rows) == d["total"] and len(r.tables[0].rows) == min(len(rows), rp.MAX_ROWS)
    assert dict(r.key_figures)["Open Delays"] == str(d["kpis"]["openDelays"])
    assert r.tables[0].columns == ["SO/Line", "Customer", "Design No.", "Planned", "Dispatched", "Late by", "Reason",
                                   "SAP status", "Communication", "Remarks"]


def test_overview_and_reports_build(ctx):
    loaded, repo = ctx
    ov = rp.build_report(loaded, repo, ALL, q("sales-overview"))
    d = pages.overview(loaded, repo, ALL, None, None, None, None)
    assert dict(ov.key_figures)["Total Sales Plan"].startswith(rp.inr(d["cards"]["totalPlan"]["value"]))
    assert ov.tables[0].rows[-1][1] == "Grand Total"
    rep = rp.build_report(loaded, repo, ALL, q("reports"))
    r = pages.reports(loaded, repo, ALL, None, None, None)
    assert dict(rep.key_figures)["Of which overdue"] == rp.inr(r["cards"]["overdue"]["value"])
    assert len(rep.tables[0].rows) == len(r["rolling"]["rows"]) + 1


def test_scope_is_enforced_when_the_request_names_another_department(ctx):
    loaded, repo = ctx
    r = rp.build_report(loaded, repo, MMP, rp.parse_query("sales-plan", "month", {"division": "GEARS", "month": "2026-09"}))
    assert r.tables[0].total_rows == 0 and r.department == "MMP"
    d = rp.build_report(loaded, repo, MMP, q("delays", division="GEARS"))
    assert d.tables[0].total_rows == 0


def test_row_cap_adds_a_note(ctx, monkeypatch):
    loaded, repo = ctx
    monkeypatch.setattr(rp, "MAX_ROWS", 10)
    r = rp.sales_plan(loaded, repo, ALL, rp.parse_query("sales-plan", "quarter", {}), use_period=False)
    t = r.tables[0]
    assert len(t.rows) == 10 and t.total_rows > 10 and t.cut
    pdf = rp.render(r)
    assert "Showing the first 10 of" in text_of(pdf) and "The screen has the full list" in text_of(pdf)


# ------------------------------------------------------------------------------------------------- the PDFs
@pytest.mark.parametrize("screen,kind", [("sales-summary", None), ("sales-plan", "month"), ("delays", None),
                                         ("sales-overview", None), ("reports", None)])
def test_each_screen_renders_a_valid_pdf(ctx, screen, kind):
    loaded, repo = ctx
    f = rp.build_pdf(loaded, repo, ALL, rp.parse_query(screen, kind, {}))
    assert f.data.startswith(b"%PDF") and f.data.rstrip().endswith(b"%%EOF") and len(f.data) > 2000
    assert f.filename.startswith("VULCAN_") and f.filename.endswith(".pdf") and f.filename.isascii()
    text = text_of(f.data)
    assert "VULCAN" in text and rp.SCREENS[screen] in text and "Page 1 of" in text and "Simulated data" in text


def test_pdf_text_carries_the_rupee_sign_and_the_known_values(ctx, monkeypatch):
    loaded, repo = ctx
    monkeypatch.setattr(rp, "COMPRESS", False)
    f = rp.build_pdf(loaded, repo, MMP, q("sales-summary", division="MMP"))
    d = pages.opening(loaded, repo, MMP, "MMP")
    text = text_of(f.data)
    assert rp.inr(d["totalSalesTillDate"]) in text and "₹" in text and "TOTAL SALES TILL DATE" in text
    assert "Quarterly Sales" in text and "Monthly Efficiency" in text and "April - May - June" in text


def test_long_table_repeats_its_header_and_numbers_the_pages(ctx):
    loaded, repo = ctx
    f = rp.PdfFile("x.pdf", rp.render(rp.sales_plan(loaded, repo, ALL, rp.parse_query("sales-plan", "quarter", {}), use_period=False)), None)
    reader = PdfReader(io.BytesIO(f.data))
    assert len(reader.pages) > 2
    for page in reader.pages[:3]:
        assert "CUSTOMER" in page.extract_text()
    assert f"Page {len(reader.pages)} of {len(reader.pages)}" in reader.pages[-1].extract_text()


def test_hostile_text_is_drawn_as_text(ctx):
    loaded, repo = ctx
    r = rp.build_report(loaded, repo, MMP, q("delays", division="MMP"))
    r.tables[0].rows.append(["<b>x</b>", "<script>alert(1)</script>", "", "", "", "", "", "", "", "a & b"])
    text = text_of(rp.render(r))
    assert "<script>alert(1)</script>" in text and "a & b" in text


def test_the_full_simulated_plan_builds_quickly(ctx):
    loaded, repo = ctx
    t0 = time.perf_counter()
    report = rp.sales_plan(loaded, repo, ALL, rp.parse_query("sales-plan", "quarter", {}), use_period=False)
    pdf = rp.render(report)
    elapsed = time.perf_counter() - t0
    assert pdf.startswith(b"%PDF") and elapsed < 3.0, f"{elapsed:.1f}s for {len(report.tables[0].rows)} rows"


# ------------------------------------------------------------------------- FUN-006: same efficiency as the screens
@pytest.mark.parametrize("rule", ["invoice-ready", "v2", "lines"])
def test_pdf_and_email_efficiency_match_the_screens(ctx, monkeypatch, rule):
    from app import config
    from app.planning import summary_email
    loaded, repo = ctx
    monkeypatch.setattr(config, "EFFICIENCY_RULE", "invoice-ready" if rule == "invoice-ready" else "v2")
    monkeypatch.setattr(config, "EFFICIENCY_V2_EMPLOYEE", rule == "v2")
    d = pages.opening(loaded, repo, MMP, "MMP")
    if rule == "invoice-ready":
        assert d["efficiencyMode"] == "invoice-ready"
    screen = {e["label"]: e for e in d["efficiency"]}

    def shown(e):  # what the Opening Sheet prints for one month
        v = e["efficiencyValue"] if d["efficiencyMode"] in ("invoice-ready", "v2") else e["value"]
        return f"{round(v)}%" if v is not None else ("—" if e["frozen"] else "Not frozen yet")

    report = rp.sales_summary(loaded, repo, MMP, q("sales-summary", division="MMP"))
    rows = table(report, "Monthly Efficiency").rows
    assert rows and all(row[1] == shown(screen[row[0]]) for row in rows)
    key = next(v for k, v in report.key_figures if k.startswith("Monthly Efficiency"))
    month = next(k for k, _ in report.key_figures if k.startswith("Monthly Efficiency")).split("(")[1].rstrip(")")
    assert key == shown(screen[month])
    # the summary email's Efficiency for a frozen month = the screen's figure for that month
    done = next(e for e in d["efficiency"] if e["frozen"] and e["month"] < d["currentMonth"])
    figures, _ = summary_email.key_figures(loaded, repo, MMP, q("sales-plan", "month", division="MMP", month=done["month"]))
    want = done["efficiencyValue"] if d["efficiencyMode"] in ("invoice-ready", "v2") else done["value"]
    assert dict(figures)["Efficiency"] == (f"{want:.0f}%" if want is not None else "not frozen yet")
    # and a quarter's email figure = the screens' quarter figure (Sales Overview quarter table)
    fy_q = pages.quarter_table(repo, loaded, MMP, "MMP", None, loaded.as_of.year if loaded.as_of.month >= 4 else loaded.as_of.year - 1,
                               pages.narrow(loaded, MMP, "MMP"))
    qfig, _ = summary_email.key_figures(loaded, repo, MMP, q("sales-plan", "quarter", division="MMP"))
    cur_q = next(x for x in fy_q if x["quarter"] == pages.cal.quarter_of_month(loaded.as_of.month))
    qwant = pages.shown_efficiency(cur_q, "efficiency")
    if d["efficiencyMode"] == "lines":
        qwant = cur_q["efficiency"] if cur_q["frozen"] else None
    assert dict(qfig)["Efficiency"] in ((f"{qwant:.0f}%",) if qwant is not None else ("not frozen yet", "0%"))
