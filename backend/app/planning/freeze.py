"""The monthly freeze (design D10): on the 28th, next month's plan becomes the baseline that efficiency is judged against."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
from html import escape

from . import calendar as cal
from .config import get as planning_config
from .lines import Loaded
from .repository import BaselineLine, PlanningRepository


@dataclass
class FreezeResult:
    month: str
    created: bool  # False: it was already frozen and left unchanged
    lines: int
    value: float
    emails_sent: int = 0
    message: str = ""


def frozen_through(repo: PlanningRepository, source: str) -> str | None:
    months = repo.freezes(source)
    return max(months) if months else None


def cutoff_of(month: str) -> datetime:
    """The moment `month`'s plan is taken: the END of the 28th of the month before, 11:59 PM India time (client, 28 Nov
    2026; it was the start of the 28th). Everything planners save during the 28th counts."""
    d = cal.freeze_date_for(month)
    return datetime(d.year, d.month, d.day, 23, 59, 59, 999999, tzinfo=cal.IST)


def _week_number(text: str | None) -> int | None:
    return int(text[1:]) if text and text.startswith("W") and text[1:].isdigit() else (int(text) if text and text.isdigit() else None)


def planned_weeks_at(repo: PlanningRepository, loaded: Loaded, at: datetime) -> dict[str, tuple[int, int] | None]:
    """{line_id: (fy, week) or None} for every line whose planned week was edited at or after `at`: the week a user had
    saved for it at `at`, rebuilt from the audit log (the first later edit's old value), or None when no user had
    planned it yet. Lines not listed still have the week they had at `at`."""
    since = at.astimezone(timezone.utc).replace(microsecond=0).isoformat()
    first: dict[tuple[str, str], str | None] = {}
    for e in repo.planning_edits_since(loaded.source, since):
        first.setdefault((e.line_id, e.field), e.old)
    out: dict[str, tuple[int, int]] = {}
    by_id = loaded.by_id
    for line_id in {lid for lid, _ in first}:
        line = by_id.get(line_id)
        if line is None:
            continue
        week = _week_number(first[(line_id, "planned_week")]) if (line_id, "planned_week") in first else line.state.planned_week
        fy_old = first[(line_id, "planned_fy")] if (line_id, "planned_fy") in first else line.state.planned_fy
        fy = int(fy_old) if fy_old not in (None, "") else None
        if week is None or fy is None:  # not planned by anyone at that time: not part of any target
            out[line_id] = None
        else:
            out[line_id] = (fy, week)
    return out


def _user_week(line) -> tuple[int, int] | None:
    """The week a user saved for the line, or None when it only has the default (customer delivery) week."""
    st = line.state
    return (st.planned_fy, st.planned_week) if st.planned_week is not None and st.planned_fy is not None else None


def baseline_for(loaded: Loaded, month: str, repo: PlanningRepository | None = None,
                 as_planned_at: datetime | None = None) -> list[BaselineLine]:
    """The frozen list of `month`: the PENDING lines (not completed before the freeze day) that a USER planned in `month`
    (the planned week saved in plan_line_state; client, 26 Nov 2026). A line nobody has planned is never counted: no
    customer delivery week, invoice or other date stands in for a planned week.

    With `repo` and `as_planned_at`, each line's planned week is the one it had at that moment (edits made later are
    undone from the audit log), so a freeze that runs late gives the same target as one on time."""
    freeze_day = cal.freeze_date_for(month)
    then = planned_weeks_at(repo, loaded, as_planned_at) if repo is not None and as_planned_at is not None else {}
    out = []
    for l in loaded.lines:
        if l.dispatched and (l.dispatch_date is None or l.dispatch_date <= freeze_day):
            continue  # completed by the end of the freeze day: not pending, not part of next month's target
        planned = then[l.line_id] if l.line_id in then else _user_week(l)
        if planned is None:
            continue  # not planned by a user (at the cutoff)
        fy, week = planned
        if cal.planned_month(fy, week) == month:
            out.append(frozen_line(l, fy, week))
    return out


def frozen_line(l, fy: int, week: int) -> BaselineLine:
    """A line as frozen. The frozen value is the OPEN value (open qty x unit price; Dharmesh, 30 Nov 2026): what was
    supplied in earlier months is not part of this month's target. A line completed after the freeze day but before the
    freeze ran counts with all of its quantity (it was open at the cutoff). Sources without an open quantity keep the
    order value."""
    src = l.src
    if src.open_qty is None:
        open_qty, value = None, l.value
    else:
        open_qty = src.qty if l.dispatched else src.open_qty
        value = round(open_qty * src.unit_price, 2)
    ready = None if src.ready_qty is None else min(src.ready_qty, open_qty if open_qty is not None else src.qty)
    return BaselineLine(l.line_id, l.division, l.customer_id, fy, week, value, open_qty, ready, src.unit_price,
                        src.sap_status, src.order_type)


def freeze_month(repo: PlanningRepository, loaded: Loaded, month: str, by: str, force: bool = False,
                 mailer=None, auditor=None) -> FreezeResult:
    """Freeze `month`. Idempotent: an already frozen month is returned unchanged unless `force` (CLI only, audited).

    A normal freeze takes the plan as it stood at the cutoff (11:59 PM IST on the 28th), whenever it runs. `force`
    re-freezes with today's plans (a deliberate correction)."""
    existing = repo.baseline(loaded.source, month)
    if repo.freezes(loaded.source).get(month) and not force:
        return FreezeResult(month, False, len(existing), round(sum(b.value for b in existing), 2),
                            message=f"{cal.month_long(month)} is already frozen. Left unchanged.")
    lines = baseline_for(loaded, month) if force else baseline_for(loaded, month, repo, cutoff_of(month))
    now = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    repo.freeze(loaded.source, month, lines, now, by, force=force)
    total = round(sum(b.value for b in lines), 2)
    if auditor:
        auditor.record("planning_freeze_forced" if force else "planning_freeze", source=loaded.source, month=month, lines=len(lines))
    sent = send_freeze_emails(loaded, month, lines, mailer) if mailer else 0
    return FreezeResult(month, True, len(lines), total, sent,
                        f"Froze {cal.month_long(month)}: {len(lines)} lines, {format_value(total)}.")


