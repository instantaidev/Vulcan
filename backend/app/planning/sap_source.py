"""Plan lines from the SAP connector (design D12), read through the existing OData client (API key, 60 s cache).

FIELD MAPPING, verified against the sandbox $metadata of API_SALES_ORDER_SRV on 2026-10-20:

    plan line field            SAP service / entity / field
    -------------------------  --------------------------------------------------------------------------------
    salesOrder, item           A_SalesOrderItem.SalesOrder, SalesOrderItem
    scheduleLine               A_SalesOrderScheduleLine.ScheduleLine           ($expand=to_ScheduleLine)
    customerId                 A_SalesOrder.SoldToParty                         ($expand=to_SalesOrder)
    customerName               = SoldToParty (the name needs another service: shown as the id until it is added)
    division                   A_SalesOrder.OrganizationDivision -> planning.yaml sap_division_map (raw code if unmapped)
                               NOTE: the division is on the HEADER, not on A_SalesOrderItem
    material, product          A_SalesOrderItem.Material, SalesOrderItemText
    qty                        A_SalesOrderScheduleLine.ScheduleLineOrderQuantity (else RequestedQuantity)
    unit                       A_SalesOrderItem.RequestedQuantityUnit
    unitPrice, value           A_SalesOrderItem.NetAmount / RequestedQuantity;  value = qty x unitPrice
    currency                   A_SalesOrderItem.TransactionCurrency (kept, never converted)
    customerDeliveryDate       ScheduleLine.RequestedDeliveryDate (else ConfirmedDeliveryDate, else header CreationDate)
    sapStatus                  A_SalesOrderItem.DeliveryStatus  (A open, B partly, C delivered)
    dispatchDate               API_OUTBOUND_DELIVERY_SRV_0002 / A_OutbDeliveryItem (ReferenceSDDocument,
                               ReferenceSDDocumentItem, ActualGoodsMovementDate). THE SANDBOX ANSWERS 403 FOR THIS
                               SERVICE: dispatchDate stays null and is reported in unavailableFields.
    customerPo                 A_SalesOrder.PurchaseOrderByCustomer (header); null when the order has none
    designNo, repeat           not in SAP (probably customer-specific fields): null, reported in unavailableFields

What the sandbox lacks: the client's planning fields (planned week, status, remarks, reasons), design numbers, real
divisions and customer names. Planning edits still work in SAP mode: they are stored here, per source.
At most 3 OData calls per refresh (lines; deliveries; nothing else), cached for 60 seconds.
"""

from __future__ import annotations

import threading
import time
from datetime import date, datetime, timezone

from fastapi import HTTPException

from ..sap_client import CACHE_TTL_SECONDS, odata_get, parse_sap_date
from .config import get as planning_config
from .models import LineSource

SALES_SERVICE = "API_SALES_ORDER_SRV"
DELIVERY_SERVICE = "API_OUTBOUND_DELIVERY_SRV_0002"
POOL = 1000
ITEM_SELECT = ["SalesOrder", "SalesOrderItem", "Material", "SalesOrderItemText", "RequestedQuantity", "RequestedQuantityUnit",
               "NetAmount", "TransactionCurrency", "DeliveryStatus",
               "to_ScheduleLine/ScheduleLine", "to_ScheduleLine/RequestedDeliveryDate", "to_ScheduleLine/ConfirmedDeliveryDate",
               "to_ScheduleLine/ScheduleLineOrderQuantity", "to_ScheduleLine/DeliveredQtyInOrderQtyUnit",
               "to_SalesOrder/SoldToParty", "to_SalesOrder/OrganizationDivision", "to_SalesOrder/CreationDate",
               "to_SalesOrder/PurchaseOrderByCustomer"]
ITEM_EXPAND = "to_ScheduleLine,to_SalesOrder"
ALWAYS_UNAVAILABLE = ("designNo", "repeat")

_lock = threading.Lock()
_cache: dict = {}  # "lines" -> (monotonic, wall time, lines, unavailable)


