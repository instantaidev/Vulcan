"""PDF of a planning screen, built on the server from the same `pages` functions and filters as the screen's GET endpoint.

Two steps: a builder turns (screen, filters, scope) into a plain `Report` (title, key figures, tables of strings), and
`render` draws that Report with ReportLab. The Report is what tests compare with the GET responses.
"""

from __future__ import annotations

import io
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas as rl_canvas
from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from .. import data_source
from . import calendar as cal
from . import pages, services
from .freeze import format_value
from .lines import Loaded
from .models import to_dict
from .services import Filters, Scope, error

SCREENS = {"sales-summary": "Sales Summary", "sales-plan": "Planning Week update", "delays": "Delay",
           "sales-overview": "Sales Overview", "reports": "Reports"}
DEFAULT_KIND = {"sales-summary": "quarter", "sales-overview": "quarter", "delays": "month", "reports": "month"}
KINDS = ("month", "quarter")
MAX_ROWS = 2000
COMPRESS = True  # tests switch this off to read the page streams

NAVY, BLUE, GREY, LINE, SOFT = "#1B2A4A", "#2F6FDE", "#5B6B80", "#DBE3EE", "#F4F7FB"
NOT_IN_SAP = "not in SAP yet"

_FONTS = Path(__file__).parent / "fonts"  # DejaVu Sans: has the rupee sign, which the built-in PDF fonts lack
pdfmetrics.registerFont(TTFont("Vulcan", str(_FONTS / "DejaVuSans.ttf")))
pdfmetrics.registerFont(TTFont("Vulcan-Bold", str(_FONTS / "DejaVuSans-Bold.ttf")))
pdfmetrics.registerFontFamily("Vulcan", normal="Vulcan", bold="Vulcan-Bold", italic="Vulcan", boldItalic="Vulcan-Bold")


# ------------------------------------------------------------------------------------------------ formatting
def inr(value: float | None) -> str:
    """Rupees with Indian digit grouping: ₹12,34,567."""
    if value is None:
        return "—"
    n = int(round(abs(value)))
    s = str(n)
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        head = re.sub(r"(\d)(?=(\d\d)+$)", r"\1,", head)
        s = f"{head},{tail}"
    return f"{'-' if value < 0 else ''}₹{s}"


def _date(iso: str | None) -> str:
    return date.fromisoformat(iso[:10]).strftime("%d %b %y") if iso else ""


def _weeks(v: float | None) -> str:
    return "—" if v is None else f"{v:g} wk"


def safe_name(*parts: str) -> str:
    """ASCII letters, digits, '_' and '-' only."""
    clean = [re.sub(r"[^A-Za-z0-9_-]+", "-", p).strip("-") for p in parts]
    return "_".join(p for p in clean if p)


# --------------------------------------------------------------------------------------------------- model
@dataclass
class Table_:
    title: str
    columns: list[str]
    rows: list[list[str]]
    aligns: list[str] = field(default_factory=list)  # "L" | "R" per column (default L)
    weights: list[float] = field(default_factory=list)  # relative column widths (default equal)
    wrap: list[bool] = field(default_factory=list)  # columns drawn as wrapping paragraphs
    total_rows: int = 0  # rows before the cap
    bold_rows: set[int] = field(default_factory=set)

    @property
    def cut(self) -> bool:
        return self.total_rows > len(self.rows)


@dataclass
class Report:
    screen: str
    title: str
    department: str
    period: str
    filters: list[tuple[str, str]]
    key_figures: list[tuple[str, str]]
    tables: list[Table_]
    as_of: str
    source: str
    notes: list[str] = field(default_factory=list)
    wide: bool = False

    @property
    def filename(self) -> str:
        return safe_name("VULCAN", self.title, self.department, self.period, self.as_of) + ".pdf"


@dataclass(frozen=True)
class Query:
    """A screen request after validation: the same parsers as the GET endpoints, so both agree on the rows."""
    screen: str | None
    kind: str | None
    division: str | None = None
    customer: str | None = None
    month: str | None = None
    q: str | None = None
    overdue: bool = False
    sort: str | None = None
    fy: int | None = None
    reason: str | None = None
    status: str | None = None
    start: str | None = None  # the rolling window start ("from")


