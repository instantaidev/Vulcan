"""Compare the published facts with the client's two report files (ZSO order report, ZSALESINFO billing report).

Report columns are read by POSITION: the headers repeat and are not unique. Customer names are never printed.
"""

from __future__ import annotations

import os
import re
import sys
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

from .settings import PipelineSettings, SettingsError

# ZSO order report: 3 header rows (table, field, label), data from the 4th row.
O_MRP, O_SO, O_ITEM, O_SCH, O_DESC, O_QTY, O_OPEN, O_DELIVERY, O_RELEASE, O_VALUE_INR, O_CUSTOMER = 1, 4, 5, 6, 11, 12, 14, 28, 44, 37, 9
O_FIRST_ROW = 3
# ZSALESINFO billing report: 2 header rows (field, label), data from the 3rd row.
B_DOC, B_SO, B_MATERIAL, B_TOTAL_BASIC, B_QTY, B_NET = 0, 2, 9, 12, 13, 16
B_FIRST_ROW = 2
VALUE_TOLERANCE = 1.0  # rupees: the reports round each line
QTY_TOLERANCE = 0.0005


@dataclass
class Report:
    label: str
    total: int = 0
    matched: int = 0
    missing: list[str] = field(default_factory=list)
    mismatches: list[tuple[str, str]] = field(default_factory=list)  # (key, field)
    info: dict[str, int] = field(default_factory=dict)  # non-blocking differences, counts only

    @property
    def ok(self) -> bool:
        return not self.missing and not self.mismatches


def _num(v) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _day(v) -> date | None:
    if isinstance(v, datetime):
        return v.date()
    return v if isinstance(v, date) else None


def _pad(v, n: int) -> str:
    return str(v).strip().zfill(n) if v not in (None, "") else ""


def read_orders(path: Path) -> list[dict]:
    import openpyxl
    rows = list(openpyxl.load_workbook(path, data_only=True, read_only=True).active.iter_rows(values_only=True))
    out = []
    for r in rows[O_FIRST_ROW:]:
        if len(r) <= O_RELEASE or not r[O_SO]:
            continue
        out.append({"so": _pad(r[O_SO], 10), "item": _pad(r[O_ITEM], 6), "sch": _pad(r[O_SCH], 4), "mrp": r[O_MRP],
                    "qty": _num(r[O_QTY]), "open": _num(r[O_OPEN]), "delivery": _day(r[O_DELIVERY]),
                    "value": _num(r[O_VALUE_INR]), "release": (r[O_RELEASE] or "").strip(), "desc": r[O_DESC],
                    "customer": r[O_CUSTOMER]})
    return out


def read_billing(path: Path) -> list[dict]:
    import openpyxl
    wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    rows = list(wb["Sheet1"].iter_rows(values_only=True))
    out = []
    for r in rows[B_FIRST_ROW:]:
        if not r or not r[B_DOC]:
            continue
        out.append({"doc": _pad(r[B_DOC], 10), "so": _pad(r[B_SO], 10), "material": str(r[B_MATERIAL] or "").strip(),
                    "basic": _num(r[B_TOTAL_BASIC]), "net": _num(r[B_NET]), "qty": _num(r[B_QTY])})
    return out


def compare_orders(report: list[dict], db: list[dict]) -> Report:
    res = Report("order lines", total=len(report))
    by_key = {(d["sales_order"], d["item"], d["schedule_line"]): d for d in db}
    for r in report:
        key = f"{r['so']}/{r['item']}/{r['sch']}"
        d = by_key.get((r["so"], r["item"], r["sch"]))
        if d is None:
            res.missing.append(key)
            continue
        bad = []
        if r["qty"] is None or abs(r["qty"] - float(d["order_qty"])) > QTY_TOLERANCE:
            bad.append("order quantity")
        if r["open"] is None or abs(r["open"] - float(d["open_qty"])) > QTY_TOLERANCE:
            bad.append("open quantity")
        if r["delivery"] != d["customer_delivery_date"]:
            bad.append("delivery date")
        if r["value"] is None or d["open_value_inr"] is None or abs(r["value"] - float(d["open_value_inr"])) > VALUE_TOLERANCE:
            bad.append("rupee value")
        res.mismatches += [(key, f) for f in bad]
        if not bad:
            res.matched += 1
        # Non-blocking: counted, never listed with names
        if (r["release"] or "") != (d.get("release_code") or ""):
            res.info["release status differs"] = res.info.get("release status differs", 0) + 1
        if (r["mrp"] or "") != (d.get("mrp_controller") or ""):
            res.info["MRP controller differs"] = res.info.get("MRP controller differs", 0) + 1
        if (r["desc"] or "").strip() != (d.get("description") or "").strip():
            res.info["description differs"] = res.info.get("description differs", 0) + 1
        cust, dbc = (r["customer"] or "").strip(), (d.get("customer_name") or "").strip()
        if cust != dbc:
            res.info["customer name differs"] = res.info.get("customer name differs", 0) + 1
    return res


