"""Keep the in-memory copy of BigQuery current (change move-app-store-to-bigquery, D2 and D5).

Every `interval` seconds each source is asked to reload the tables whose last-modified time moved (a free metadata check).
That is how another instance's write, the CLI, the directory sync or a hand edit in BigQuery reaches the running server:
a role, department or persona change applies within about a minute, without a restart. A failing check is logged once per
streak and retried; the last good data keeps serving meanwhile.
"""

from __future__ import annotations

import logging
import threading
from typing import Callable

log = logging.getLogger("store")


class StoreRefresher:
    def __init__(self, sources: list[Callable[[], list[str]]], interval: float, on_change: Callable[[list[str]], None] | None = None):
        self._sources, self._interval, self._on_change = sources, interval, on_change
        self._stop = threading.Event()
        self._failing = False
        self._thread: threading.Thread | None = None

    def tick(self) -> list[str]:
        """One pass over every source; returns the tables reloaded."""
        changed: list[str] = []
        for source in self._sources:
            try:
                changed += source()
                self._failing = False
            except Exception as exc:  # noqa: BLE001  (BigQuery down, quota): keep serving what we have
                if not self._failing:
                    log.warning("Store refresh failed: %s. The last data keeps serving; retrying.", type(exc).__name__)
                self._failing = True
        if changed and self._on_change:
            try:
                self._on_change(changed)
            except Exception:  # noqa: BLE001
                log.exception("Store refresh hook failed")
        return changed

    def start(self) -> threading.Thread:
        def loop() -> None:
            while not self._stop.wait(self._interval):
                self.tick()
        self._thread = threading.Thread(target=loop, name="store-refresh", daemon=True)
        self._thread.start()
        return self._thread

    def stop(self) -> None:
        self._stop.set()