def due_status(repo: PlanningRepository, source: str, as_of: date) -> tuple[str, bool, str]:
    """(next month to freeze, due now?, human text)."""
    nxt = cal.add_months(cal.month_of(as_of), 1)
    freeze_day = cal.freeze_date_for(nxt)
    frozen = nxt in repo.freezes(source)
    if frozen:
        return nxt, False, f"{cal.month_long(nxt)} is already frozen."
    if as_of > freeze_day:  # the cutoff is the end of the 28th: due from the 29th (India time)
        return nxt, True, f"{cal.month_long(nxt)} is due."
    return nxt, False, f"Next freeze: {freeze_day.day} {cal.MONTH_NAMES[freeze_day.month - 1]} {freeze_day.year}, " \
                       f"11:59 PM IST ({_month_name(nxt)} {nxt[:4]})"


def _month_name(ym: str) -> str:
    return cal.LONG_MONTHS[int(ym[5:]) - 1]


def freeze_due(repo: PlanningRepository, loaded: Loaded, by: str, mailer=None, auditor=None) -> FreezeResult | str:
    """Freeze next month once the 28th has ended (India time) and it is not frozen yet. Otherwise a message."""
    month, due, text = due_status(repo, loaded.source, loaded.as_of)
    if not due:
        return text
    return freeze_month(repo, loaded, month, by, mailer=mailer, auditor=auditor)


# --------------------------------------------------------------------------------------------------------- email
def format_value(rupees: float) -> str:
    if rupees >= 10_000_000:
        return f"₹{rupees / 10_000_000:.2f} Cr"
    if rupees >= 100_000:
        return f"₹{rupees / 100_000:.1f} L"
    return f"₹{rupees:,.0f}"


def division_recipients(division: str) -> list[str]:
    """notify_emails plus the enabled users whose scope covers the division. Users created by the member directory are
    real client staff: they are left out unless DIRECTORY_EMAILS_ENABLED=true."""
    from .. import config
    from ..auth.container import current_container
    c = current_container()
    out = list(planning_config().notify_emails)
    for user in c.store.users.list():
        if user.disabled or (user.source == "directory" and not config.DIRECTORY_EMAILS_ENABLED):
            continue
        persona = c.personas.get(user.persona_id)
        divisions = (user.scope or {}).get("divisions") or (persona.scope.get("divisions") if persona else None)
        if persona is not None and persona.requires_user_scope and not divisions:
            continue  # fails closed: no departments, no notices
        has_planning = persona is not None and "sales-plan" in persona.entities
        if persona is not None and persona.audience == "management":
            continue  # management gets one combined summary instead (management_recipients)
        if has_planning and (divisions is None or division in divisions) and user.email not in out:
            out.append(user.email)
    return out