def _text(v) -> str | None:
    return str(v).strip() or None if v not in (None, "", "all") else None


def _int(v, name: str) -> int | None:
    if v in (None, ""):
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        raise error(422, f"{name} must be a number") from None


def parse_query(screen: str | None, kind: str | None, raw: dict | None, allow_no_screen: bool = False) -> Query:
    """Validate a request. Without a screen (the old request shape) only the summary body is built, so `kind` is required."""
    if screen is None and allow_no_screen:
        if kind not in KINDS:
            raise error(422, "kind must be month or quarter")
    elif screen not in SCREENS:
        raise error(422, f"screen must be one of {', '.join(SCREENS)}")
    if kind is not None and kind not in KINDS:
        raise error(422, "kind must be month or quarter")
    if kind is None:
        kind = DEFAULT_KIND.get(screen)
    if kind is None:
        raise error(422, "kind is required for sales-plan (month or quarter)")
    raw = raw or {}
    month = pages.month_arg(raw.get("month"))
    start = pages.month_arg(raw.get("from"), "from")
    status = _text(raw.get("status"))
    if screen == "delays" and status not in (None, "open", "dispatched"):
        raise error(422, "status must be open or dispatched")
    sort = _text(raw.get("sort"))
    if sort:
        services.parse_sort(sort)  # 422 for an unknown column
    overdue = raw.get("overdue")
    return Query(screen, kind, division=_text(raw.get("division")), customer=_text(raw.get("customer")), month=month,
                 q=_text(raw.get("q")), overdue=overdue is True or str(overdue).lower() in ("1", "true"), sort=sort,
                 fy=_int(raw.get("fy"), "fy"), reason=_text(raw.get("reason")), status=status, start=start)


def filters_of(q: Query) -> Filters:
    return Filters(customer=q.customer, division=q.division, month=q.month, q=q.q, overdue=q.overdue,
                   reason=q.reason, status=q.status)


# ------------------------------------------------------------------------------------------ shared pieces
def department_of(loaded: Loaded, scope: Scope, division: str | None) -> str:
    cfg = loaded.cfg
    if division and scope.allows(division):
        return cfg.division_label(division)
    if scope.divisions:
        return " + ".join(cfg.division_label(d) for d in scope.divisions)
    return "All departments"


def period_of(loaded: Loaded, q: Query) -> str:
    anchor = q.month or cal.month_of(loaded.as_of)
    if q.kind == "quarter":
        fy = cal.fy_of(date(int(anchor[:4]), int(anchor[5:]), 1))
        return f"Q{cal.quarter_of_month(int(anchor[5:]))} {cal.fy_label(fy)}"
    return cal.month_long(anchor)


def customer_name(loaded: Loaded, customer: str | None) -> str | None:
    if not customer:
        return None
    for l in loaded.lines:
        if customer in (l.customer_id, l.customer_name):
            return l.customer_name
    return customer


def _filter_list(loaded: Loaded, q: Query, extra: list[tuple[str, str]] = ()) -> list[tuple[str, str]]:
    out = []
    if q.customer:
        out.append(("Customer", customer_name(loaded, q.customer) or q.customer))
    if q.month:
        out.append(("Month", cal.month_long(q.month)))
    if q.q:
        out.append(("Search", q.q))
    if q.overdue:
        out.append(("Only", "overdue lines"))
    return out + list(extra)


def _source_text(loaded: Loaded) -> str:
    return data_source.LABELS[loaded.source]


def _cap(rows: list, total_override: int | None = None) -> tuple[list, int]:
    total = total_override if total_override is not None else len(rows)
    return rows[:MAX_ROWS], total


def _base(loaded: Loaded, scope: Scope, q: Query) -> dict:
    return dict(screen=q.screen, title=SCREENS[q.screen], department=department_of(loaded, scope, q.division),
                period=period_of(loaded, q), as_of=loaded.as_of.isoformat(), source=_source_text(loaded))


