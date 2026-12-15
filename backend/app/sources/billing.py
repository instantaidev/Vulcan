"""Billing documents: API_BILLING_DOCUMENT_SRV / A_BillingDocument."""

import random
from datetime import datetime, timedelta, timezone

from .. import data_source
from ..sap_client import odata_get, parse_sap_date

NAME = "billing"
SERVICE = "API_BILLING_DOCUMENT_SRV"
ENTITY = "A_BillingDocument"
SAP_FIELDS = [
    "BillingDocument",
    "BillingDocumentType",
    "SalesOrganization",
    "SoldToParty",
    "BillingDocumentDate",
    "TotalNetAmount",
    "TransactionCurrency",
    "BillingDocumentIsCancelled",
]
ORDERBY = "BillingDocumentDate desc"

FILTER_FIELDS = {
    "billingDocument": {"sap": "BillingDocument", "type": "str"},
    "docType": {"sap": "BillingDocumentType", "type": "str"},
    "salesOrg": {"sap": "SalesOrganization", "type": "str"},
    "customer": {"sap": "SoldToParty", "type": "str"},
    "billingDate": {"sap": "BillingDocumentDate", "type": "date"},
    "netAmount": {"sap": "TotalNetAmount", "type": "num"},
    "currency": {"sap": "TransactionCurrency", "type": "str"},
    "status": {"sap": "BillingDocumentIsCancelled", "type": "enum",
               "enum": {"Billed": False, "Cancelled": True}},
}
KEY_FIELD = "billingDocument"
DEFAULT_SORT = ("billingDate", "desc")


def clean(r: dict) -> dict:
    cancelled = bool(r.get("BillingDocumentIsCancelled"))
    return {
        "billingDocument": r.get("BillingDocument"),
        "docType": r.get("BillingDocumentType"),
        "salesOrg": r.get("SalesOrganization"),
        "customer": r.get("SoldToParty"),
        "billingDate": parse_sap_date(r.get("BillingDocumentDate")),
        "netAmount": float(r.get("TotalNetAmount") or 0),
        "currency": r.get("TransactionCurrency"),
        "status": "Cancelled" if cancelled else "Billed",
    }


def mock_rows(top: int) -> list[dict]:
    random.seed(43)
    customers = ["17100001", "17100002", "17100003", "17100004", "17100005", "17100006"]
    today = datetime.now(timezone.utc)
    rows = []
    for i in range(top):
        billed = today - timedelta(days=random.randint(0, 365))
        currency = random.choices(["USD", "EUR", "GBP"], weights=[6, 3, 1])[0]
        rows.append({
            "BillingDocument": str(90000000 + i),
            "BillingDocumentType": random.choice(["F2", "F2", "F2", "G2"]),
            "SalesOrganization": random.choice(["1710", "1010"]),
            "SoldToParty": random.choice(customers),
            "BillingDocumentDate": f"/Date({int(billed.timestamp() * 1000)})/",
            "TotalNetAmount": f"{random.uniform(150, 20000):.2f}",
            "TransactionCurrency": currency,
            "BillingDocumentIsCancelled": random.random() < 0.05,
        })
    rows.sort(key=lambda r: r["BillingDocumentDate"], reverse=True)
    return rows


def fetch(top: int, odata_filter: str | None = None) -> list[dict]:
    if data_source.is_simulated():
        raw = mock_rows(top)
    else:
        raw = odata_get(SERVICE, ENTITY, top=top, select=SAP_FIELDS,
                        orderby=ORDERBY, odata_filter=odata_filter)
    return [clean(r) for r in raw]