def management_recipients() -> list[tuple[str, tuple[str, ...] | None]]:
    """(email, departments or None for all) of enabled management users with the planning pages (client, 28 Nov 2026:
    one combined freeze summary each, not one email per department). Directory users only when DIRECTORY_EMAILS_ENABLED."""
    from .. import config
    from ..auth.container import current_container
    c = current_container()
    out = []
    for user in c.store.users.list():
        if user.disabled or (user.source == "directory" and not config.DIRECTORY_EMAILS_ENABLED):
            continue
        persona = c.personas.get(user.persona_id)
        if persona is None or persona.audience != "management" or "sales-plan" not in persona.entities:
            continue
        divisions = (user.scope or {}).get("divisions") or persona.scope.get("divisions")
        out.append((user.email, tuple(divisions) if divisions else None))
    return out


def management_freeze_email(month: str, per_division: list[tuple[str, list[BaselineLine]]]) -> tuple[str, str, str]:
    """One summary of the whole freeze: lines and value per department, and the total."""
    label = cal.month_long(month)
    total_lines = sum(len(b) for _, b in per_division)
    total_value = sum(x.value for _, b in per_division for x in b)
    subject = f"{label} sales plan frozen: all departments"
    rows = [(name, len(b), format_value(sum(x.value for x in b))) for name, b in per_division]
    text = (f"The {label} sales plan is frozen (taken as at 11:59 PM IST on the 28th).\n\n"
            + "\n".join(f"{n}: {c} lines, {v}" for n, c, v in rows)
            + f"\n\nTotal: {total_lines} lines, {format_value(total_value)}\n\n"
            "Efficiency for this month is measured against this plan. Later re-planning does not change it.")
    html = (f"<p>The <b>{escape(label)}</b> sales plan is frozen (taken as at 11:59 PM IST on the 28th).</p>"
            "<table cellpadding='6' style='border-collapse:collapse'><tr><th align='left'>Department</th><th align='right'>Lines</th>"
            "<th align='right'>Plan value</th></tr>"
            + "".join(f"<tr><td>{escape(n)}</td><td align='right'>{c}</td><td align='right'>{escape(v)}</td></tr>" for n, c, v in rows)
            + f"<tr><td><b>Total</b></td><td align='right'><b>{total_lines}</b></td><td align='right'><b>{escape(format_value(total_value))}</b></td></tr></table>"
            "<p>Efficiency for this month is measured against this plan. Later re-planning does not change it.</p>")
    return subject, text, html


def freeze_email(division_label: str, month: str, lines: list[BaselineLine]) -> tuple[str, str, str]:
    total = sum(b.value for b in lines)
    by_customer: dict[str, float] = {}
    for b in lines:
        by_customer[b.customer_id] = by_customer.get(b.customer_id, 0.0) + b.value
    label = cal.month_long(month)
    subject = f"{label} plan frozen: {division_label}"
    text = (f"The {label} sales plan for {division_label} is frozen.\n\nLines: {len(lines)}\nPlan value: {format_value(total)}\n"
            f"Customers: {len(by_customer)}\n\nEfficiency for this month is measured against this plan. Later re-planning "
            "does not change it.")
    html = (f"<p>The <b>{escape(label)}</b> sales plan for <b>{escape(division_label)}</b> is frozen.</p>"
            f"<ul><li>Lines: {len(lines)}</li><li>Plan value: {escape(format_value(total))}</li>"
            f"<li>Customers: {len(by_customer)}</li></ul>"
            "<p>Efficiency for this month is measured against this plan. Later re-planning does not change it.</p>")
    return subject, text, html


def send_freeze_emails(loaded: Loaded, month: str, lines: list[BaselineLine], mailer) -> int:
    """One summary per division to its planners (and notify_emails), and one combined summary to each management user.
    Delivery problems never undo a freeze."""
    sent = 0
    cfg = planning_config()

    def send(to, subject, text, html):
        nonlocal sent
        try:
            result = mailer.send(to, subject, text, html)
            sent += 1 if result.sent else 0
        except Exception:  # noqa: BLE001
            pass

    per_division = []
    for division in cfg.divisions:
        mine = [b for b in lines if b.division == division.id]
        if not mine:
            continue
        per_division.append((division.id, division.label, mine))
        subject, text, html = freeze_email(division.label, month, mine)
        for to in division_recipients(division.id):
            send(to, subject, text, html)
    for to, departments in management_recipients():
        mine = [(label, b) for did, label, b in per_division if departments is None or did in departments]
        if mine:
            send(to, *management_freeze_email(month, mine))
    return sent