# ---------------------------------------------------------------------------------------------- builders
def sales_summary(loaded, repo, scope, q: Query) -> Report:
    d = pages.opening(loaded, repo, scope, q.division)
    cur = d["currentMonth"]

    def frozen(t: dict) -> str:
        return inr(t["value"]) if t["frozen"] else f"Not frozen yet (freezes on {_date(t['freezesOn'])}, 11:59 PM)"

    ended = [e for e in d["efficiency"] if e["frozen"] and e["month"] < cur]
    eff = (ended[-1] if ended else d["efficiency"][0])
    shown = pages.shown_efficiency(eff)  # the figure the Opening Sheet shows (FUN-006)
    eff_text = ("Not frozen yet" if not eff["frozen"] else "—") if shown is None else f"{round(shown)}%"
    figures = [("Total Sales till date", inr(d["totalSalesTillDate"])),
               ("Total Pending Sales for the year", inr(d["totalPendingSales"])),
               ("Frozen target for current month", frozen(d["frozenTargetCurrent"])),
               ("Frozen target for Next month", frozen(d["frozenTargetNext"])),
               ("No of Delay orders", str(d["delayOrders"])),
               (f"Monthly Efficiency ({eff['label']})", eff_text)]
    tables = [
        Table_("Month [ Till End of the current financial Year ]", ["Month", "Value in Rs"],
              [[m["label"] + (" (current)" if m["month"] == cur else ""), inr(m["value"])] for m in d["months"]],
              aligns=["L", "R"], weights=[3, 3], total_rows=len(d["months"])),
        Table_("Quarterly Sales", ["Quarter", "Months", "Value in Rs"],
              [[x["label"], x["months"], inr(x["value"])] for x in d["quarters"]],
              aligns=["L", "L", "R"], weights=[1.5, 3, 3], total_rows=4),
        Table_("Monthly Efficiency", ["Month", "Efficiency"],
              [[e["label"], f"{round(pages.shown_efficiency(e))}%" if pages.shown_efficiency(e) is not None
                else ("—" if e["frozen"] else "Not frozen yet")]
               for e in d["efficiency"]], aligns=["L", "R"], weights=[3, 3], total_rows=len(d["efficiency"])),
    ]
    return Report(**_base(loaded, scope, q), filters=[("Financial year", d["fyLabel"])] + _filter_list(loaded, q),
                  key_figures=figures, tables=tables)


PLAN_COLUMNS = ["Customer", "SO No.", "Line", "Design No.", "Repeat", "Product", "Qty", "Unit", "Planned", "Status",
                "Value", "Remarks"]


def _plan_row(l: dict) -> list[str]:
    un = l["unavailableFields"]
    repeat = {"R": "Repeat", "N": "New"}.get(l["repeat"] or "", NOT_IN_SAP if "repeat" in un else "")
    return [l["customerName"], l["salesOrder"], str(l["item"]), l["designNo"] or (NOT_IN_SAP if "designNo" in un else ""),
            repeat, l["product"], f"{l['qty']:,.0f}".replace(",", ""), l["unit"] or "",
            "Not planned" if l["notPlanned"] else f"{l['plannedWeekDisplay']} ({_date(l['plannedWeekEnd'])})", l["statusLabel"], inr(l["totalPrice"]) if l["currency"] in (None, "INR") else f"{l['currency']} {l['value']:,.0f}",
            l["remarks"] or ""]


def _period_months(loaded: Loaded, q: Query) -> list[str] | None:
    """Sales Plan: the month or quarter the email button names, when the screen has no month filter of its own."""
    if q.month or q.kind is None:
        return None
    cur = cal.month_of(loaded.as_of)
    if q.kind == "month":
        return [cur]
    fy = cal.fy_of(loaded.as_of)
    return cal.quarter_months(fy, cal.quarter_of_month(int(cur[5:])))


def sales_plan_rows(loaded: Loaded, scope: Scope, q: Query, use_period: bool = True):
    rows = services.apply(services.scoped(loaded.lines, scope), filters_of(q))
    months = _period_months(loaded, q) if use_period else None
    if months:
        rows = [l for l in rows if l.planned_month in months]
    return services.sort_lines(rows, q.sort)


