"""The ordered, checked build (design D6).

1 datasets  2 dim_department  3 staging tables  4 checks  5 copy staging over the published tables
6 views  7 refresh_log.  A failed check or query stops before step 5, so published data never changes.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from ..planning.config import PlanningConfig
from .settings import PipelineSettings

log = logging.getLogger("pipeline")
SQL_DIR = Path(__file__).resolve().parent / "sql"
FACTS = {  # published table -> (sql file, key columns)
    "fct_order_line": ("10_fct_order_line.sql", ("sales_order", "item", "schedule_line")),
    "fct_billing_line": ("20_fct_billing_line.sql", ("billing_doc", "billing_item")),
}
VIEWS = ("30_v_order_lines.sql", "40_v_sales_daily.sql", "50_v_billing_items.sql")
MIN_SHARE = 0.5  # a new build may not hold fewer than half the published rows


class BuildError(RuntimeError):
    """A build step or quality check failed. Nothing was published."""

    def __init__(self, check: str, message: str):
        super().__init__(f"{check}: {message}")
        self.check = check


@dataclass
class BuildResult:
    run_id: str
    order_rows: int = 0
    billing_rows: int = 0
    steps: list[str] = field(default_factory=list)
    empty_departments: list[str] = field(default_factory=list)  # mapped, but no order lines in this build


def _q(value: str) -> str:
    """A BigQuery string literal."""
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


def department_rows(cfg: PlanningConfig) -> list[tuple[str, str, str | None]]:
    rows = []
    for rule in cfg.department_map:
        for mrp in rule.mrp_controllers:
            for div in (rule.sap_divisions or (None,)):
                rows.append((rule.department, mrp, div))
    return rows


def dim_department_sql(settings: PipelineSettings, cfg: PlanningConfig) -> str:
    rows = department_rows(cfg)
    if not rows:
        raise BuildError("department_map", "planning.yaml maps no department, so nothing could be published.")
    structs = ",\n  ".join(
        f"STRUCT({_q(d)} AS department, {_q(m)} AS mrp_controller, "
        f"{_q(v) if v else 'CAST(NULL AS STRING)'} AS division_code)" for d, m, v in rows)
    return f"CREATE OR REPLACE TABLE `{settings.tokens['{core}']}.dim_department` AS\nSELECT * FROM UNNEST([\n  {structs}\n])"


def material_controllers_sql(cfg: PlanningConfig) -> str:
    """The `{material_controllers}` subquery: materials whose MRP controller we set ourselves (planning.yaml
    material_controller_map, e.g. the service materials -> SER). Inline, so a dry run needs no extra table."""
    rows = sorted(cfg.material_controller_map.items())
    if not rows:
        return "SELECT CAST(NULL AS STRING) AS material, CAST(NULL AS STRING) AS mrp_controller LIMIT 0"
    structs = ", ".join(f"STRUCT({_q(m)} AS material, {_q(c)} AS mrp_controller)" for m, c in rows)
    return f"SELECT * FROM UNNEST([{structs}])"


def excluded_billing_types_sql(cfg: PlanningConfig) -> str:
    """The `{excluded_billing_types}` list for `NOT IN (...)`: invoice types that are not sales (planning.yaml)."""
    return ", ".join(_q(t) for t in sorted(cfg.excluded_billing_types)) or "''"


def fact_sql(settings: PipelineSettings, cfg: PlanningConfig, file: str) -> str:
    return (settings.render(_read(file)).replace("{material_controllers}", material_controllers_sql(cfg))
            .replace("{excluded_billing_types}", excluded_billing_types_sql(cfg)))


def refresh_log_ddl(settings: PipelineSettings) -> str:
    return (f"CREATE TABLE IF NOT EXISTS `{settings.tokens['{mart}']}.refresh_log` (run_id STRING, started_at TIMESTAMP, "
            "finished_at TIMESTAMP, status STRING, order_rows INT64, billing_rows INT64, message STRING)")


def _log_sql(settings, run_id, started, status, orders, billing, message) -> str:
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    msg = _q(message[:500]) if message else "CAST(NULL AS STRING)"
    return (f"INSERT INTO `{settings.tokens['{mart}']}.refresh_log` VALUES ({_q(run_id)}, TIMESTAMP {_q(started)}, "
            f"TIMESTAMP {_q(now)}, {_q(status)}, {orders}, {billing}, {msg})")


def _read(name: str) -> str:
    return (SQL_DIR / name).read_text(encoding="utf-8")


def _count(wh, table_sql: str) -> int:
    return int(wh.query(f"SELECT COUNT(*) AS n FROM `{table_sql}`")[0]["n"])


def run_checks(wh, settings: PipelineSettings, cfg: PlanningConfig, allow_shrink: bool = False) -> tuple[dict[str, int], list[str]]:
    """Quality checks on the staging tables (design D6). Raises BuildError naming the failed check.
    Returns (rows per table, mapped departments without order lines). Such a department is reported, not an error:
    the client's list includes codes with no sales lines yet. A build where NO mapped department has lines fails.
    `allow_shrink` skips the row-count check once, for a deliberate change of what the facts hold."""
    core, rows = settings.tokens["{core}"], {}
    for table, (_, keys) in FACTS.items():
        staging = f"{core}.{table}__staging"
        key = ", '/', ".join(keys)
        r = wh.query(f"SELECT COUNT(*) AS n, COUNT(DISTINCT CONCAT({key})) AS d FROM `{staging}`")[0]
        n, d = int(r["n"]), int(r["d"])
        rows[table] = n
        if n == 0:
            raise BuildError(f"{table} has rows", "the new build is empty.")
        if n != d:
            raise BuildError(f"{table} keys are unique", f"{n - d} duplicate key(s) in {n} rows.")
        published = wh.row_count(f"{settings.core}.{table}")
        if published and n < published * MIN_SHARE and not allow_shrink:
            raise BuildError(f"{table} row count", f"{n} rows is under {int(MIN_SHARE * 100)}% of the published {published}.")
    have = {r["department"] for r in wh.query(
        f"SELECT department FROM `{core}.fct_order_line__staging` WHERE department IS NOT NULL GROUP BY department")}
    mapped = {r.department for r in cfg.department_map}
    if not mapped & have:
        raise BuildError("mapped departments have lines", "no mapped department has any order lines; check department_map.")
    empty = sorted(mapped - have)
    for dept in empty:
        log.warning("department %s has no order lines in this build (check its MRP controller code)", dept)
    return rows, empty


def dry_run(wh, settings: PipelineSettings, cfg: PlanningConfig) -> list[tuple[str, int]]:
    """Validate every build statement with BigQuery dry runs (free, changes nothing). Returns (step, bytes it would read).
    The fact and view statements read tables an earlier build created, so a first-ever build cannot be dry-run."""
    out = [("dim_department", wh.dry_run(dim_department_sql(settings, cfg)))]
    for table, (file, _) in FACTS.items():
        out.append((f"staging {table}", wh.dry_run(fact_sql(settings, cfg, file))))
    for file in VIEWS:
        out.append((f"view {file}", wh.dry_run(settings.render(_read(file)))))
    return out


def summary_sql(settings: PipelineSettings) -> str:
    """Lines per department in the dashboard view (what the app will load)."""
    return (f"SELECT department, COUNT(*) AS lines, COUNTIF(open_qty > 0) AS open_lines, "
            f"ROUND(SUM(open_value_inr) / 1e7, 2) AS open_value_cr FROM `{settings.tokens['{mart}']}.v_order_lines` "
            "GROUP BY department ORDER BY department")


def build(wh, settings: PipelineSettings, cfg: PlanningConfig, allow_shrink: bool = False) -> BuildResult:
    run_id, started = uuid.uuid4().hex[:12], datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    result = BuildResult(run_id)

    def step(name: str) -> None:
        result.steps.append(name)
        log.info("build %s: %s", run_id, name)

    published = False
    try:
        step("datasets")
        for ds in (settings.core, settings.mart):
            wh.ensure_dataset(ds)
        wh.execute(refresh_log_ddl(settings))
        step("dim_department")
        wh.execute(dim_department_sql(settings, cfg))
        for table, (file, _) in FACTS.items():
            step(f"staging {table}")
            wh.execute(fact_sql(settings, cfg, file))
        step("checks")
        counts, result.empty_departments = run_checks(wh, settings, cfg, allow_shrink)
        result.order_rows, result.billing_rows = counts["fct_order_line"], counts["fct_billing_line"]
        for table in FACTS:
            step(f"publish {table}")
            wh.copy(f"{settings.core}.{table}__staging", f"{settings.core}.{table}")
            published = True
        for file in VIEWS:
            step(f"view {file}")
            wh.execute(settings.render(_read(file)))
        step("refresh_log")
        wh.execute(_log_sql(settings, run_id, started, "success", result.order_rows, result.billing_rows, None))
        return result
    except Exception as exc:  # record the failure, then let the caller exit non-zero
        message = str(exc)
        log.error("build %s failed: %s", run_id, message)
        try:
            wh.execute(_log_sql(settings, run_id, started, "failed", result.order_rows, result.billing_rows,
                                message + (" (publication was interrupted)" if published else "")))
        except Exception:  # the log table may not exist yet if the very first step failed
            log.warning("build %s: could not record the failed run", run_id)
        raise
