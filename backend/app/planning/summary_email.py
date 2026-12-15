"""The report email: a branded HTML message and an aligned plain-text twin, for the screen the button was pressed on.

HTML is tables with inline styles only (mail clients drop <style> blocks): 640 px wide, no images, no links. Every value is
escaped. The PDF of the screen travels as an attachment; this body stands on its own if the PDF is stripped.
"""

from __future__ import annotations

from datetime import date
from html import escape

from .. import data_source
from . import calendar as cal
from . import metrics as m
from . import pages, services
from .freeze import format_value
from .lines import Loaded
from .models import PlanLine
from .report_pdf import SCREENS, Query, department_of, inr as _inr, period_of
from .services import Filters, Scope

NAVY, BLUE, GREY, LINE, SOFT, AMBER = "#1B2A4A", "#2F6FDE", "#5B6B80", "#DBE3EE", "#F4F7FB", "#B45309"
FONT = "font-family:Arial,Helvetica,sans-serif;"
MAX_DELAYS = 25
DELAY_COLUMNS = ["SO/Line", "Customer", "Design No.", "Planned week", "Customer week", "Late by", "Value", "Reason"]
TEXT_WIDTHS = [14, 22, 12, 8, 8, 8, 12, 20]
NO_REASON = "No reason"


def _trunc(s: str, n: int) -> str:
    return s if len(s) <= n else s[:n - 1] + "…"


# --------------------------------------------------------------------------------------------------- data
def key_figures(loaded: Loaded, repo, scope: Scope, q: Query) -> tuple[list[tuple[str, str]], list[PlanLine]]:
    """(plan, dispatched, efficiency, open delays, value at risk) for the request's period, and the lines in scope."""
    as_of = loaded.as_of
    lines = pages.narrow(loaded, scope, q.division, q.customer)
    month = q.month or cal.month_of(as_of)
    anchor = as_of if q.kind == "quarter" and not q.month else date(int(month[:4]), int(month[5:]), 1)
    fy = cal.fy_of(anchor)
    quarter = cal.quarter_of_month(int(month[5:]) if q.month else as_of.month)
    months = cal.quarter_months(fy, quarter) if q.kind == "quarter" else [month]
    bl = pages.baselines_for(repo, loaded, months, scope, q.division, q.customer)
    plan = round(sum(m.month_plan_value(ym, lines, bl[ym]) for ym in months), 2)
    first = date(int(min(months)[:4]), int(min(months)[5:]), 1)
    ly, lm = int(max(months)[:4]), int(max(months)[5:])
    last = date.fromordinal(date(ly + (lm == 12), lm % 12 + 1, 1).toordinal() - 1)
    dispatched = pages.Sales(loaded, lines, scope, q.division, q.customer).between(first, last)
    # the same figure as the screens (FUN-006): (I - C + U) / T under the current rule
    eff = pages.period_efficiency(repo, loaded, scope, q.division, q.customer, lines, months, bl)
    figures = [("Plan", format_value(plan)), ("Dispatched", format_value(dispatched)),
               ("Efficiency", f"{eff:.0f}%" if eff is not None else "not frozen yet"),
               ("Open delays", str(len(m.open_delays(lines)))), ("Value at risk", format_value(m.value_at_risk(lines)))]
    return figures, lines


def delay_lines(loaded: Loaded, scope: Scope, q: Query) -> list[PlanLine]:
    """Open, counted delays in scope and the screen's filters, worst first (weeks late, then value)."""
    f = Filters(customer=q.customer, division=q.division, reason=q.reason, q=q.q)
    rows = services.apply(services.scoped(loaded.lines, scope), f)
    if q.screen == "delays" and q.month:
        rows = [l for l in rows if l.src.delay_from_customer_week or l.planned_month <= q.month]
    return sorted(m.open_delays(rows), key=lambda l: (-l.late_by_weeks, -l.value, l.line_id))


def _delay_cells(l: PlanLine, cfg) -> list[str]:
    labels = ", ".join(r.label for r in cfg.reasons_of(l.state.delay_reason))
    return [f"{l.src.sales_order}/{l.src.item}", l.customer_name, l.src.design_no or "—",
            "Not planned" if l.not_planned else cal.week_year_label(l.planned_fy, l.planned_week),
            cal.week_year_label(*cal.week_of(l.src.customer_delivery_date)), f"{l.late_by_weeks:g} wk", _inr(l.value),
            labels or NO_REASON]


# -------------------------------------------------------------------------------------------------- build
def build(loaded: Loaded, repo, scope: Scope, q: Query, who: str, pdf_note: str | None = None) -> tuple[str, str, str]:
    """(subject, text, html). `pdf_note` is None when the PDF is attached, else why it is not ("too large")."""
    title = SCREENS.get(q.screen, "Sales summary")
    department = department_of(loaded, scope, q.division)
    period = period_of(loaded, q)
    subject = f"{title} – {department} – {period}"
    figures, _ = key_figures(loaded, repo, scope, q)
    delays = delay_lines(loaded, scope, q)
    shown = delays[:MAX_DELAYS]
    more = len(delays) - len(shown)
    cells = [_delay_cells(l, loaded.cfg) for l in shown]
    meta = f"Requested by {who} · Data: {_source(loaded)} · As of {loaded.as_of.strftime('%d %b %Y').lstrip('0')}"
    if q.screen is None:
        footer = ""
    elif pdf_note:
        footer = pdf_note
    else:
        footer = f"The attached PDF is the {title} screen with your filters."
    more_line = f"and {more} more delay{'s' if more != 1 else ''} — see the attached PDF" if more else ""
    if more and pdf_note:
        more_line = f"and {more} more delay{'s' if more != 1 else ''}"
    return subject, _text(title, department, period, meta, figures, cells, more_line, footer), \
        _html(title, department, period, meta, figures, cells, more_line, footer)