def sales_plan(loaded, repo, scope, q: Query, use_period: bool = True) -> Report:
    rows = sales_plan_rows(loaded, scope, q, use_period)
    s = services.summary(rows)
    shown, total = _cap([_plan_row(to_dict(l, loaded.cfg)) for l in rows], len(rows))
    months = _period_months(loaded, q) if use_period else None
    extra = [("Planned in", f"{cal.month_long(months[0])}" if months and len(months) == 1 else
              f"{cal.month_label(months[0])} to {cal.month_label(months[-1])}")] if months else []
    figures = [("Lines", str(s["lines"])), ("Total value", inr(s["value"])), ("Overdue lines", str(s["overdue"])),
               ("Complete lines", str(s["complete"]))]
    table = Table_("Planning Week update", PLAN_COLUMNS, shown, total_rows=total,
                   aligns=["L", "L", "R", "L", "L", "L", "R", "L", "L", "L", "R", "L"],
                   weights=[3, 1.7, 0.8, 1.8, 1.2, 2.8, 1, 1.3, 2.2, 1.7, 2.2, 2.8],
                   wrap=[True, False, False, True, False, True, False, False, False, True, False, True])
    return Report(**_base(loaded, scope, q), filters=_filter_list(loaded, q, extra), key_figures=figures, tables=[table], wide=True)


DELAY_COLUMNS = ["SO/Line", "Customer", "Design No.", "Planned", "Dispatched", "Late by", "Reason", "SAP status",
                 "Communication", "Remarks"]


def _delay_row(l: dict) -> list[str]:
    un = l["unavailableFields"]
    disp = _date(l["dispatchDate"]) if l["dispatchDate"] else (NOT_IN_SAP if "dispatchDate" in un else "Open")
    late = _weeks(l["lateByWeeks"]) + (f" ({l['notCounted']})" if l["notCounted"] else "")
    comm = l["communicatedWeek"] or ""
    return [f"{l['salesOrder']}/{l['item']}", l["customerName"], l["designNo"] or (NOT_IN_SAP if "designNo" in un else ""),
            "Not planned" if l["notPlanned"] else _date(l["plannedWeekEnd"]), disp, late, l["delayCategoryLabel"] or l["delayReasonLabel"] or "No reason",
            l["sapStatusLabel"] or "", comm, l["remarks"] or ""]


def delays(loaded, repo, scope, q: Query) -> Report:
    f = Filters(customer=q.customer, division=q.division, reason=q.reason, status=q.status, q=q.q)
    d = pages.delays(loaded, scope, f, q.fy, q.month, 1, 25)  # the KPIs cover every row; the page itself is not used
    rows = pages.delay_rows_for_csv(loaded, scope, f, q.fy, q.month, open_only=True)  # the PDF mirrors the page: open lines
    shown, total = _cap([_delay_row(to_dict(l, loaded.cfg)) for l in rows], len(rows))
    k = d["kpis"]
    figures = [("Open Delays", str(k["openDelays"])), ("Dispatched Late", str(k["dispatchedLate"])),
               ("Average Delay", "—" if k["averageDelay"] is None else f"{k['averageDelay']} wk"),
               ("Top Reason", k["topReason"]["label"] or "—")]
    extra = [("Up to", cal.month_long(d["month"] or cal.month_of(loaded.as_of))), ("Financial year", cal.fy_label(d["fy"]))]
    if q.reason:
        extra.append(("Delay reason", q.reason))
    if q.status:
        extra.append(("Current status", q.status))
    table = Table_("Delay register", DELAY_COLUMNS, shown, total_rows=total,
                   aligns=["L"] * 10, weights=[1.9, 3.2, 1.9, 1.6, 1.7, 2.6, 2.3, 1.8, 1.9, 3.2],
                   wrap=[False, True, True, False, False, True, True, True, False, True])
    return Report(**_base(loaded, scope, q), filters=_filter_list(loaded, q, extra), key_figures=figures, tables=[table], wide=True)


