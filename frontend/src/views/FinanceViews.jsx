import { money } from "../format.js";
import KpiTile from "../widgets/KpiTile.jsx";
import ChartCard from "../widgets/ChartCard.jsx";
import { CurrencyNote, DashboardFrame, LocalTable, TableView, currencyOf } from "./common.jsx";

export function RevenueOverview() {
  return (
    <DashboardFrame view="revenue-overview">
      {(d) => {
        const cur = currencyOf(d.kpis.currencies);
        const fmt = (v) => money(v, cur);
        return (
          <>
            <div className="kpis">
              <KpiTile id="billedAmount" label="Billed amount" value={d.kpis.billedAmount} display={money(d.kpis.billedAmount, cur)} />
              <KpiTile id="documentCount" label="Billing documents" value={d.kpis.documentCount} />
              <KpiTile id="cancelledCount" label="Cancelled documents" value={d.kpis.cancelledCount} />
              <KpiTile id="currencyCount" label="Currencies" value={d.kpis.currencyCount} />
            </div>
            <CurrencyNote currencies={d.kpis.currencies} />
            <div className="grid">
              <ChartCard id="chart-billed-by-month" title="Billed amount by month" data={d.byMonth} xKey="month"
                         series={[{ key: "amount", label: "Billed amount" }]} types={["line", "bar"]} format={fmt} />
              <ChartCard id="chart-currency-mix" title="Billed amount by currency" data={d.byCurrency} xKey="currency"
                         series={[{ key: "amount", label: "Billed amount" }]} types={["donut", "bar"]} />
            </div>
            <LocalTable entity="billing" id="latest-documents" title="Latest billing documents" rows={d.documents} />
          </>
        );
      }}
    </DashboardFrame>
  );
}

export function BillingDocuments() {
  return <TableView entity="billing" id="billing-table" title="Billing documents" />;
}