def compare_billing(report: list[dict], db: list[dict]) -> Report:
    """The report holds one row per bill (its figures are totals over all the bill's items), so both sides are summed per bill."""
    res = Report("bills", total=len(report))

    def agg(rows, keyf, fields):
        out = {}
        for r in rows:
            acc = out.setdefault(keyf(r), dict.fromkeys(fields, 0.0))
            for f in fields:
                acc[f] += float(r[f] or 0)
        return out

    rep = agg(report, lambda r: r["doc"], ("basic", "net", "qty"))
    dbm = agg([{**d, "doc": d["billing_doc"], "so": d["sales_order"] or "", "basic": d["total_basic_inr"], "net": d["net_value_doc"],
                "qty": d["billed_qty"]} for d in db], lambda r: r["doc"], ("basic", "net", "qty"))
    counts = {}
    for r in report:
        counts[r["doc"]] = counts.get(r["doc"], 0) + 1
    for key, want in rep.items():
        name = key
        got = dbm.get(key)
        n = counts[key]
        if got is None:
            res.missing.extend([name] * n)
            continue
        bad = [f for f, tol in (("basic", VALUE_TOLERANCE), ("net", VALUE_TOLERANCE), ("qty", QTY_TOLERANCE))
               if abs(want[f] - got[f]) > tol]
        labels = {"basic": "Total Basic Price", "net": "net value", "qty": "quantity"}
        res.mismatches += [(name, labels[f]) for f in bad]
        if not bad:
            res.matched += n
    return res


def _ids(values) -> list[str]:
    ids = sorted({v for v in values if re.fullmatch(r"\d{1,10}", v or "")})
    return ids


def fetch_orders(wh, settings: PipelineSettings, orders: list[str]) -> list[dict]:
    if not orders:
        return []
    inlist = ", ".join(f"'{o}'" for o in orders)
    return wh.query(f"SELECT sales_order, item, schedule_line, order_qty, open_qty, customer_delivery_date, open_value_inr, "
                    f"release_code, mrp_controller, description, customer_name "
                    f"FROM `{settings.tokens['{core}']}.fct_order_line` WHERE sales_order IN ({inlist})")


def fetch_billing(wh, settings: PipelineSettings, docs: list[str]) -> list[dict]:
    if not docs:
        return []
    inlist = ", ".join(f"'{o}'" for o in docs)
    return wh.query(f"SELECT billing_doc, sales_order, material, billed_qty, net_value_doc, total_basic_inr "
                    f"FROM `{settings.tokens['{core}']}.fct_billing_line` WHERE billing_doc IN ({inlist})")


def reconcile(wh, settings: PipelineSettings, orders_path: Path, billing_path: Path) -> tuple[Report, Report]:
    o, b = read_orders(orders_path), read_billing(billing_path)
    ro = compare_orders(o, fetch_orders(wh, settings, _ids(r["so"] for r in o)))
    rb = compare_billing(b, fetch_billing(wh, settings, _ids(r["doc"] for r in b)))
    return ro, rb


def format_report(r: Report) -> str:
    lines = [f"{r.label}: {r.matched} of {r.total} match on the required fields"]
    for key in r.missing[:20]:
        lines.append(f"  missing in warehouse: {key}")
    for key, f in r.mismatches[:40]:
        lines.append(f"  {key}: {f} differs")
    for k, n in sorted(r.info.items()):
        lines.append(f"  (not blocking) {k}: {n}")
    return "\n".join(lines)


def cmd_reconcile(args, wh=None) -> int:
    from .warehouse import BigQueryWarehouse, make_client
    try:
        settings = PipelineSettings.from_env(os.environ)
    except SettingsError as exc:
        print(f"reconcile: {exc}", file=sys.stderr)
        return 2
    wh = wh or BigQueryWarehouse(make_client(settings), settings, max_bytes=settings.max_bytes)
    ro, rb = reconcile(wh, settings, Path(args.orders), Path(args.billing))
    print(format_report(ro))
    print(format_report(rb))
    return 0 if ro.ok and rb.ok else 1
