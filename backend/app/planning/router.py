"""/api/planning: scoped to the persona's divisions and the session's data source. Thin: parse, call, shape."""

from __future__ import annotations

import re
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel

from .. import data_source
from ..auth.ports import Attachment
from ..personas import Persona, current_persona
from . import calendar as cal
from . import freeze as freezing
from . import lines as plan_lines
from . import columns as column_filters
from . import data_refresh, pages, report_pdf, search as line_search, services, summary_email, xlsx_export
from .config import get as planning_config
from .services import Filters, Scope, error, multi_arg

router = APIRouter(prefix="/api/planning", tags=["planning"], dependencies=[Depends(data_source.bind_data_source)])

EMAIL_PER_HOUR = 5


def _divisions(value) -> tuple[str, ...] | None:
    """Division filter: one or several departments, each checked against planning.yaml (422 names an unknown one)."""
    return multi_arg(value, planning_config().division_ids(), "department")


def _ctx(persona: Persona):
    if "sales-plan" not in persona.entities:
        raise error(403, f"{persona.role} has no planning pages.")
    loaded = plan_lines.load()
    return loaded, plan_lines.repository(), Scope.of(persona)


def _actor(request: Request, persona: Persona):
    """(user or None, name for audit). In demo mode there is no user: the persona stands in."""
    from ..auth.container import current_container
    from ..auth.deps import user_from_session
    c = current_container()
    if c.settings.auth_mode == "local":
        user = user_from_session(request, c)
        return user, user.display_name, c
    return None, persona.name, c


def _filters(customer, division, month, q, overdue=False, reason=None, status=None) -> Filters:
    return Filters(customer=customer or None, division=division or None, month=pages.month_arg(month), q=q or None,
                   overdue=overdue, reason=reason or None, status=status or None)


def _management_only(persona: Persona) -> None:
    if persona.audience != "management":
        raise error(403, "Only management can refresh the data from SAP.")


@router.get("/data-refresh")
def get_data_refresh(persona: Persona = Depends(current_persona)):
    """Management: the "Refresh from SAP" button's state (change management-sales-plan-refinements, D10)."""
    _management_only(persona)
    repo = plan_lines.repository()
    out = data_refresh.status(repo)
    latest = out["latest"]
    if latest and latest["status"] == "done" and latest["id"] != _seen_refresh[0]:
        _seen_refresh[0] = latest["id"]
        from . import bigquery_source
        bigquery_source.check_soon()  # pick up the new build now rather than at the next 1-minute check
    return out


@router.post("/data-refresh")
def post_data_refresh(request: Request, persona: Persona = Depends(current_persona)):
    """Management: ask the SAP VM for a refresh (starting it if it sleeps). 409 while one is queued or running, or
    within 30 minutes of the last good one."""
    _management_only(persona)
    _, who, _ = _actor(request, persona)
    return data_refresh.request(plan_lines.repository(), who)


_seen_refresh = [None]


@router.get("/context")
def get_context(persona: Persona = Depends(current_persona)):
    loaded, repo, scope = _ctx(persona)
    return pages.context(loaded, repo, scope, list(persona.capabilities))


@router.get("/search")
def get_search(q: str | None = None, persona: Persona = Depends(current_persona)):
    loaded, repo, scope = _ctx(persona)
    return line_search.search(loaded, scope, q)


@router.get("/overview")
def get_overview(fy: int | None = None, division: list[str] | None = Query(None), customer: list[str] | None = Query(None),
                 from_: str | None = Query(None, alias="from"), quarter: int | None = None, format: str | None = None,
                 persona: Persona = Depends(current_persona)):
    loaded, repo, scope = _ctx(persona)
    out = pages.overview(loaded, repo, scope, fy, _divisions(division), multi_arg(customer), from_, quarter, management=True)
    if format == "xlsx":
        data = xlsx_export.build_sheets(pages.overview_sheets(out))
        return Response(data, media_type=xlsx_export.XLSX_TYPE,
                        headers={"Content-Disposition": f'attachment; filename="sales-overview-{out["fyLabel"].replace(" ", "-")}.xlsx"'})
    if format:
        raise error(422, "format must be xlsx")
    return out


