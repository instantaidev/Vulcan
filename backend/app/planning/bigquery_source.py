"""Plan lines from the BigQuery warehouse (design D7-D9, D14).

The app reads only the mart views `v_order_lines` and `v_sales_daily` (never raw SAP tables), each query capped at
100 MB billed. Loaded data is reused until a newer build is published; that is detected from the published table's
metadata (free), checked at most every minute. A failed refresh keeps the last good data.

FIELD MAPPING (`map_rows`):

    LineSource field                              v_order_lines column
    --------------------------------------------  ------------------------------------------------
    sales_order, item, schedule_line              sales_order, item, schedule_line (padded SAP text, unchanged)
    customer_id, customer_name, material          customer_id, customer_name, material
    product, unit, customer_po                    description, unit, customer_po
    repeat                                        repeat_order (R repeat, N new)
    division                                      department (from planning.yaml department_map)
    qty / open_qty                                order_qty / open_qty
    unit_price                                    unit_value_inr (rupees per unit)
    currency                                      "INR" (every value is already in rupees)
    customer_delivery_date                        customer_delivery_date
    dispatch_date                                 dispatch_date, only when completed (else None)
    sap_status, completed                         sap_overall_status; completed = status 'C', or open_qty 0 (Dharmesh,
                                                  30 Nov 2026: an order list holds status A/B lines with open qty > 0,
                                                  so a delivered schedule line of a status B item is complete)
    ready_qty                                     EBEW stock of the order ITEM, split over its schedule lines (earliest
                                                  customer delivery first, at most each line's open qty): allocate_ready
    mrp_controller, order_type                    read as they are (None when empty)
    initial_status                                release_code through planning.yaml sap_release_status_map
    design_no                                     not in the warehouse: reported in unavailableFields
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timezone

from fastapi import HTTPException

from .. import config
from .config import get as planning_config
from .models import LineSource

log = logging.getLogger("bigquery")
CHECK_EVERY_SECONDS = 60  # metadata check for a new build (free); 9 Dec 2026: was 300, so pages follow a refresh within a minute
UNAVAILABLE = ("designNo",)
ORDER_COLUMNS = ("sales_order, item, schedule_line, customer_id, customer_name, department, material, description, unit, "
                 "customer_po, repeat_order, order_qty, open_qty, unit_value_inr, customer_delivery_date, dispatch_date, "
                 "sap_overall_status, release_code, ready_qty, mrp_controller, order_type")
FAILURE_MESSAGE = "SAP data could not be read from BigQuery. Please try again in a few minutes."


def item_key(sales_order: str, item: str) -> tuple[str, str]:
    """An order item as both SAP tables spell it: VBAP and VBRP pad with zeros, the line ids may not."""
    return (sales_order.strip().lstrip("0"), item.strip().lstrip("0"))


@dataclass(frozen=True)
class BillingItem:
    """Invoiced on one day for one sales order item (credit notes negative)."""
    department: str
    customer_id: str
    order_item: tuple[str, str]  # item_key(...)
    day: date
    qty: float
    total_basic: float
    net: float

    def value(self, basis: str) -> float:
        return self.net if basis == "net" else self.total_basic


@dataclass
class SalesDaily:
    """Billing totals per department and day, in rupees, for the window the view holds."""
    rows: list[tuple[str, date, float, float]] = field(default_factory=list)  # (department, day, total_basic, net)
    # invoice lines per sales order item and day (v_billing_items), for C of the efficiency formula; None when not read
    items: "list[BillingItem] | None" = None

    def total(self, start: date, end: date, departments: set[str] | None, basis: str) -> float:
        i = 3 if basis == "net" else 2
        return round(sum(r[i] for r in self.rows if start <= r[1] <= end and (departments is None or r[0] in departments)), 2)


@dataclass
class Snapshot:
    lines: list[LineSource]
    unavailable: tuple[str, ...]
    built_at: datetime
    sales: SalesDaily
    table_modified: datetime | None
    checked_at: float


_lock = threading.RLock()
_state: dict = {"snap": None}
_client_factory = None  # () -> client; injected by tests
_now = time.monotonic


def set_client_factory(factory) -> None:
    global _client_factory
    _client_factory = factory


def clear_cache() -> None:
    with _lock:
        _state["snap"] = None


def check_soon() -> None:
    """Look for a newer build on the next read instead of waiting for the 1-minute check (after a manual SAP refresh)."""
    with _lock:
        if _state["snap"] is not None:
            _state["snap"].checked_at = float("-inf")


def _num(v, default=0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _str(v) -> str:
    return "" if v is None else str(v).strip()


def map_rows(rows: list[dict]) -> list[LineSource]:
    """Pure mapping from view rows to plan lines (see the table at the top)."""
    release_map = planning_config().sap_release_status_map
    out = []
    for r in rows:
        delivery = r.get("customer_delivery_date")
        if not isinstance(delivery, date):
            continue  # a line with no delivery date cannot be planned
        open_qty = r.get("open_qty")
        status = _str(r.get("sap_overall_status")) or None
        completed = None if status is None else status == "C"  # the client's rule: SAP status ...
        if completed is False and open_qty is not None and _num(open_qty) <= 0:
            completed = True  # ... and open qty > 0 (30 Nov 2026): nothing left to ship on this schedule line
        dispatched_on = r.get("dispatch_date") if isinstance(r.get("dispatch_date"), date) else None
        if completed is False:
            dispatched_on = None  # still open in SAP (A/B) even if everything is billed
        out.append(LineSource(
            sales_order=_str(r.get("sales_order")), item=_str(r.get("item")), schedule_line=_str(r.get("schedule_line")),
            customer_id=_str(r.get("customer_id")), customer_name=_str(r.get("customer_name")) or _str(r.get("customer_id")) or "—",
            division=_str(r.get("department")), material=_str(r.get("material")),
            product=_str(r.get("description")) or _str(r.get("material")), qty=_num(r.get("order_qty")),
            unit=_str(r.get("unit")), unit_price=round(_num(r.get("unit_value_inr")), 4), currency="INR",
            customer_delivery_date=delivery, dispatch_date=dispatched_on, completed=completed,
            sap_status=status, design_no=None,
            repeat=_str(r.get("repeat_order")) or None, customer_po=_str(r.get("customer_po")) or None,
            open_qty=None if open_qty is None else _num(open_qty), delay_from_customer_week=True,
            initial_status=release_map.get(_str(r.get("release_code"))),
            ready_qty=None if r.get("ready_qty") is None else _num(r.get("ready_qty")),
            mrp_controller=_str(r.get("mrp_controller")) or None, order_type=_str(r.get("order_type")) or None))
    return allocate_ready(out)


def allocate_ready(lines: list[LineSource]) -> list[LineSource]:
    """EBEW holds finished stock per order ITEM; the view repeats it on every schedule line. Give each schedule line of an
    item at most its open quantity, earliest customer delivery date first, so the stock is counted once (design D4).
    Lines of an item with no stock figure keep None."""
    from dataclasses import replace
    groups: dict[tuple[str, str], list[int]] = {}
    for i, l in enumerate(lines):
        groups.setdefault((l.sales_order, l.item), []).append(i)
    out = list(lines)
    for idx in groups.values():
        stock = [lines[i].ready_qty for i in idx if lines[i].ready_qty is not None]
        if not stock:
            continue
        left = max(max(stock), 0.0)
        for i in sorted(idx, key=lambda i: (lines[i].customer_delivery_date, lines[i].schedule_line)):
            l = lines[i]
            open_qty = 0.0 if l.is_completed else (l.open_qty if l.open_qty is not None else l.qty)
            give = min(left, max(open_qty, 0.0))
            left -= give
            out[i] = replace(l, ready_qty=give)
    return out


def _map_sales(rows: list[dict], item_rows: list[dict] | None = None) -> SalesDaily:
    items = None if item_rows is None else [
        BillingItem(_str(r.get("department")), _str(r.get("customer_id")), item_key(_str(r.get("sales_order")), _str(r.get("sales_order_item"))),
                    r["billing_date"], _num(r.get("billed_qty")), _num(r.get("total_basic_inr")), _num(r.get("net_value_inr")))
        for r in item_rows if isinstance(r.get("billing_date"), date)]
    return SalesDaily([(_str(r["department"]), r["billing_date"], _num(r.get("total_basic_inr")), _num(r.get("net_value_inr")))
                       for r in rows if isinstance(r.get("billing_date"), date)], items)


def _billing_items(client, mart: str) -> list[dict] | None:
    """Invoice lines by order item; None (efficiency falls back to ready stock alone) while the view is missing."""
    try:
        return _query(client, "SELECT department, customer_id, sales_order, sales_order_item, billing_date, billed_qty, "
                              f"total_basic_inr, net_value_inr FROM `{mart}.v_billing_items`")
    except Exception as exc:
        log.warning("v_billing_items could not be read: %s", exc)
        return None


# ----------------------------------------------------------------------------------------------------- reading
def _client():
    if _client_factory:
        return _client_factory()
    from google.cloud import bigquery
    return bigquery.Client(project=config.BQ_PROJECT, location=config.BQ_LOCATION)


def _query(client, sql: str) -> list[dict]:
    from google.cloud import bigquery
    job = client.query(sql, job_config=bigquery.QueryJobConfig(maximum_bytes_billed=config.BQ_APP_MAX_BYTES),
                       location=config.BQ_LOCATION)
    rows = [dict(r.items()) for r in job.result()]
    warn_if_near_cap(sql, getattr(job, "total_bytes_processed", None))
    return rows


def warn_if_near_cap(sql: str, scanned: int | None) -> bool:
    """SCA-001: log `bigquery_read_near_cap` when a read scans more than BQ_APP_WARN_SHARE of BQ_APP_MAX_BYTES, so the cap
    (or the data) is dealt with before a read is refused and the dashboard is left on stale data. True when it warned."""
    if not scanned or not config.BQ_APP_MAX_BYTES:
        return False
    share = scanned / config.BQ_APP_MAX_BYTES
    if share < config.BQ_APP_WARN_SHARE:
        return False
    source = sql.split(" FROM ", 1)[-1].split()[0] if " FROM " in sql else "?"
    log.warning("bigquery_read_near_cap source=%s scanned_mb=%.1f cap_mb=%.1f share=%.0f%% (raise BQ_APP_MAX_BYTES or "
                "filter the view)", source, scanned / 1024**2, config.BQ_APP_MAX_BYTES / 1024**2, share * 100)
    return True


def _table_modified(client) -> datetime | None:
    return client.get_table(f"{config.BQ_PROJECT}.{config.BQ_CORE_DATASET}.fct_order_line").modified


def _read(client) -> Snapshot:
    mart = f"{config.BQ_PROJECT}.{config.BQ_MART_DATASET}"
    modified = _table_modified(client)
    order_rows = _query(client, f"SELECT {ORDER_COLUMNS} FROM `{mart}.v_order_lines`")
    sales_rows = _query(client, f"SELECT department, billing_date, total_basic_inr, net_value_inr FROM `{mart}.v_sales_daily`")
    log_rows = _query(client, f"SELECT MAX(finished_at) AS built FROM `{mart}.refresh_log` WHERE status = 'success'")
    built = (log_rows[0].get("built") if log_rows else None) or modified or datetime.now(timezone.utc)
    item_rows = _billing_items(client, mart)
    return Snapshot(map_rows(order_rows), UNAVAILABLE, built, _map_sales(sales_rows, item_rows), modified, _now())


def load() -> tuple[list[LineSource], tuple[str, ...], datetime, SalesDaily]:
    """(lines, unavailable fields, time of the last successful build, billing totals).

    Reads the views once, then reloads only when the published table's modified time changes (checked at most every
    minute). A failed refresh returns the last good data; with no data yet it raises 502."""
    with _lock:
        snap: Snapshot | None = _state["snap"]
        if snap and _now() - snap.checked_at < CHECK_EVERY_SECONDS:
            return snap.lines, snap.unavailable, snap.built_at, snap.sales
        try:
            client = _client()
            if snap is None or _table_modified(client) != snap.table_modified:
                snap = _read(client)
            else:
                snap.checked_at = _now()
        except Exception as exc:
            log.warning("BigQuery refresh failed: %s", exc)
            if snap is None:
                raise HTTPException(status_code=502, detail=FAILURE_MESSAGE) from None
            snap.checked_at = _now()  # do not hammer a failing service; the old data (and its age) stay
            return snap.lines, snap.unavailable, snap.built_at, snap.sales
        _state["snap"] = snap
        return snap.lines, snap.unavailable, snap.built_at, snap.sales
