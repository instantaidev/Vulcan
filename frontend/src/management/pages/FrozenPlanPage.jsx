import { useState } from "react";
import { downloadBlob, planningApi } from "../../planning/planningApi.js";
import usePlanning from "../../planning/usePlanning.js";
import { MgmtHead } from "../ManagementShell.jsx";
import { FilterStrip, KpiCard, PageState, inr } from "../components.jsx";
import { Efficiency, FrozenOrders, TargetTrend } from "../plans.jsx";
import useManagementFilters from "../useManagementFilters.js";

// Frozen Plan & Efficiency (change management-sales-and-frozen-plan-pages, client 27 Nov 2026): the frozen target of the chosen
// month and the pending sales till date; the month's frozen orders across the page (default: the current month); the Total
// Efficiency Report, where a frozen line is actual once its SO Release Status is Ready (or it has been dispatched).
export default function FrozenPlanPage() {
  const { values: f, set, divisions, customers, ready } = useManagementFilters({
    allowed: { fm: (v) => /^\d{4}-\d{2}$/.test(v) }, defaults: { fm: "" },
  });
  // No Customer filter on this page (client, 3 Dec 2026): division and month only
  const params = { division: f.division, frozenMonth: f.fm || undefined };
  const { data, loading, error, reload } = usePlanning("frozen-plan", params, { enabled: ready });
  const [exporting, setExporting] = useState(false);
  const exportXlsx = async () => {
    setExporting(true);
    try { downloadBlob(await planningApi.xlsx("frozen-plan", params), "frozen-plan.xlsx"); } finally { setExporting(false); }
  };
  const c = data?.cards;
  // The month sits in the filter bar with Division and Customer (client, 3 Dec 2026) and drives every block of the page
  const orders = data?.frozenOrders;
  const monthFilter = orders ? [{ key: "fm", label: "Month", options: orders.months.map((m) => ({ value: m.month, label: m.label })) }] : [];
  const stripValues = { ...f, fm: f.fm || orders?.month || "" };
  return (
    <>
      <div className="m-intro">
        <MgmtHead icon="calendar-days" title="Frozen Plan & Efficiency"
          description="Frozen targets, pending sales and efficiency." />
        <FilterStrip filters={stripValues} set={set} divisions={divisions} customers={customers} extra={monthFilter} showCustomer={false} />
      </div>
      <PageState loading={loading && !data} error={error} onRetry={reload}>
        {data && (
          <>
            <div className="m-kpis is-two">
              <KpiCard accent icon="calendar-days" tone="blue" label={`Frozen Target (${c.frozenTarget.label})`} value={inr(c.frozenTarget.value)}>
                <div className="m-kpi-sub">{c.frozenTarget.frozen ? `${c.frozenTarget.lines} frozen lines` : "Not frozen yet"}</div>
              </KpiCard>
              <KpiCard icon="clock-3" tone="orange" label={c.pendingToDate.uptoLabel ? `Pending Sales Till ${c.pendingToDate.uptoLabel}` : "Pending Sales Till Date"}
                value={inr(c.pendingToDate.value)} />
            </div>
            {data.salesTrend && <TargetTrend trend={data.salesTrend} fyLabel={data.fyLabel} month={orders.month} />}
            <FrozenOrders orders={data.frozenOrders} month={f.fm} onExport={exportXlsx} exporting={exporting} />
            <Efficiency report={data.efficiency} />
          </>
        )}
      </PageState>
    </>
  );
}