_last_forced_refresh = [0.0]
REFRESH_THROTTLE_SECONDS = 15


def _refresh_plan(repo) -> None:
    """The Refresh buttons of the live blocks: re-read the planning tables now (at most every 15 s per instance)."""
    import time
    now = time.monotonic()
    if now - _last_forced_refresh[0] < REFRESH_THROTTLE_SECONDS or not hasattr(repo, "refresh"):
        return
    _last_forced_refresh[0] = now
    repo.refresh(force=True)
    from . import bigquery_source
    bigquery_source.check_soon()  # and look for a newer SAP build (after Refresh from SAP finished, 9 Dec 2026)


def _xlsx(sheets, name: str) -> Response:
    return Response(xlsx_export.build_sheets(sheets), media_type=xlsx_export.XLSX_TYPE,
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/sales-planning")
def get_sales_planning(month: list[str] | None = Query(None), division: list[str] | None = Query(None), customer: list[str] | None = Query(None),
                       refresh: bool = False, format: str | None = None, persona: Persona = Depends(current_persona)):
    """Management: Sales Planning, the live planning table of the chosen months (comma list or repeated `month`)."""
    if refresh:
        _refresh_plan(plan_lines.repository())
    loaded, repo, scope = _ctx(persona)
    out = pages.sales_planning(loaded, scope, _divisions(division), multi_arg(customer), month)
    if format == "xlsx":
        names = ["not-planned" if ym == pages.NOT_PLANNED else ym for ym in out["months"]]
        return _xlsx([pages.sales_planning_sheet(out)], f"sales-planning-{names[0]}{'-' + names[-1] if len(names) > 1 else ''}.xlsx")
    if format:
        raise error(422, "format must be xlsx")
    return {**pages.base_info(loaded), **out}


@router.get("/rolling")
def get_rolling(division: list[str] | None = Query(None), customer: list[str] | None = Query(None),
                from_: str | None = Query(None, alias="from"), refresh: bool = False, persona: Persona = Depends(current_persona)):
    """Management: the live Rolling 3-month sales plan on its own (its Refresh button)."""
    if refresh:
        _refresh_plan(plan_lines.repository())
    loaded, repo, scope = _ctx(persona)
    return {**pages.base_info(loaded), **pages.rolling_live(loaded, repo, scope, _divisions(division), multi_arg(customer), from_)}


@router.get("/sales-vs-plan")
def get_sales_vs_plan(division: list[str] | None = Query(None), customer: list[str] | None = Query(None), fy: int | None = None,
                      refresh: bool = False, persona: Persona = Depends(current_persona)):
    """Management: Sales (Invoiced) vs Sales (Planned) by month, the plan read live from the planning table (its Refresh button)."""
    if refresh:
        _refresh_plan(plan_lines.repository())
    loaded, repo, scope = _ctx(persona)
    return {**pages.base_info(loaded), **pages.sales_vs_plan(loaded, scope, _divisions(division), multi_arg(customer), fy)}


@router.get("/frozen-plan")
def get_frozen_plan(fy: int | None = None, division: list[str] | None = Query(None), customer: list[str] | None = Query(None),
                    frozenMonth: str | None = None, format: str | None = None, persona: Persona = Depends(current_persona)):
    """Management: Frozen Plan & Efficiency (frozen target, pending sales, frozen orders, efficiency by SO release status)."""
    loaded, repo, scope = _ctx(persona)
    out = pages.frozen_plan(loaded, repo, scope, fy, _divisions(division), multi_arg(customer), frozenMonth)
    if format == "xlsx":
        return _xlsx(pages.frozen_plan_sheets(out), f"frozen-plan-{out['frozenOrders']['month']}.xlsx")
    if format:
        raise error(422, "format must be xlsx")
    return out


@router.get("/opening")
def get_opening(division: str | None = None, persona: Persona = Depends(current_persona)):
    loaded, repo, scope = _ctx(persona)
    return pages.opening(loaded, repo, scope, division or None)


@router.get("/lines")
def get_lines(customer: str | None = None, division: str | None = None, month: str | None = None, q: str | None = None,
              overdue: bool = False, page: int = 1, pageSize: int = 25, sort: str | None = None, format: str | None = None,
              request: Request = None, persona: Persona = Depends(current_persona)):
    loaded, repo, scope = _ctx(persona)
    f = _filters(customer, division, month, q, overdue)
    f.columns = column_filters.parse(request.query_params)
    if format == "csv":
        rows = services.listed_lines(loaded, scope, f, sort)
        name = f"sales-plan-{f.month or 'all'}.csv"
        return Response(services.to_csv(loaded, rows), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})
    if format == "xlsx":
        rows = services.listed_lines(loaded, scope, f, sort)
        data, _ = xlsx_export.build("Sales Order Details", xlsx_export.PLANNING_COLUMNS, rows, loaded.cfg)
        return Response(data, media_type=xlsx_export.XLSX_TYPE,
                        headers={"Content-Disposition": f'attachment; filename="planning-week-update-{f.month or "all"}.xlsx"'})
    if format:
        raise error(422, "format must be csv or xlsx")
    return {**pages.base_info(loaded), **services.list_lines(loaded, scope, f, sort, page, pageSize)}