def _num(value, default=0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _date(value) -> date | None:
    parsed = parse_sap_date(value) if value else None
    return date.fromisoformat(parsed[:10]) if parsed else None


def map_lines(items: list[dict], deliveries: dict[tuple[str, str], date] | None) -> list[LineSource]:
    """Pure mapping from OData rows to plan lines (see the table at the top)."""
    cfg = planning_config()
    out: list[LineSource] = []
    for item in items:
        header = item.get("to_SalesOrder") or {}
        schedule = (item.get("to_ScheduleLine") or {}).get("results") or []
        requested = _num(item.get("RequestedQuantity"), 0.0)
        unit_price = _num(item.get("NetAmount")) / requested if requested else 0.0
        code = header.get("OrganizationDivision") or ""
        division = cfg.sap_division_map.get(code, code or "—")
        created = _date(header.get("CreationDate"))
        dispatch = (deliveries or {}).get((item.get("SalesOrder"), item.get("SalesOrderItem")))
        for sl in schedule or [None]:
            sl = sl or {}
            qty = _num(sl.get("ScheduleLineOrderQuantity"), requested) or requested
            delivery = _date(sl.get("RequestedDeliveryDate")) or _date(sl.get("ConfirmedDeliveryDate")) or created
            if delivery is None:
                continue  # a line with no date cannot be planned
            out.append(LineSource(
                sales_order=str(item.get("SalesOrder")), item=str(item.get("SalesOrderItem")),
                schedule_line=str(sl.get("ScheduleLine") or "1"), customer_id=str(header.get("SoldToParty") or ""),
                customer_name=str(header.get("SoldToParty") or "—"), division=division,
                material=str(item.get("Material") or ""), product=str(item.get("SalesOrderItemText") or item.get("Material") or ""),
                qty=qty, unit=str(item.get("RequestedQuantityUnit") or ""), unit_price=round(unit_price, 4),
                currency=str(item.get("TransactionCurrency") or ""), customer_delivery_date=delivery,
                dispatch_date=dispatch, sap_status=item.get("DeliveryStatus"), design_no=None, repeat=None,
                customer_po=(str(header.get("PurchaseOrderByCustomer")).strip() or None) if header.get("PurchaseOrderByCustomer") else None))
    return out


def _fetch_deliveries() -> dict[tuple[str, str], date] | None:
    """Goods-issue dates by (sales order, item), or None when the system does not offer the delivery service."""
    try:
        rows = odata_get(DELIVERY_SERVICE, "A_OutbDeliveryItem", top=POOL,
                         select=["ReferenceSDDocument", "ReferenceSDDocumentItem", "ActualDeliveredQtyInBaseUnit"],
                         orderby=None)
    except HTTPException:
        return None
    result: dict[tuple[str, str], date] = {}
    for r in rows:
        d = _date(r.get("ActualGoodsMovementDate"))
        key = (r.get("ReferenceSDDocument"), r.get("ReferenceSDDocumentItem"))
        if d and (key not in result or d > result[key]):
            result[key] = d
    return result


def load() -> tuple[list[LineSource], tuple[str, ...], datetime]:
    """(lines, unavailable fields, time of the SAP fetch). Cached for 60 seconds. SAP errors propagate (502)."""
    now = time.monotonic()
    with _lock:
        hit = _cache.get("lines")
        if hit and now - hit[0] < CACHE_TTL_SECONDS:
            return hit[2], hit[3], hit[1]
    items = odata_get(SALES_SERVICE, "A_SalesOrderItem", top=POOL, select=ITEM_SELECT, expand=ITEM_EXPAND)
    deliveries = _fetch_deliveries()
    lines = map_lines(items, deliveries)
    unavailable = ALWAYS_UNAVAILABLE + (("dispatchDate",) if deliveries is None else ())
    fetched = datetime.now(timezone.utc)
    with _lock:
        _cache["lines"] = (now, fetched, lines, unavailable)
    return lines, unavailable, fetched


def clear_cache() -> None:
    with _lock:
        _cache.clear()
