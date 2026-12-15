"""Named KPIs per source. Used by the dashboards and by the assistant's get_kpi tool."""

from collections import defaultdict


def _sum(rows, key):
    return sum(r[key] for r in rows)


def _currencies(rows):
    return sorted({r["currency"] for r in rows if r.get("currency")})


def _avg(rows):
    return round(_sum(rows, "netAmount") / len(rows), 2) if rows else 0


def _yield_pct(rows):
    planned = _sum(rows, "plannedQty")
    return round(_sum(rows, "confirmedQty") / planned * 100, 1) if planned else 0


KPIS = {
    "orders": {
        "orderCount": len,
        "totalNetAmount": lambda r: round(_sum(r, "netAmount"), 2),
        "averageOrderValue": _avg,
        "openOrders": lambda r: sum(1 for x in r if x["status"] in ("Open", "In Process")),
    },
    "billing": {
        "documentCount": len,
        "billedAmount": lambda r: round(sum(x["netAmount"] for x in r if x["status"] != "Cancelled"), 2),
        "cancelledCount": lambda r: sum(1 for x in r if x["status"] == "Cancelled"),
        "currencyCount": lambda r: len(_currencies(r)),
    },
    "sales-plan": {
        "lineCount": len,
        "totalValue": lambda r: round(sum(x["value"] for x in r), 2),
        "dispatchedValue": lambda r: round(sum(x["value"] for x in r if x["dispatched"]), 2),
        "overdueLines": lambda r: sum(1 for x in r if x["overdue"]),
        "openDelays": lambda r: sum(1 for x in r if x["delayed"] and not x["dispatched"]),
    },
    "production-orders": {
        "orderCount": len,
        "openOrders": lambda r: sum(1 for x in r if x["status"] != "Completed"),
        "releasedOrders": lambda r: sum(1 for x in r if x["status"] in ("Released", "In Progress")),
        "overdueOrders": lambda r: sum(1 for x in r if x["overdue"]),
        "yieldPct": _yield_pct,
    },
}


def summarize(entity: str, rows: list[dict]) -> dict:
    out = {name: fn(rows) for name, fn in KPIS[entity].items()}
    if entity in ("orders", "billing"):
        out["currencies"] = _currencies(rows)
    return out


def month_totals(rows, date_key, amount_key="netAmount", skip=lambda r: False) -> list[dict]:
    totals = defaultdict(float)
    for r in rows:
        if r.get(date_key) and not skip(r):
            totals[r[date_key][:7]] += r[amount_key]
    return [{"month": k, "amount": round(v, 2)} for k, v in sorted(totals.items())]
