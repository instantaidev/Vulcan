"""The automatic monthly freeze: freeze next month for the real data source once the 28th has come (design D10), plus the
daily efficiency snapshot and the month-opening ready stock. On Cloud Run, Cloud Scheduler calls
POST /api/internal/scheduled-run at 00:15 and 22:30 IST (REL-006: a background thread gets no CPU on a service that
scales to zero); locally the thread below still checks at startup and every 5 minutes. `freeze_due` is idempotent, so checking often is safe, and a freeze takes the plan as it
stood at the start of the 28th (IST) whenever it runs, so a server that was asleep on the 28th still freezes the same
target when it wakes. FREEZE_SCHEDULER=off turns it off; Cloud Scheduler can also run `python -m app.planning.cli
freeze-due --source bigquery` daily."""

from __future__ import annotations

import logging
import threading

from .. import data_source
from . import efficiency, freeze
from . import lines as plan_lines

log = logging.getLogger("planning.freeze")
CHECK_EVERY_SECONDS = 300
_run_lock = threading.Lock()  # one run at a time in this process (the thread and /api/internal/scheduled-run)
BUSY = "skipped: a scheduled run is already in progress"


def _mailer(c):
    if c.sender is not None:
        return c.sender
    from ..auth.adapters.email_senders.console import ConsoleEmailSender
    return ConsoleEmailSender()


def run_once(c, sources: list[str]) -> list[str]:
    """Freeze what is due for each source. Returns one message per source; a failure is logged, never raised.
    A run already in progress in this process makes this one return [BUSY] without doing anything."""
    if not _run_lock.acquire(blocking=False):
        return [BUSY]
    try:
        return _run(c, sources)
    finally:
        _run_lock.release()


def _run(c, sources: list[str]) -> list[str]:
    out = []
    for source in sources:
        token = data_source.bind(source)
        try:
            loaded = plan_lines.load(source, repo=c.planning)
            res = freeze.freeze_due(c.planning, loaded, "scheduler", mailer=_mailer(c), auditor=c.auditor)
            try:  # the daily state of frozen lines for efficiency; once per data build
                efficiency.snapshot(c.planning, loaded)
            except Exception as exc:  # noqa: BLE001 - a missed snapshot only leaves a gap in the history
                log.warning("Efficiency snapshot failed for %s: %s", source, exc)
            try:  # ready stock at the start of the month: efficiency counts only ready stock added during the month
                efficiency.capture_opening(c.planning, loaded)
            except Exception as exc:  # noqa: BLE001 - retried on the next check
                log.warning("Ready opening failed for %s: %s", source, exc)
            if isinstance(res, freeze.FreezeResult) and res.created:
                log.info("Freeze (%s): %s %s emails sent.", source, res.message, res.emails_sent)
            out.append(res if isinstance(res, str) else res.message)
        except Exception as exc:  # noqa: BLE001 - keep the server up; the next check retries
            log.warning("Freeze check failed for %s: %s", source, getattr(exc, "detail", exc))
            out.append(f"failed: {exc}")
        finally:
            data_source.reset(token)
    return out


class FreezeScheduler:
    def __init__(self, container, sources: list[str]):
        self._c, self._sources = container, sources
        self._stop = threading.Event()

    def start(self) -> threading.Thread:
        def loop() -> None:
            run_once(self._c, self._sources)
            while not self._stop.wait(CHECK_EVERY_SECONDS):
                run_once(self._c, self._sources)
        t = threading.Thread(target=loop, name="freeze-scheduler", daemon=True)
        t.start()
        return t

    def stop(self) -> None:
        self._stop.set()
