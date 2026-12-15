"""Planning administration:  python -m app.planning.cli <command>   (run from backend/)

  freeze --month YYYY-MM [--force] [--no-email] [--source simulated|sap|bigquery]
                                                              freeze a month now (--force re-freezes: audited;
                                                              --no-email stores the baseline and sends nothing)
  freeze-due [--source ...]                                   freeze next month if today is the 28th or later
  reset-demo                                                  delete simulated edits and baselines, reseed
  efficiency compare --month YYYY-MM [--xlsx FILE] [--source ...]
                                                              old (on-time lines) vs new (value / quantity)
                                                              efficiency, per department and line (read-only)
  efficiency backfill --month YYYY-MM --capture FILE [--source ...]
                                                              fill the freeze-day quantities of a month frozen
                                                              before they were kept (only empty fields)
  efficiency snapshot [--source ...]                          record today's state of the running frozen months
  efficiency opening [--source ...]                           take the ready stock at the start of this month (once)
  efficiency schema                                           add the new columns / tables to the BigQuery store

Cloud Scheduler (later): call `freeze-due` daily at 06:00 IST. It is idempotent, so running it every day is safe.
"""

from __future__ import annotations

import argparse
import sys

from .. import data_source
from ..auth.container import Container, current_container
from . import freeze, simulated
from . import lines as plan_lines
from .services import error  # noqa: F401  (re-export for tests)


SOURCES = list(data_source.LABELS)


def _mailer(c: Container):
    if c.sender is not None:
        return c.sender
    from ..auth.adapters.email_senders.console import ConsoleEmailSender
    return ConsoleEmailSender()


def run(argv: list[str], container: Container | None = None, out=print) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.planning.cli", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("freeze")
    f.add_argument("--month", required=True, help="YYYY-MM")
    f.add_argument("--force", action="store_true")
    f.add_argument("--no-email", action="store_true", help="store the baseline without emailing anyone")
    f.add_argument("--source", default="simulated", choices=SOURCES)
    d = sub.add_parser("freeze-due")
    d.add_argument("--source", default="simulated", choices=SOURCES)
    sub.add_parser("reset-demo")
    e = sub.add_parser("efficiency")
    e.add_argument("action", choices=["compare", "backfill", "snapshot", "opening", "schema"])
    e.add_argument("--month", help="YYYY-MM")
    e.add_argument("--xlsx", help="write the comparison to this Excel file")
    e.add_argument("--capture", help="JSON of quantities captured after the freeze (backfill)")
    e.add_argument("--source", default="simulated", choices=SOURCES)
    args = parser.parse_args(argv)
    c = container or current_container()
    repo = c.planning

    try:
        if args.cmd == "reset-demo":
            repo.reset("simulated")
            plan_lines.forget_seeding()
            simulated.seed_repository(repo)
            plan_lines.ensure_seeded(repo)
            out(f"Simulated planning data reset: edits and baselines removed, "
                f"{len(repo.freezes('simulated'))} months re-frozen (Apr 2025 - Sep 2026).")
            return 0
        if args.cmd == "efficiency" and args.action == "schema":
            backend = getattr(repo, "b", None)
            if backend is None or not hasattr(backend, "ensure_added_columns"):
                out("The planning store is not BigQuery: nothing to do (SQLite adds the columns by itself).")
                return 0
            backend.ensure_schema()
            out("BigQuery store: plan_baselines quantity columns, plan_line_daily and plan_ready_open are in place.")
            return 0
        token = data_source.bind(args.source)
        try:
            loaded = plan_lines.load(args.source, repo=repo)
            if args.cmd == "efficiency":
                return _efficiency(args, repo, loaded, out)
            if args.cmd == "freeze":
                from .pages import month_arg
                month = month_arg(args.month)
                res = freeze.freeze_month(repo, loaded, month, "cli", force=args.force,
                                         mailer=None if args.no_email else _mailer(c), auditor=c.auditor)
                out(res.message)
                if res.created:
                    out("No emails sent (--no-email)." if args.no_email else f"{res.emails_sent} summary emails sent.")
            else:
                res = freeze.freeze_due(repo, loaded, "cli", mailer=_mailer(c), auditor=c.auditor)
                out(res if isinstance(res, str) else res.message)
        finally:
            data_source.reset(token)
        return 0
    except Exception as exc:  # noqa: BLE001 - a CLI prints the readable message and exits non-zero
        detail = getattr(exc, "detail", None) or str(exc)
        print(f"error: {detail if isinstance(detail, str) else detail.get('message', detail)}", file=sys.stderr)
        return 2


def _efficiency(args, repo, loaded, out) -> int:
    from . import efficiency
    from .pages import month_arg
    if args.action == "snapshot":
        out(f"{efficiency.snapshot(repo, loaded, force=True)} frozen lines recorded.")
        return 0
    if args.action == "opening":
        from . import calendar as cal
        month = cal.month_of(loaded.as_of)
        taken = efficiency.capture_opening(repo, loaded)
        rows = repo.ready_open(loaded.source, month) or []
        out(f"Ready stock at the start of {month}: {len(rows)} lines, {sum(r.value for r in rows):,.2f}"
            + ("" if taken else " (already taken earlier; unchanged)."))
        return 0
    if not args.month:
        out("--month is required.")
        return 2
    month = month_arg(args.month)
    if not repo.freezes(loaded.source).get(month):
        out(f"{month} is not frozen.")
        return 2
    if args.action == "backfill":
        if not args.capture:
            out("--capture is required.")
            return 2
        n = efficiency.backfill(repo, loaded.source, month, efficiency.load_capture(args.capture))
        out(f"{month}: freeze-day quantities filled on {n} lines.")
        return 0
    rows, totals = efficiency.compare(repo, loaded, month)
    for t in totals:
        out(f"{t['division']:<6} lines {t['lines']:>4}  old {t['oldPct'] if t['oldPct'] is not None else '—':>5}%  "
            f"by value {t['valuePct'] if t['valuePct'] is not None else '—':>5}%  by qty {t['qtyPct'] if t['qtyPct'] is not None else '—':>5}%  "
            f"differ {t['differences']}")
    if args.xlsx:
        from pathlib import Path
        Path(args.xlsx).write_bytes(efficiency.compare_workbook(rows, totals))
        out(f"Written {args.xlsx}")
    return 0


def main() -> None:
    sys.exit(run(sys.argv[1:]))


if __name__ == "__main__":
    main()
