import { STATUS_COLORS, money } from "../format.js";
import { useViewParams } from "../hooks/useViewParams.js";
import DataTable from "../widgets/DataTable.jsx";
import KpiTile from "../widgets/KpiTile.jsx";
import ChartCard from "../widgets/ChartCard.jsx";
import { CurrencyNote, DashboardFrame, LocalTable, TableView, currencyOf } from "./common.jsx";

export function SalesOverview() {
  return (
    <DashboardFrame view="sales-overview">
      {(d) => {
        const cur = currencyOf(d.kpis.currencies);
        const fmt = (v) => money(v, cur);
        return (
          <>
            <div className="kpis">
              <KpiTile id="orderCount" label="Orders" value={d.kpis.orderCount} />
              <KpiTile id="totalNetAmount" label="Total net value" value={d.kpis.totalNetAmount} display={money(d.kpis.totalNetAmount, cur)} />
              <KpiTile id="averageOrderValue" label="Avg order value" value={d.kpis.averageOrderValue} display={money(d.kpis.averageOrderValue, cur)} />
              <KpiTile id="openOrders" label="Open / in process" value={d.kpis.openOrders} />
            </div>
            <CurrencyNote currencies={d.kpis.currencies} />
            <div className="grid">
              <ChartCard id="chart-net-by-month" title="Net value by month" data={d.byMonth} xKey="month"
                         series={[{ key: "amount", label: "Net value" }]} types={["line", "bar"]} format={fmt} />
              <ChartCard id="chart-orders-by-status" title="Orders by status" data={d.byStatus} xKey="status"
                         series={[{ key: "count", label: "Orders" }]} types={["donut", "bar"]} colors={STATUS_COLORS} />
              <ChartCard id="chart-net-by-sales-org" title="Net value by sales org" data={d.bySalesOrg} xKey="salesOrg"
                         series={[{ key: "amount", label: "Net value" }]} types={["bar", "donut"]} format={fmt} />
              <ChartCard id="chart-top-customers" title="Top 5 customers by net value" data={d.topCustomers} xKey="customer"
                         series={[{ key: "amount", label: "Net value" }]} types={["bar", "donut"]} horizontal format={fmt} />
            </div>
            <LocalTable entity="orders" id="latest-orders" title="Latest sales orders" rows={d.orders} />
          </>
        );
      }}
    </DashboardFrame>
  );
}

export function SalesOrders() {
  return <TableView entity="orders" id="orders-table" title="Sales orders" />;
}

const CUSTOMER_COLUMNS = [
  { key: "customer", label: "Customer" },
  { key: "orderCount", label: "Orders", num: true },
  { key: "openOrders", label: "Open", num: true },
  { key: "lastOrder", label: "Last order" },
  { key: "netAmount", label: "Net value", num: true, render: (r) => money(r.netAmount, r.currency) },
];

export function SalesCustomers() {
  return (
    <DashboardFrame view="customers">
      {(d) => {
        const cur = currencyOf(d.kpis.currencies);
        return (
          <>
            <div className="kpis">
              <KpiTile id="customerCount" label="Customers" value={d.kpis.customerCount} />
              <KpiTile id="orderCount" label="Orders" value={d.kpis.orderCount} />
              <KpiTile id="totalNetAmount" label="Total net value" value={d.kpis.totalNetAmount} display={money(d.kpis.totalNetAmount, cur)} />
            </div>
            <CurrencyNote currencies={d.kpis.currencies} />
            <ChartCard id="chart-customers" title="Top 10 customers by net value" data={d.customers.slice(0, 10)} xKey="customer"
                       series={[{ key: "netAmount", label: "Net value" }]} types={["bar", "donut"]} horizontal height={320}
                       format={(v) => money(v, cur)} />
            <CustomersTable rows={d.customers} />
          </>
        );
      }}
    </DashboardFrame>
  );
}

function CustomersTable({ rows }) {
  const vp = useViewParams();
  return <DataTable id="customers-table" title="Customers" mode="local" columns={CUSTOMER_COLUMNS} rows={rows} rowKey="customer"
                    rowLimit={vp.rows} onRowsChange={vp.setRows} sort={vp.sort} onSort={vp.setSort} />;
}
