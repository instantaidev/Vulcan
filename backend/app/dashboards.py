"""Per-view dashboard payloads. Rows always come from data.load_rows (scoped)."""

from collections import defaultdict

from fastapi import HTTPException

from . import data, data_source, kpis
from .personas import Persona
from .sources import production_orders


def _by(rows, key, value=lambda r: r["netAmount"]):
    totals = defaultdict(float)
    for r in rows:
        totals[r[key]] += value(r)
    return totals


def _sales_overview(rows):
    by_status = defaultdict(int)
    for o in rows:
        by_status[o["status"]] += 1
    return {
        "kpis": kpis.summarize("orders", rows),
        "byStatus": [{"status": k, "count": v} for k, v in sorted(by_status.items())],
        "byMonth": kpis.month_totals(rows, "createdOn"),
        "bySalesOrg": [{"salesOrg": k, "amount": round(v, 2)}
                       for k, v in sorted(_by(rows, "salesOrg").items(), key=lambda x: -x[1])],
        "topCustomers": [{"customer": k, "amount": round(v, 2)}
                         for k, v in sorted(_by(rows, "customer").items(), key=lambda x: -x[1])[:5]],
        "orders": rows[:50],
    }


def _customers(rows):
    agg = {}
    for o in rows:
        c = agg.setdefault(o["customer"], {"customer": o["customer"], "orderCount": 0,
                                           "netAmount": 0.0, "openOrders": 0, "lastOrder": None,
                                           "currency": o["currency"]})
        c["orderCount"] += 1
        c["netAmount"] += o["netAmount"]
        c["openOrders"] += o["status"] in ("Open", "In Process")
        if o["createdOn"] and (not c["lastOrder"] or o["createdOn"] > c["lastOrder"]):
            c["lastOrder"] = o["createdOn"]
    customers = sorted(agg.values(), key=lambda c: -c["netAmount"])
    for c in customers:
        c["netAmount"] = round(c["netAmount"], 2)
    return {
        "kpis": {"customerCount": len(customers), **{k: v for k, v in kpis.summarize("orders", rows).items()
                                                      if k in ("orderCount", "totalNetAmount", "currencies")}},
        "customers": customers[:100],
    }


def _revenue(rows):
    live = [r for r in rows if r["status"] != "Cancelled"]
    return {
        "kpis": kpis.summarize("billing", rows),
        "byMonth": kpis.month_totals(rows, "billingDate", skip=lambda r: r["status"] == "Cancelled"),
        "byCurrency": [{"currency": k, "amount": round(v, 2)}
                       for k, v in sorted(_by(live, "currency").items(), key=lambda x: -x[1])],
        "documents": rows[:50],
    }


def _production(rows):
    status_counts = defaultdict(int)
    for r in rows:
        status_counts[r["status"]] += 1
    materials = defaultdict(lambda: {"planned": 0.0, "confirmed": 0.0})
    for r in rows:
        materials[r["material"]]["planned"] += r["plannedQty"]
        materials[r["material"]]["confirmed"] += r["confirmedQty"]
    top_materials = sorted(materials.items(), key=lambda x: -x[1]["planned"])[:10]
    due = defaultdict(lambda: {"count": 0, "overdue": 0})
    for r in rows:
        if r["status"] != "Completed" and r["scheduledEnd"]:
            due[r["scheduledEnd"][:7]]["count"] += 1
            due[r["scheduledEnd"][:7]]["overdue"] += r["overdue"]
    return {
        "kpis": kpis.summarize("production-orders", rows),
        "byStatus": [{"status": s, "count": status_counts.get(s, 0)} for s in production_orders.STATUSES],
        "byMaterial": [{"material": m, "planned": round(v["planned"]), "confirmed": round(v["confirmed"])}
                       for m, v in top_materials],
        "dueByMonth": [{"month": m, **v} for m, v in sorted(due.items())],
        "orders": rows[:50],
    }


BUILDERS = {
    "sales-overview": _sales_overview,
    "customers": _customers,
    "revenue-overview": _revenue,
    "production-overview": _production,
}


def build(persona: Persona, view_id: str, top: int) -> dict:
    view = persona.view(view_id)
    if not view:
        raise HTTPException(403, f"{persona.role} has no view '{view_id}'. "
                                 f"Allowed: {', '.join(v.id for v in persona.active_views)}")
    if view.entity == "sales-plan":
        raise HTTPException(400, f"View '{view_id}' is a planning page; its data comes from /api/planning.")
    if view_id not in BUILDERS:
        raise HTTPException(400, f"View '{view_id}' is a table view; use POST /api/query/{view.entity}.")
    rows, meta = data.load_rows(persona, view.entity, pool=top)
    source = data.get_source(persona, view.entity)
    rows = data.sort_rows(source, rows, None)
    return {"mode": data_source.mode_label(), "view": view_id, "entity": view.entity, **BUILDERS[view_id](rows),
            "poolLimited": meta["poolLimited"]}
