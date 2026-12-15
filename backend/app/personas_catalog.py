"""The catalog: what exists in the code. Only developers change this file.

Persona *configuration* (which views, which tool, which scope each persona gets) is data, stored and edited
by the client admin, and may reference only the items listed here.
"""

from dataclasses import dataclass

from . import kpis
from .sources import SOURCES


@dataclass(frozen=True)
class CatalogView:
    id: str
    label: str
    path: str
    entity: str | None  # data source: orders | billing | production-orders | sales-plan; None for coming-soon views
    kind: str  # dashboard | table
    description: str  # used in the assistant's UI map
    group: str | None = None  # sidebar group (a group with several views is a disclosure); None = a plain item
    icon: str = "dashboard"  # icon name drawn by the shell
    status: str = "active"  # active | coming-soon


_VIEWS = [
    CatalogView("sales-overview", "Sales Overview", "/sales/overview", "orders", "dashboard",
                "KPIs, net value by month, status, sales org and top customers", "Sales", "dashboard"),
    CatalogView("orders", "Orders", "/sales/orders", "orders", "table",
                "Sales orders table with filters, sorting and row count", "Sales", "table"),
    CatalogView("customers", "Customers", "/sales/customers", "orders", "dashboard",
                "Customers ranked by net value and order count", "Sales", "people"),
    CatalogView("revenue-overview", "Revenue Overview", "/finance/revenue", "billing", "dashboard",
                "Billing KPIs, billed amount by month, currency mix and recent documents", "Finance", "dashboard"),
    CatalogView("billing-documents", "Billing Documents", "/finance/billing", "billing", "table",
                "Billing documents table with filters, sorting and row count", "Finance", "table"),
    CatalogView("production-overview", "Production Overview", "/production/overview", "production-orders",
                "dashboard", "KPIs (open, released, overdue, yield), status, planned vs confirmed by material, due by month",
                "Production", "dashboard"),
    CatalogView("production-orders", "Production Orders", "/production/orders", "production-orders", "table",
                "Production orders table with filters, sorting and row count", "Production", "table"),
    # ---- planning pages on entity `sales-plan`. The department personas see only the three spreadsheet sheets
    # (opening-sheet, sales-plan, delays); the other planning pages stay available for personas that list them.
    CatalogView("opening-sheet", "Sales Summary", "/planning/sales-summary", "sales-plan", "dashboard",
                "Monthly and quarterly sales, sales to date, pending sales, frozen targets, delay orders and monthly efficiency",
                None, "dashboard"),
    CatalogView("sales-plan", "Planning Week update", "/planning/sales-plan", "sales-plan", "table",
                "Every open and completed sales order line with editable planned week, status and remarks", None, "calendar"),
    CatalogView("delays", "Delay", "/planning/delays", "sales-plan", "dashboard",
                "Lines that missed their planned dispatch week, with delay reasons and communication", None, "alert"),
    CatalogView("plan-overview", "Sales Overview", "/planning/sales-overview", "sales-plan", "dashboard",
                "Rolling three-month sales plan, quarter targets, dispatched to date and current deadlines", None, "dashboard"),
    CatalogView("reports", "Reports", "/planning/reports", "sales-plan", "dashboard",
                "Monthly report: rolling plan, frozen plan by week, value cards and pending production by week", None, "report"),
    CatalogView("customer-delays", "Customer delays", "/planning/customer-delays", "sales-plan", "dashboard",
                "Delays by customer: open delays, value at risk, oldest open delays and reasons", None, "clock"),
    # The signed-in user's own page (profile, security, notifications, logout). It has no data of its own, so it borrows
    # the planning entity that the employee personas already use.
    CatalogView("settings", "Settings", "/settings", "sales-plan", "page",
                "Profile update, change password, notification switches, contact support and logout", None, "settings"),
]

VIEWS: dict[str, CatalogView] = {v.id: v for v in _VIEWS}

# Data tool each entity is served by. A persona has exactly one, and all its views must use that entity.
QUERY_TOOLS: dict[str, str] = {
    "query_orders": "orders",
    "query_billing": "billing",
    "query_production_orders": "production-orders",
    "query_sales_plan": "sales-plan",
}

UI_TOOLS = [
    "navigate_to", "get_screen_state", "set_table_rows", "sort_table", "apply_filter",
    "clear_filters", "scroll_to", "highlight", "open_record", "change_chart",
]
COMMON_DATA_TOOLS = ["get_kpi", "get_record"]
TOOLS = UI_TOOLS + COMMON_DATA_TOOLS + list(QUERY_TOOLS)

ENTITIES = tuple(SOURCES)
KPI_NAMES: dict[str, list[str]] = {entity: list(names) for entity, names in kpis.KPIS.items()}

AUDIENCES = ("employee", "management")
SCOPE_KEYS = ("plants", "divisions")
# What a persona may do beyond reading: edit planned week/status/remarks, edit delay reasons/communication, email reports,
# see every department.
# `all-departments`: the sidebar lists every department (division) with its sheets, and pages are opened per department.
CAPABILITIES = ("plan-edit", "delay-edit", "email-reports", "all-departments", "manage-members")
