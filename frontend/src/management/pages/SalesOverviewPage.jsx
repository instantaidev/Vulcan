import { useState } from "react";
import usePlanning from "../../planning/usePlanning.js";
import { MgmtHead } from "../ManagementShell.jsx";
import { Card, Change, FilterStrip, KpiCard, PageState, Sparkline, inr } from "../components.jsx";
import { RollingPlan, SalesPlanning, SalesVsPlan } from "../plans.jsx";
import useManagementFilters from "../useManagementFilters.js";

// Sales Overview, live (change management-sales-and-frozen-plan-pages, client 27 Nov 2026): three cards (annual plan, invoiced,
// sales pending for the year, carry forward plan for next FY); the live Sales Planning table across the page; the Sales Trend (invoiced vs the live plan, 3 Dec 2026; with its own Refresh) next to
// the live rolling 3-month plan. The frozen target, pending sales, frozen orders and efficiency are on Frozen Plan & Efficiency.
// Sales are invoices; the Division and Customer filters take several values.

export default function SalesOverviewPage() {
  // Client, 28 Nov 2026: no quarter picker in the top bar (the SAP data pill shows there); the trend covers the current FY to date.
  const { values: f, set, divisions, customers, ready } = useManagementFilters({
    // months, and "none" = Not planned yet (client, 5 Dec 2026)
    allowed: { sm: (v) => /^(\d{4}-\d{2}|none)(,(\d{4}-\d{2}|none))*$/.test(v) }, defaults: { sm: "" },
  });
  const params = { division: f.division, customer: f.customer };
  const { data, loading, error, reload } = usePlanning("overview", params, { enabled: ready });
  // Client, 1 Dec 2026: the Sales Planning months sit in the filter strip (several, default the current month). The
  // options are the months that hold planned lines; the Sales Planning answer brings them.
  const [plan, setPlan] = useState(null);
  const monthFilter = plan ? [{ key: "sm", label: "Month", multi: true, selectAll: true, search: true, noun: "months",
    defaultValue: plan.currentMonth,
    allLabel: plan.monthOptions.find((o) => o.month === plan.currentMonth)?.label ?? "Current month",
    options: plan.monthOptions.map((o) => ({ value: o.month, label: o.label })) }] : [];
  const stripValues = { ...f, sm: f.sm || plan?.currentMonth || "" };
  // Only the current month is the default: keep it out of the URL (and off the phone's filter chips)
  const setFilters = (changes) => {
    const sm = changes.sm == null ? undefined : (Array.isArray(changes.sm) ? changes.sm.join(",") : changes.sm);
    set(sm === undefined ? changes : { ...changes, sm: sm === plan?.currentMonth ? "" : sm });
  };

  const c = data?.cards;
  const spark = (key) => (data?.sparklines?.[key] ?? []).map((p) => p.value).filter((v) => v != null);
  const fresh = Boolean(c?.invoicePending && data?.salesTrend);
  const filters = { division: f.division, customer: f.customer };
  const byCustomer = data?.salesBasis && data.salesBasis !== "invoiced value";

  return (
    <>
      <div className="m-intro">
        <MgmtHead icon="chart-bars" title="Sales Overview" tagline
          description="Sales plan, sales, planning and the rolling plan." />
        <FilterStrip filters={stripValues} set={setFilters} divisions={divisions} customers={customers} extra={monthFilter} />
      </div>
      <PageState loading={loading && !data} error={error} onRetry={reload}>
        {data && !fresh && <div className="m-state" role="status">This page needs a newer server. Restart the backend.</div>}
        {data && fresh && (
          <>
            <div className="m-kpis is-four">
              <KpiCard accent icon="trending-up" label="Annual Sales Plan" value={inr(c.annualPlan.value)}
                spark={<Sparkline values={spark("annualPlan")} color="#2451f6" label="Annual plan built up, last 6 months" />}>
                <div className="m-kpi-sub">{c.annualPlan.label}</div>
                {c.annualPlan.changePercent != null && <Change value={c.annualPlan.changePercent} against="vs. last year" />}
              </KpiCard>
              <KpiCard icon="database" tone="green" label="Sales Till Date" value={inr(c.invoicedYtd.value)}
                spark={<Sparkline values={spark("invoicedYtd")} color="#22c55e" label="Sales to date, last 6 months" />}>
                {c.invoicedYtd.changePercent != null && <Change value={c.invoicedYtd.changePercent} against="vs. same period last year" />}
                {byCustomer && <div className="m-kpi-sub">Customer filter: {data.salesBasis}</div>}
              </KpiCard>
              <KpiCard icon="truck" tone="violet" label="Sales Pending" value={inr(c.invoicePending.value)} />
              {c.carryForward && (
                <KpiCard icon="calendar-days" tone="amber" label="Carry Forward Plan" value={inr(c.carryForward.value)}>
                  <div className="m-kpi-sub">{c.carryForward.label} · {c.carryForward.count} open lines</div>
                </KpiCard>
              )}
            </div>

            <SalesPlanning filters={filters} month={f.sm} enabled={ready} onLoaded={setPlan} />

            <div className="m-row-split">
              <SalesVsPlan filters={filters} enabled={ready} />
              <RollingPlan filters={filters} enabled={ready} />
            </div>
          </>
        )}
      </PageState>
    </>
  );
}