def _quarter_efficiency(x: dict) -> str:
    """A quarter's efficiency as the screens show it (FUN-006). As before, a quarter not yet frozen says so."""
    if not x["frozen"]:
        return "Not frozen yet"
    shown = pages.shown_efficiency(x, "efficiency")
    return "—" if shown is None else f"{round(shown)}%"


def sales_overview(loaded, repo, scope, q: Query) -> Report:
    d = pages.overview(loaded, repo, scope, q.fy, q.division, q.customer, q.start)
    c = d["cards"]
    yoy = c["dispatchedYtd"]["yoyPercent"]
    figures = [(f"{c['quarterTarget']['label']} Sales Target", inr(c["quarterTarget"]["plan"])),
               ("Total Sales Plan", f"{inr(c['totalPlan']['value'])} ({c['totalPlan']['label']})"),
               ("Dispatched YTD", inr(c["dispatchedYtd"]["value"]) + ("" if yoy is None else f" ({yoy:+g}% vs last year)")),
               ("Deadlines Risk", f"{c['deadlinesRisk']['count']} issues, {inr(c['deadlinesRisk']['value'])}")]
    r = d["rolling"]
    months = [m["label"] for m in r["months"]]
    roll = [[("" if x["kind"] == "customer" else "") + x["division"], x["customer"]] + [inr(v) for v in x["months"]] + [inr(x["total"])]
            for x in r["rows"]]
    bold = {i for i, x in enumerate(r["rows"]) if x["kind"] == "subtotal"}
    roll.append(["", "Grand Total"] + [inr(v) for v in r["grandTotal"]["months"]] + [inr(r["grandTotal"]["total"])])
    bold.add(len(roll) - 1)
    shown, total = _cap(roll)
    n = len(months)
    tables = [
        Table_(f"Rolling Sales Plan ({', '.join(months)})", ["Division", "Customer"] + months + ["Total"], shown,
               aligns=["L", "L"] + ["R"] * (n + 1), weights=[1.6, 3] + [2] * (n + 1), wrap=[False, True] + [False] * (n + 1),
               total_rows=total, bold_rows=bold),
        Table_("Current deadlines", ["Week", "Customer", "SO/Line", "Status", "Value"],
               [[x["week"], x["customer"], x["soLine"], x["status"]["label"] + (" (overdue)" if x["overdue"] else ""), inr(x["value"])]
                for x in d["deadlines"]], aligns=["L", "L", "L", "L", "R"], weights=[1, 3, 2, 2, 2], wrap=[False, True, False, False, False],
               total_rows=len(d["deadlines"])),
        Table_(f"{d['fyLabel']} by quarter", ["Quarter", "Plan", "Dispatched", "Efficiency"],
               [[x["label"], inr(x["plan"]), inr(x["dispatched"]), _quarter_efficiency(x)]
                for x in d["quarters"]], aligns=["L", "R", "R", "R"], weights=[1, 2, 2, 2], total_rows=4),
    ]
    extra = [("Financial year", d["fyLabel"]), ("Rolling window from", cal.month_label(d["filters"]["from"]))]
    return Report(**_base(loaded, scope, q), filters=_filter_list(loaded, q, extra), key_figures=figures, tables=tables)