class EditIn(BaseModel):
    model_config = {"extra": "allow"}
    expectedVersion: int


@router.patch("/lines/{line_id:path}")
def patch_line(line_id: str, body: EditIn, request: Request, persona: Persona = Depends(current_persona)):
    loaded, repo, scope = _ctx(persona)
    changes = {k: v for k, v in body.model_dump().items() if k != "expectedVersion"}
    _, name, c = _actor(request, persona)
    line = services.edit_line(repo, loaded, scope, line_id, changes, body.expectedVersion, name)
    return {**pages.base_info(loaded), "line": line}


@router.get("/delays")
def get_delays(fy: int | None = None, month: str | None = None, customer: list[str] | None = Query(None),
               division: list[str] | None = Query(None),
               reason: str | None = None, status: str | None = None, q: str | None = None, page: int = 1,
               pageSize: int = 25, sort: str | None = None, format: str | None = None, needsReason: bool = False,
               excludeStock: bool = False,
               request: Request = None,
               persona: Persona = Depends(current_persona)):
    loaded, repo, scope = _ctx(persona)
    if status not in (None, "", "all", "open"):
        raise error(422, "status must be all or open (the list shows open lines only)")
    f = Filters(customer=multi_arg(customer), division=multi_arg(division),
                reason=None if reason in (None, "", "all") else reason,
                status=None if status in (None, "", "all") else status, q=q or None,
                columns=column_filters.parse(request.query_params), needs_reason=needsReason,
                exclude_customers=planning_config().stock_customers if excludeStock else ())
    if format == "csv":
        rows = pages.delay_rows_for_csv(loaded, scope, f, fy, month, open_only=True, sort=sort)
        return Response(services.to_csv(loaded, rows), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="delays-{month or "to-date"}.csv"'})
    if format == "xlsx":
        rows = pages.delay_rows_for_csv(loaded, scope, f, fy, month, open_only=True, sort=sort)
        data, _ = xlsx_export.build("Delay Order Details", xlsx_export.DELAY_COLUMNS, rows, loaded.cfg)
        return Response(data, media_type=xlsx_export.XLSX_TYPE,
                        headers={"Content-Disposition": f'attachment; filename="delay-order-details-{month or "to-date"}.xlsx"'})
    if format:
        raise error(422, "format must be csv or xlsx")
    services.check_page(page, pageSize)
    return pages.delays(loaded, scope, f, fy, month, page, pageSize, sort)


@router.get("/delays/lines")
def get_delay_lines(division: list[str] | None = Query(None), customer: list[str] | None = Query(None),
                    status: list[str] | None = Query(None), week: str | None = None, fy: int | None = None,
                    sort: str | None = None, dir: str | None = None, offset: int = 0, limit: int = 50,
                    format: str | None = None, persona: Persona = Depends(current_persona)):
    """The line-level table of Delays by Customer: sorted over every row, then paged (design D6)."""
    loaded, repo, scope = _ctx(persona)
    division, customer, status = _divisions(division), multi_arg(customer), multi_arg(status)
    if format == "xlsx":
        lines, _, _, _ = pages.delay_line_rows(loaded, scope, division, customer, fy, status, week, sort, dir)
        data = xlsx_export.build_sheets([pages.line_sheet(lines, loaded.cfg)])
        return Response(data, media_type=xlsx_export.XLSX_TYPE,
                        headers={"Content-Disposition": 'attachment; filename="delay-lines.xlsx"'})
    if format:
        raise error(422, "format must be xlsx")
    return pages.delay_lines(loaded, scope, division, customer, fy, status, week, sort, dir, offset, limit)


@router.get("/delays/by-customer")
def get_customer_delays(division: list[str] | None = Query(None), customer: list[str] | None = Query(None),
                        selected: str | None = None, fy: int | None = None, range: str | None = None,
                        status: list[str] | None = Query(None),
                        week: str | None = None, format: str | None = None,
                        persona: Persona = Depends(current_persona)):
    loaded, repo, scope = _ctx(persona)
    out = pages.customer_delays(loaded, scope, _divisions(division), multi_arg(customer), selected or None, fy,
                                range or None, multi_arg(status), week or None)
    open_lines = out.pop("_open")
    if format == "xlsx":
        sheets = pages.customer_delays_sheets(out, open_lines, loaded.cfg)
        lines, _, _, _ = pages.delay_line_rows(loaded, scope, _divisions(division), multi_arg(customer), fy, multi_arg(status),
                                               week, None, None)
        data = xlsx_export.build_sheets([*sheets, pages.line_sheet(lines, loaded.cfg)])
        return Response(data, media_type=xlsx_export.XLSX_TYPE,
                        headers={"Content-Disposition": f'attachment; filename="delays-by-customer-{out["range"]["id"]}.xlsx"'})
    if format:
        raise error(422, "format must be xlsx")
    return out


@router.get("/reports")
def get_reports(month: str | None = None, customer: str | None = None, from_: str | None = Query(None, alias="from"),
                format: str | None = None, persona: Persona = Depends(current_persona)):
    loaded, repo, scope = _ctx(persona)
    if format:
        raise error(422, "The Reports page has no download format.")
    return pages.reports(loaded, repo, scope, month, customer or None, from_)


class TableXlsxIn(BaseModel):
    """A management table as the user sees it (column filters and sort applied in the browser): the file holds exactly
    those rows. It only formats what the page already shows; it reads no data (openspec efficiency-by-value-and-qty, 7.5)."""
    title: str
    columns: list[str]
    rows: list[list[str | float | int | bool | None]]


TABLE_XLSX_MAX_ROWS, TABLE_XLSX_MAX_COLUMNS, TABLE_XLSX_MAX_CELL = 20_000, 40, 1_000


@router.post("/table-xlsx")
def table_xlsx(body: TableXlsxIn, persona: Persona = Depends(current_persona)):
    if not body.columns or len(body.columns) > TABLE_XLSX_MAX_COLUMNS or len(body.rows) > TABLE_XLSX_MAX_ROWS:
        raise error(422, "The table is too large to export.")
    cut = lambda v: v[:TABLE_XLSX_MAX_CELL] if isinstance(v, str) else v
    rows = [[cut(v) for v in r[:len(body.columns)]] for r in body.rows]
    title = "".join(ch for ch in body.title if ch.isalnum() or ch in " -_")[:31].strip() or "Table"
    return _xlsx([(title, [cut(c) for c in body.columns], rows)], f"{title.replace(' ', '-').lower()}.xlsx")


class SummaryIn(BaseModel):
    kind: str | None = None  # month | quarter; per-screen default, required for sales-plan
    screen: str | None = None  # sales-summary | sales-plan | delays | sales-overview | reports; none = body only
    filters: dict = {}


MAX_PDF_BYTES = 8 * 1024 * 1024  # stays under Gmail's 25 MB limit with encoding overhead
PDF_TOO_LARGE = "The PDF was too large to attach. Open the screen for the full list."


@router.post("/email-summary", status_code=202)
def email_summary(body: SummaryIn, request: Request, persona: Persona = Depends(current_persona)):
    if "email-reports" not in persona.capabilities:
        raise error(403, "You cannot email reports (needs the email-reports capability).")
    query = report_pdf.parse_query(body.screen, body.kind, body.filters, allow_no_screen=True)
    user, name, c = _actor(request, persona)
    key = f"planning:email:{user.id if user else persona.id}"
    if c.limiter.count(key, 3600) >= EMAIL_PER_HOUR:
        raise HTTPException(429, "Too many summaries requested. Try again later.", headers={"Retry-After": "600"})
    c.limiter.hit(key, 3600)
    loaded, repo, scope = _ctx(persona)
    attachments, note, size = [], None, 0
    if query.screen:  # one PDF per request: every recipient gets the same bytes
        pdf = report_pdf.build_pdf(loaded, repo, scope, query)
        if len(pdf.data) > MAX_PDF_BYTES:
            note = PDF_TOO_LARGE
        else:
            attachments, size = [Attachment(pdf.filename, "application/pdf", pdf.data)], len(pdf.data)
    subject, text, html = summary_email.build(loaded, repo, scope, query, name, note)
    recipients = ([user.email] if user else []) + [e for e in planning_config().notify_emails if not user or e != user.email]
    mailer = c.sender
    if mailer is None:
        from ..auth.adapters.email_senders.console import ConsoleEmailSender
        mailer = ConsoleEmailSender()
    targets = recipients or ["demo-user (no email address in demo mode)"]
    sent = [t for t in targets if mailer.send(t, subject, text, html, attachments=attachments).sent]
    c.auditor.record("planning_summary_emailed", user_id=user.id if user else None, kind=query.kind, screen=query.screen,
                     attachmentBytes=size, recipients=len(sent))
    if not sent:
        raise error(502, "The summary could not be sent. Try again.")
    who = ", ".join(sent)
    return {"message": f"Sent to {who} with the PDF attached" if attachments else f"Summary sent to {who}", "recipients": sent}


class FreezeIn(BaseModel):
    month: str | None = None


@router.post("/freeze")
def post_freeze(body: FreezeIn, request: Request, persona: Persona = Depends(current_persona)):
    user, name, c = _actor(request, persona)
    if user is None or not user.is_admin:
        raise error(403, "Only an administrator can freeze a month.")
    loaded, repo, scope = _ctx(persona)
    mailer = c.sender
    if mailer is None:
        from ..auth.adapters.email_senders.console import ConsoleEmailSender
        mailer = ConsoleEmailSender()
    month = pages.month_arg(body.month)
    if month:
        res = freezing.freeze_month(repo, loaded, month, user.display_name, mailer=mailer, auditor=c.auditor)
    else:
        res = freezing.freeze_due(repo, loaded, user.display_name, mailer=mailer, auditor=c.auditor)
        if isinstance(res, str):
            return {**pages.base_info(loaded), "frozen": False, "message": res}
    return {**pages.base_info(loaded), "frozen": res.created, "month": res.month, "lines": res.lines, "value": res.value,
            "emailsSent": res.emails_sent, "message": res.message}
