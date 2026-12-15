"""Excel (.xlsx) export of the Employee tables. Same columns and filters as the screen; at most 20,000 rows."""

from __future__ import annotations

import io
from datetime import date
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from . import calendar as cal
from .models import PlanLine, to_dict

MAX_ROWS = 20_000
XLSX_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
NOT_IN_SAP = "Not in SAP yet"


def _text(cell: Any) -> Any:
    """Spreadsheet formula injection: a text cell must not start with = + - @ (same rule as the CSV export)."""
    return "'" + cell if isinstance(cell, str) and cell[:1] in ("=", "+", "-", "@") else cell


def _d(l: dict, key: str, un_key: str | None = None) -> Any:
    v = l.get(key)
    if v in (None, "") and (un_key or key) in l["unavailableFields"]:
        return NOT_IN_SAP
    return "" if v is None else v


# (header, getter(dict)) in the design's column order
PLANNING_COLUMNS = [
    ("SO Number", lambda l: l["salesOrder"]), ("Line Item", lambda l: l["item"]), ("Sch Line", lambda l: l["scheduleLine"]),
    ("Customer", lambda l: l["customerName"]), ("Material Code", lambda l: l["material"]), ("Description", lambda l: l["product"]),
    ("Customer PO Number", lambda l: _d(l, "customerPo")), ("SO Release Status", lambda l: l["statusLabel"]),
    ("Order Qty", lambda l: l["qty"]), ("Open Qty", lambda l: l["openQty"]), ("Total Price (₹)", lambda l: l["totalPrice"]),
    ("Customer Delivery Date", lambda l: l["customerDeliveryDate"]), ("Planned Week", lambda l: l["plannedWeekDisplay"]),
    ("Planned Month", lambda l: "" if l["notPlanned"] else l["plannedMonth"]), ("Remarks", lambda l: l["remarks"] or ""),
]

DELAY_COLUMNS = [
    ("SO Number", lambda l: l["salesOrder"]), ("Line Item", lambda l: l["item"]), ("Sch Line", lambda l: l["scheduleLine"]),
    ("Customer", lambda l: l["customerName"]), ("Material Code", lambda l: l["material"]), ("Description", lambda l: l["product"]),
    ("Open Qty", lambda l: l["openQty"]), ("Total Price (₹)", lambda l: l["totalPrice"]),
    ("Customer Delivery Week", lambda l: l["customerDeliveryWeekDisplay"]),
    ("Planned Week", lambda l: l["plannedWeekDisplay"]), ("Delay by Week", lambda l: round(l["lateByWeeks"]) if l["isDelayed"] else ""),
    ("Reason for Delay", lambda l: l["delayReasonLabel"] or "No reason"),
]


def build(sheet: str, columns, lines: list[PlanLine], cfg) -> tuple[bytes, int]:
    """(workbook bytes, rows written). Rows beyond MAX_ROWS are left out."""
    wb = Workbook()
    ws = wb.active
    ws.title = sheet[:31]
    ws.append([h for h, _ in columns])
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="2451F6")
        cell.alignment = Alignment(vertical="center", wrap_text=True)
    ws.freeze_panes = "A2"
    written = 0
    for line in lines[:MAX_ROWS]:
        d = to_dict(line, cfg)
        ws.append([_text(get(d)) for _, get in columns])
        written += 1
    for i, (header, _) in enumerate(columns, start=1):
        width = max([len(header)] + [len(str(c.value)) for c in ws[get_column_letter(i)][1:51] if c.value is not None])
        ws.column_dimensions[get_column_letter(i)].width = min(max(width + 2, 10), 40)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue(), written


def build_sheets(sheets: list[tuple[str, list[str], list[list[Any]]]]) -> bytes:
    """A workbook of several plain tables: [(sheet name, headers, rows)]. Management exports (Delays by Customer,
    Reports). Same header style, formula-injection guard and row cap as `build`."""
    wb = Workbook()
    wb.remove(wb.active)
    for name, headers, rows in sheets:
        ws = wb.create_sheet(name[:31])
        ws.append(headers)
        for cell in ws[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="2451F6")
            cell.alignment = Alignment(vertical="center", wrap_text=True)
        ws.freeze_panes = "A2"
        for row in rows[:MAX_ROWS]:
            ws.append([_text(v) for v in row])
        for i, header in enumerate(headers, start=1):
            width = max([len(header)] + [len(str(c.value)) for c in ws[get_column_letter(i)][1:51] if c.value is not None])
            ws.column_dimensions[get_column_letter(i)].width = min(max(width + 2, 10), 40)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()