def _source(loaded: Loaded) -> str:
    return data_source.LABELS[loaded.source]


# --------------------------------------------------------------------------------------------------- text
def _text(title, department, period, meta, figures, cells, more_line, footer) -> str:
    out = [f"{title} – {department} – {period}", meta, "", "KEY FIGURES"]
    out += [f"  {k:<14}{v}" for k, v in figures]
    out += ["", "DELAYS"]
    if not cells:
        out.append("  No open delays")
    else:
        widths = TEXT_WIDTHS
        out.append("  " + " ".join(f"{c:<{w}}" for c, w in zip(DELAY_COLUMNS, widths)).rstrip())
        for row in cells:
            out.append("  " + " ".join(f"{_trunc(c, w):<{w}}" for c, w in zip(row, widths)).rstrip())
        if more_line:
            out.append(f"  {more_line}")
    if footer:
        out += ["", footer]
    return "\n".join(out) + "\n"


# --------------------------------------------------------------------------------------------------- html
def _td(value: str, style: str = "", raw: bool = False) -> str:
    return f'<td style="{FONT}font-size:12px;padding:6px 8px;border-bottom:1px solid #EEF2F7;{style}">{value if raw else escape(value)}</td>'


def _html(title, department, period, meta, figures, cells, more_line, footer) -> str:
    figure_rows = "".join(
        f'<tr><td style="{FONT}font-size:12px;color:{GREY};padding:7px 12px;border-bottom:1px solid {LINE};">{escape(k)}</td>'
        f'<td style="{FONT}font-size:14px;font-weight:bold;color:{NAVY};padding:7px 12px;border-bottom:1px solid {LINE};text-align:right;">{escape(v)}</td></tr>'
        for k, v in figures)
    if cells:
        head = "".join(f'<th align="{"right" if c in ("Value", "Late by") else "left"}" style="{FONT}font-size:11px;color:{NAVY};background:{SOFT};'
                       f'padding:7px 8px;border-bottom:1px solid {LINE};">{escape(c)}</th>' for c in DELAY_COLUMNS)
        body = ""
        for row in cells:
            tds = []
            for i, v in enumerate(row):
                style = "text-align:right;" if i in (5, 6) else ""
                if i == 7 and v == NO_REASON:
                    style += f"color:{AMBER};background:#FEF3C7;font-weight:bold;"
                tds.append(_td(v, style))
            body += f"<tr>{''.join(tds)}</tr>"
        delays = f'<table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="border-collapse:collapse;"><tr>{head}</tr>{body}</table>'
        if more_line:
            delays += f'<p style="{FONT}font-size:12px;color:{GREY};margin:8px 0 0;">{escape(more_line)}</p>'
    else:
        delays = f'<p style="{FONT}font-size:13px;color:{GREY};margin:0;">No open delays</p>'
    foot = f'<p style="{FONT}font-size:12px;color:{GREY};margin:18px 0 0;">{escape(footer)}</p>' if footer else ""
    return (
        '<!doctype html><html><body style="margin:0;padding:0;background:#EEF2F7;">'
        '<table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background:#EEF2F7;"><tr><td align="center" style="padding:16px 8px;">'
        '<table role="presentation" width="640" cellspacing="0" cellpadding="0" style="width:640px;max-width:100%;background:#FFFFFF;border-collapse:collapse;">'
        f'<tr><td style="background:{NAVY};padding:20px 24px;"><div style="{FONT}font-size:11px;letter-spacing:1px;color:#9DB8F2;">VULCAN</div>'
        f'<div style="{FONT}font-size:20px;font-weight:bold;color:#FFFFFF;margin-top:4px;">{escape(title)}</div>'
        f'<div style="{FONT}font-size:13px;color:#D6DEEE;margin-top:4px;">{escape(department)} · {escape(period)}</div></td></tr>'
        f'<tr><td style="{FONT}font-size:12px;color:{GREY};padding:12px 24px;border-bottom:1px solid {LINE};">{escape(meta)}</td></tr>'
        f'<tr><td style="padding:16px 24px 4px;"><div style="{FONT}font-size:13px;font-weight:bold;color:{NAVY};margin-bottom:8px;">Key figures</div>'
        f'<table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="border-collapse:collapse;border:1px solid {LINE};">{figure_rows}</table></td></tr>'
        f'<tr><td style="padding:16px 24px 20px;"><div style="{FONT}font-size:13px;font-weight:bold;color:{NAVY};margin-bottom:8px;">Delays</div>{delays}{foot}</td></tr>'
        '</table></td></tr></table></body></html>')