def reports(loaded, repo, scope, q: Query) -> Report:
    d = pages.reports(loaded, repo, scope, q.month, q.customer, q.start)
    c = d["cards"]
    figures = [(f"Total Value {c['totalValueQuarter']['quarter']}", inr(c["totalValueQuarter"]["value"])),
               ("Dispatched this Qtr", f"{inr(c['dispatchedQuarter']['value'])} ({c['dispatchedQuarter']['achievementPercent']:g}% of plan)"),
               ("Prod. plan pending", inr(c["pendingPlan"]["value"])), ("Of which overdue", inr(c["overdue"]["value"]))]
    r = d["rolling"]
    tables = [
        Table_(f"Rolling plan for 3 months ({r['title']})", ["Month", "Lines", "Plan value", "Dispatched"],
               [[x["label"], str(x["lines"]), inr(x["planValue"]), "—" if x["dispatched"] is None else inr(x["dispatched"])] for x in r["rows"]]
               + [["Total", str(r["total"]["lines"]), inr(r["total"]["planValue"]), inr(r["total"]["dispatched"])]],
               aligns=["L", "R", "R", "R"], weights=[3, 1, 2.5, 2.5], total_rows=len(r["rows"]) + 1, bold_rows={len(r["rows"])}),
        Table_(f"Fixed plan for {cal.month_label(d['fixed']['month'])}" + ("" if d["fixed"]["frozen"] else " (not frozen yet)"),
               ["Week", "Plan", "Dispatched", "Overdue"],
               [[x["week"] + (" (current)" if x["current"] else ""), inr(x["plan"]), inr(x["dispatched"]), inr(x["overdue"])]
                for x in d["fixed"]["weeks"]], aligns=["L", "R", "R", "R"], weights=[2, 2.5, 2.5, 2.5], total_rows=len(d["fixed"]["weeks"])),
        Table_("Pending production plan by week planned", ["Week", "Value"],
               [[x["week"] + (" (current)" if x["current"] else ""), inr(x["value"])] for x in d["weekly"] if x["value"]],
               aligns=["L", "R"], weights=[2, 3], total_rows=sum(1 for x in d["weekly"] if x["value"])),
    ]
    notes = [d["fixed"]["freezeNote"]] if d["fixed"]["freezeNote"] else []
    return Report(**_base(loaded, scope, q), filters=_filter_list(loaded, q, [("Report month", d["monthLabel"])]),
                  key_figures=figures, tables=tables, notes=notes)


BUILDERS = {"sales-summary": sales_summary, "sales-plan": sales_plan, "delays": delays,
            "sales-overview": sales_overview, "reports": reports}


def build_report(loaded: Loaded, repo, scope: Scope, q: Query) -> Report:
    return BUILDERS[q.screen](loaded, repo, scope, q)


# ---------------------------------------------------------------------------------------------- rendering
def _style(name: str, size: float, **kw) -> ParagraphStyle:
    return ParagraphStyle(name, fontName=kw.pop("font", "Vulcan"), fontSize=size, leading=kw.pop("leading", size * 1.3), **kw)


class _Numbered(rl_canvas.Canvas):
    """Canvas that knows the page total, for the footer's "Page 2 of 5"."""

    footer_left = ""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._saved: list[dict] = []

    def showPage(self):
        self._saved.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        total = len(self._saved)
        for state in self._saved:
            self.__dict__.update(state)
            w, _ = self._pagesize
            self.setFont("Vulcan", 7.5)
            self.setFillColor(colors.HexColor(GREY))
            self.drawString(14 * mm, 9 * mm, self.footer_left)
            self.drawRightString(w - 14 * mm, 9 * mm, f"Page {self._pageNumber} of {total}")
            super().showPage()
        super().save()


def _table_flowables(t: Table_, width: float) -> list:
    cell = _style("cell", 7.5, leading=9.5)
    cell_r = _style("cellr", 7.5, leading=9.5, alignment=2)
    head = _style("head", 7.5, font="Vulcan-Bold", textColor=colors.HexColor(NAVY))
    head_r = _style("headr", 7.5, font="Vulcan-Bold", textColor=colors.HexColor(NAVY), alignment=2)
    aligns = t.aligns or ["L"] * len(t.columns)
    weights = t.weights or [1] * len(t.columns)
    wrap = t.wrap or [False] * len(t.columns)
    scale = width / sum(weights)
    widths = [w * scale for w in weights]
    data = [[Paragraph(escape(c.upper()), head_r if a == "R" else head) for c, a in zip(t.columns, aligns)]]
    for i, row in enumerate(t.rows):
        bold = i in t.bold_rows
        out = []
        for v, a, w in zip(row, aligns, wrap):
            txt = escape(v)
            out.append(Paragraph(f"<b>{txt}</b>" if bold else txt, cell_r if a == "R" else cell))
        data.append(out)
    if not t.rows:
        data.append([Paragraph("Nothing to show for these filters.", cell)] + [""] * (len(t.columns) - 1))
    table = Table(data, colWidths=widths, repeatRows=1)
    style = [("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(SOFT)), ("LINEBELOW", (0, 0), (-1, 0), 0.8, colors.HexColor(LINE)),
             ("LINEBELOW", (0, 1), (-1, -1), 0.3, colors.HexColor("#EEF2F7")), ("VALIGN", (0, 0), (-1, -1), "TOP"),
             ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
             ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4)]
    if not t.rows:
        style.append(("SPAN", (0, 1), (-1, 1)))
    for i in t.bold_rows:
        style.append(("BACKGROUND", (0, i + 1), (-1, i + 1), colors.HexColor("#F8FAFD")))
    table.setStyle(TableStyle(style))
    out: list = [Paragraph(escape(t.title), _style("h2", 10.5, font="Vulcan-Bold", textColor=colors.HexColor(NAVY), spaceBefore=10, spaceAfter=4)),
                 table]
    if t.cut:
        out.append(Paragraph(f"Showing the first {len(t.rows):,} of {t.total_rows:,} rows. The screen has the full list.",
                             _style("cut", 7.5, textColor=colors.HexColor("#B45309"), spaceBefore=3)))
    return out


