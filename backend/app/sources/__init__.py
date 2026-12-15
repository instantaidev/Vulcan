"""One module per SAP entity. Each exposes NAME, FILTER_FIELDS and fetch(top, odata_filter)."""

from . import billing, production_orders, sales_orders, sales_plan

SOURCES = {
    sales_orders.NAME: sales_orders,
    billing.NAME: billing,
    production_orders.NAME: production_orders,
    sales_plan.NAME: sales_plan,
}
