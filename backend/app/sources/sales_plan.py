"""Sales plan lines (entity `sales-plan`): one row per sales order item schedule line, with the planning fields.

Unlike the SAP entities, rows come from `app.planning.lines`, which reads the request's data source (simulated or SAP)
and adds what the app owns (planned week, status, remarks, delay reason). All filtering is in memory.
"""

from .. import data_source

NAME = "sales-plan"
UNLIMITED = True  # every line is returned: the 1,000-row pool limit of the SAP entities does not apply
DIVISION_FIELD = "division"
KEY_FIELD = "lineId"
DEFAULT_SORT = ("salesOrder", "asc")

FILTER_FIELDS = {
    "lineId": {"sap": None, "type": "str"},
    "salesOrder": {"sap": None, "type": "str"},
    "customer": {"sap": None, "type": "str"},
    "customerId": {"sap": None, "type": "str"},
    "division": {"sap": None, "type": "str"},
    "designNo": {"sap": None, "type": "str"},
    "product": {"sap": None, "type": "str"},
    "plannedMonth": {"sap": None, "type": "str"},
    "plannedWeek": {"sap": None, "type": "num"},
    "plannedWeekEnd": {"sap": None, "type": "date"},
    "dispatchDate": {"sap": None, "type": "date"},
    "status": {"sap": None, "type": "str"},
    "delayReason": {"sap": None, "type": "str"},
    "value": {"sap": None, "type": "num"},
    "qty": {"sap": None, "type": "num"},
    "overdue": {"sap": None, "type": "bool"},
    "delayed": {"sap": None, "type": "bool"},  # a counted delay (past grace, and not a customer reason)
    "dispatched": {"sap": None, "type": "bool"},
    "locked": {"sap": None, "type": "bool"},
}


def row(line_dict: dict) -> dict:
    """The flat row served by the generic query endpoints (names match FILTER_FIELDS)."""
    d = line_dict
    return {
        "lineId": d["lineId"], "salesOrder": d["salesOrder"], "item": d["item"], "scheduleLine": d["scheduleLine"],
        "customer": d["customerName"], "customerId": d["customerId"], "division": d["division"], "designNo": d["designNo"],
        "product": d["product"], "qty": d["qty"], "unit": d["unit"], "value": d["value"], "currency": d["currency"],
        "plannedWeek": d["plannedWeek"], "plannedMonth": d["plannedMonth"], "plannedWeekEnd": d["plannedWeekEnd"],
        "dispatchDate": d["dispatchDate"], "status": d["status"], "delayReason": d["delayReason"],
        "remarks": d["remarks"], "overdue": d["overdue"], "delayed": d["countedDelay"], "dispatched": d["dispatched"],
        "locked": d["locked"], "lateByWeeks": d["lateByWeeks"],
    }


def fetch(top: int, odata_filter: str | None = None) -> list[dict]:
    from ..planning import lines as plan_lines
    from ..planning.models import to_dict
    loaded = plan_lines.load(data_source.current())
    rows = [row(to_dict(l, loaded.cfg)) for l in loaded.lines]
    rows.sort(key=lambda r: (r["salesOrder"], r["item"]))
    return rows