def render(report: Report, generated: datetime | None = None) -> bytes:
    generated = generated or datetime.now(cal.IST)
    size = landscape(A4) if report.wide else A4
    margin = 14 * mm
    width = size[0] - 2 * margin
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=size, leftMargin=margin, rightMargin=margin, topMargin=margin, bottomMargin=16 * mm,
                            title=f"{report.title} - {report.department} - {report.period}", author="VULCAN", pageCompression=int(COMPRESS))
    story: list = [
        Paragraph("VULCAN", _style("brand", 9, font="Vulcan-Bold", textColor=colors.HexColor(BLUE))),
        Paragraph(escape(f"{report.title} – {report.department}"), _style("title", 17, font="Vulcan-Bold", textColor=colors.HexColor(NAVY), spaceAfter=2)),
    ]
    meta = [("Period", report.period), *report.filters, ("As of", report.as_of), ("Data", report.source),
            ("Generated", generated.strftime("%d %b %Y %H:%M IST"))]
    story.append(Paragraph(escape("   ·   ".join(f"{k}: {v}" for k, v in meta)), _style("meta", 8, textColor=colors.HexColor(GREY), spaceAfter=8)))
    if report.key_figures:
        label = _style("kl", 7.5, textColor=colors.HexColor(GREY))
        value = _style("kv", 11, font="Vulcan-Bold", textColor=colors.HexColor(NAVY), leading=14)
        per_row = 4 if report.wide else 3
        cells = [[Paragraph(escape(k.upper()), label), Paragraph(escape(v), value)] for k, v in report.key_figures]
        grid = []
        for i in range(0, len(cells), per_row):
            chunk = cells[i:i + per_row]
            grid.append([[a, b] for a, b in chunk] + [""] * (per_row - len(chunk)))
        kt = Table(grid, colWidths=[width / per_row] * per_row)
        kt.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor(LINE)), ("INNERGRID", (0, 0), (-1, -1), 0.5, colors.HexColor(LINE)),
                                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor(SOFT)), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                                ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))
        story += [kt, Spacer(1, 4)]
    for t in report.tables:
        flow = _table_flowables(t, width)
        story.append(KeepTogether(flow[:2]) if len(t.rows) <= 12 else flow[0])
        story.extend(flow[2:] if len(t.rows) <= 12 else flow[1:])
    for n in report.notes:
        story.append(Paragraph(escape(n), _style("note", 8, textColor=colors.HexColor(GREY), spaceBefore=6)))
    footer = f"VULCAN · {report.title} · {report.department} · {report.period}"

    class Canvas(_Numbered):
        footer_left = footer

    doc.build(story, canvasmaker=Canvas)
    return buf.getvalue()


@dataclass(frozen=True)
class PdfFile:
    filename: str
    data: bytes
    report: Report


def build_pdf(loaded: Loaded, repo, scope: Scope, q: Query) -> PdfFile:
    report = build_report(loaded, repo, scope, q)
    return PdfFile(report.filename, render(report), report)
