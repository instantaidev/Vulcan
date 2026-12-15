import { STATUS_COLORS, num } from "../format.js";
import KpiTile from "../widgets/KpiTile.jsx";
import ChartCard from "../widgets/ChartCard.jsx";
import { DashboardFrame, LocalTable, TableView } from "./common.jsx";

export function ProductionOverview() {
  return (
    <DashboardFrame view="production-overview">
      {(d) => (
        <>
          <div className="kpis">
            <KpiTile id="openOrders" label="Open orders" value={d.kpis.openOrders} />
            <KpiTile id="releasedOrders" label="Released / in progress" value={d.kpis.releasedOrders} />
            <KpiTile id="overdueOrders" label="Overdue orders" value={d.kpis.overdueOrders} />
            <KpiTile id="yieldPct" label="Yield" value={d.kpis.yieldPct} display={`${num(d.kpis.yieldPct)}%`} />
          </div>
          <div className="grid">
            <ChartCard id="chart-orders-by-status" title="Orders by status" data={d.byStatus} xKey="status"
                       series={[{ key: "count", label: "Orders" }]} types={["donut", "bar"]} colors={STATUS_COLORS} />
            <ChartCard id="chart-planned-vs-confirmed" title="Planned vs confirmed quantity (top 10 materials)" data={d.byMaterial} xKey="material"
                       series={[{ key: "planned", label: "Planned" }, { key: "confirmed", label: "Confirmed", color: "#2f9e6e" }]}
                       types={["bar", "line"]} format={num} />
            <ChartCard id="chart-due-by-month" title="Open orders due by month" data={d.dueByMonth} xKey="month"
                       series={[{ key: "count", label: "Open orders" }, { key: "overdue", label: "Overdue", color: "#d1495b" }]}
                       types={["bar", "line"]} />
          </div>
          <LocalTable entity="production-orders" id="latest-production-orders" title="Production orders" rows={d.orders} />
        </>
      )}
    </DashboardFrame>
  );
}

export function ProductionOrders() {
  return <TableView entity="production-orders" id="production-orders-table" title="Production orders" />;
}
