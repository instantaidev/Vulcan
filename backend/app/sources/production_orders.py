"""Production orders: API_PRODUCTION_ORDER_2_SRV / A_ProductionOrder_2.

Field names verified against the sandbox $metadata. Status flags are 'X' or ''.
"""

import random
from datetime import date, datetime, timedelta, timezone

from .. import data_source
from ..sap_client import odata_get, parse_sap_date

NAME = "production-orders"
SERVICE = "API_PRODUCTION_ORDER_2_SRV"
ENTITY = "A_ProductionOrder_2"
SAP_FIELDS = [
    "ManufacturingOrder",
    "ManufacturingOrderType",
    "Material",
    "ProductionPlant",
    "TotalQuantity",
    "MfgOrderConfirmedYieldQty",
    "ProductionUnit",
    "MfgOrderPlannedEndDate",
    "MfgOrderScheduledEndDate",
    "OrderIsCreated",
    "OrderIsReleased",
    "OrderIsPartiallyConfirmed",
    "OrderIsConfirmed",
    "OrderIsDelivered",
    "OrderIsTechnicallyCompleted",
    "OrderIsClosed",
]
ORDERBY = "MfgOrderScheduledEndDate desc"

STATUSES = ["Created", "Released", "In Progress", "Completed"]

# `status` and `overdue` are derived, so they can only be filtered in memory.
FILTER_FIELDS = {
    "order": {"sap": "ManufacturingOrder", "type": "str"},
    "orderType": {"sap": "ManufacturingOrderType", "type": "str"},
    "material": {"sap": "Material", "type": "str"},
    "plant": {"sap": "ProductionPlant", "type": "str"},
    "plannedQty": {"sap": "TotalQuantity", "type": "num"},
    "confirmedQty": {"sap": "MfgOrderConfirmedYieldQty", "type": "num"},
    "scheduledEnd": {"sap": "MfgOrderScheduledEndDate", "type": "date"},
    "status": {"sap": None, "type": "enum", "enum": {s: s for s in STATUSES}},
    "overdue": {"sap": None, "type": "bool"},
}
KEY_FIELD = "order"
DEFAULT_SORT = ("scheduledEnd", "desc")
PLANT_FIELD = "plant"


def derive_status(r: dict) -> str:
    flag = lambda k: r.get(k) == "X"  # noqa: E731
    if flag("OrderIsTechnicallyCompleted") or flag("OrderIsClosed") or flag("OrderIsDelivered"):
        return "Completed"
    if flag("OrderIsConfirmed") or flag("OrderIsPartiallyConfirmed"):
        return "In Progress"
    if flag("OrderIsReleased"):
        return "Released"
    return "Created"


def clean(r: dict) -> dict:
    status = derive_status(r)
    scheduled_end = parse_sap_date(r.get("MfgOrderScheduledEndDate"))
    today = date.today().isoformat()
    return {
        "order": r.get("ManufacturingOrder"),
        "orderType": r.get("ManufacturingOrderType"),
        "material": r.get("Material"),
        "plant": r.get("ProductionPlant"),
        "plannedQty": float(r.get("TotalQuantity") or 0),
        "confirmedQty": float(r.get("MfgOrderConfirmedYieldQty") or 0),
        "unit": r.get("ProductionUnit"),
        "plannedEnd": parse_sap_date(r.get("MfgOrderPlannedEndDate")),
        "scheduledEnd": scheduled_end,
        "status": status,
        # Overdue: scheduled end already passed and the order is not finished
        "overdue": bool(scheduled_end and scheduled_end < today and status != "Completed"),
    }


def mock_rows(top: int) -> list[dict]:
    """Mix of statuses, two plants (1710 is the Production Manager's) and some overdue orders."""
    random.seed(44)
    materials = ["MZ-FG-R100", "MZ-FG-R200", "MZ-FG-R300", "MZ-FG-R400",
                 "MZ-FG-R500", "MZ-SFG-R100", "MZ-SFG-R200", "MZ-FG-R600"]
    today = datetime.now(timezone.utc)
    rows = []
    for i in range(top):
        planned = random.choice([100, 250, 500, 800, 1000, 1500, 2000])
        end = today + timedelta(days=random.randint(-75, 45))
        if end < today:  # past due date: mostly finished, a few still open (the overdue ones)
            status = random.choices(STATUSES, weights=[0, 4, 7, 89])[0]
        else:
            status = random.choices(STATUSES, weights=[20, 40, 35, 5])[0]
        confirmed = {"Created": 0, "Released": 0,
                     "In Progress": round(planned * random.uniform(0.2, 0.8)),
                     "Completed": round(planned * random.uniform(0.9, 1.0))}[status]
        planned_end = end - timedelta(days=random.randint(0, 3))
        rows.append({
            "ManufacturingOrder": str(1000000 + i),
            "ManufacturingOrderType": "YBM1",
            "Material": random.choice(materials),
            "ProductionPlant": random.choices(["1710", "1010"], weights=[7, 3])[0],
            "TotalQuantity": str(planned),
            "MfgOrderConfirmedYieldQty": str(confirmed),
            "ProductionUnit": "PC",
            "MfgOrderPlannedEndDate": f"/Date({int(planned_end.timestamp() * 1000)})/",
            "MfgOrderScheduledEndDate": f"/Date({int(end.timestamp() * 1000)})/",
            "OrderIsReleased": "X" if status in ("Released", "In Progress", "Completed") else "",
            "OrderIsPartiallyConfirmed": "X" if status == "In Progress" else "",
            "OrderIsTechnicallyCompleted": "X" if status == "Completed" else "",
        })
    rows.sort(key=lambda r: r["MfgOrderScheduledEndDate"], reverse=True)
    return rows


def fetch(top: int, odata_filter: str | None = None) -> list[dict]:
    if data_source.is_simulated():
        raw = mock_rows(top)
    else:
        raw = odata_get(SERVICE, ENTITY, top=top, select=SAP_FIELDS,
                        orderby=ORDERBY, odata_filter=odata_filter)
    return [clean(r) for r in raw]
