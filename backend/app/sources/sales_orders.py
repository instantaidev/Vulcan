"""Sales orders: API_SALES_ORDER_SRV / A_SalesOrder."""

import random
from datetime import datetime, timedelta, timezone

from .. import data_source
from ..sap_client import odata_get, parse_sap_date

NAME = "orders"
SERVICE = "API_SALES_ORDER_SRV"
ENTITY = "A_SalesOrder"
SAP_FIELDS = [
    "SalesOrder",
    "SalesOrderType",
    "SalesOrganization",
    "SoldToParty",
    "CreationDate",
    "TotalNetAmount",
    "TransactionCurrency",
    "OverallSDProcessStatus",
]
ORDERBY = "CreationDate desc"

# SAP status codes -> readable labels
STATUS_LABELS = {"A": "Open", "B": "In Process", "C": "Completed", "": "Not Set"}
_STATUS_CODES = {v: k for k, v in STATUS_LABELS.items()}

# Client-facing field -> how to filter it. `sap` is None when only in-memory filtering is possible.
FILTER_FIELDS = {
    "salesOrder": {"sap": "SalesOrder", "type": "str"},
    "orderType": {"sap": "SalesOrderType", "type": "str"},
    "salesOrg": {"sap": "SalesOrganization", "type": "str"},
    "customer": {"sap": "SoldToParty", "type": "str"},
    "createdOn": {"sap": "CreationDate", "type": "date"},
    "netAmount": {"sap": "TotalNetAmount", "type": "num"},
    "currency": {"sap": "TransactionCurrency", "type": "str"},
    "status": {"sap": "OverallSDProcessStatus", "type": "enum", "enum": _STATUS_CODES},
}
KEY_FIELD = "salesOrder"
DEFAULT_SORT = ("createdOn", "desc")


def clean(r: dict) -> dict:
    return {
        "salesOrder": r.get("SalesOrder"),
        "orderType": r.get("SalesOrderType"),
        "salesOrg": r.get("SalesOrganization"),
        "customer": r.get("SoldToParty"),
        "createdOn": parse_sap_date(r.get("CreationDate")),
        "netAmount": float(r.get("TotalNetAmount") or 0),
        "currency": r.get("TransactionCurrency"),
        "status": STATUS_LABELS.get(r.get("OverallSDProcessStatus", ""), "Other"),
    }


def mock_rows(top: int) -> list[dict]:
    """Sample data shaped exactly like the SAP response (for offline UI work)."""
    random.seed(42)
    customers = ["17100001", "17100002", "17100003", "17100004", "17100005", "17100006"]
    today = datetime.now(timezone.utc)
    rows = []
    for i in range(top):
        created = today - timedelta(days=random.randint(0, 365))
        rows.append({
            "SalesOrder": str(1000 + i),
            "SalesOrderType": random.choice(["OR", "OR", "CBAR"]),
            "SalesOrganization": random.choice(["1710", "1010"]),
            "SoldToParty": random.choice(customers),
            "CreationDate": f"/Date({int(created.timestamp() * 1000)})/",
            "TotalNetAmount": f"{random.uniform(200, 25000):.2f}",
            "TransactionCurrency": "USD",
            "OverallSDProcessStatus": random.choice(["A", "B", "C", "C"]),
        })
    rows.sort(key=lambda r: r["CreationDate"], reverse=True)
    return rows


def fetch(top: int, odata_filter: str | None = None) -> list[dict]:
    """Cleaned rows, newest first. `odata_filter` is only used against SAP, never in mock mode."""
    if data_source.is_simulated():
        raw = mock_rows(top)
    else:
        raw = odata_get(SERVICE, ENTITY, top=top, select=SAP_FIELDS,
                        orderby=ORDERBY, odata_filter=odata_filter)
    return [clean(r) for r in raw]
