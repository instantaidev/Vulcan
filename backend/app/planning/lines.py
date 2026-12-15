"""Loads the plan lines of the request's data source, with the app-owned planning state merged in."""

from __future__ import annotations

import threading
from dataclasses import dataclass
from datetime import date, datetime

from .. import data_source
from . import calendar as cal
from . import bigquery_source, sap_source, simulated
from .config import PlanningConfig, get as planning_config
from .models import PlanLine, build_line

_seed_lock = threading.Lock()
_seeded: set[int] = set()  # ids of repositories already seeded with the simulated baselines


@dataclass
class Loaded:
    source: str  # simulated | sap | bigquery
    lines: list[PlanLine]
    as_of: date
    synced_at: datetime | None  # when SAP was last read; None for simulated data
    unavailable: tuple[str, ...]
    cfg: PlanningConfig
    sales: "bigquery_source.SalesDaily | None" = None  # billing totals where the source has them (bigquery)

    @property
    def currency(self) -> str | None:
        """Rupees on sources whose values are all converted (simulated, bigquery); mixed currencies elsewhere."""
        return "INR" if self.source in ("simulated", "bigquery") else None

    @property
    def by_id(self) -> dict[str, PlanLine]:
        return {l.line_id: l for l in self.lines}


def repository():
    from ..auth.container import current_container
    return current_container().planning


def ensure_seeded(repo) -> None:
    with _seed_lock:
        if id(repo) not in _seeded:
            simulated.seed_repository(repo)
            _seeded.add(id(repo))


def forget_seeding() -> None:
    """After `reset-demo` (or a new test database) the baselines must be written again."""
    with _seed_lock:
        _seeded.clear()


def load(source: str | None = None, repo=None) -> Loaded:
    source = source or data_source.current()
    repo = repo or repository()
    cfg = planning_config()
    as_of = cal.as_of(source)
    stored = repo.get_states(source)
    if source == "simulated":
        ensure_seeded(repo)
        ds = simulated.dataset()
        lines = [build_line(src, stored.get(src.line_id) or ds.states.get(src.line_id), as_of, cfg) for src in ds.lines]
        return Loaded(source, lines, as_of, None, (), cfg)
    if source == "bigquery":
        bq_lines, unavailable, built, sales = bigquery_source.load()
        lines = [build_line(src, stored.get(src.line_id), as_of, cfg, unavailable) for src in bq_lines]
        return Loaded(source, lines, as_of, built, unavailable, cfg, sales)
    sap_lines, unavailable, fetched = sap_source.load()
    lines = [build_line(src, stored.get(src.line_id), as_of, cfg, unavailable) for src in sap_lines]
    return Loaded(source, lines, as_of, fetched, unavailable, cfg)
