import { useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import useLineEditor from "../../planning/useLineEditor.js";
import { downloadBlob, planningApi } from "../../planning/planningApi.js";
import EmptyDepartment from "../../planning/components/EmptyDepartment.jsx";
import { useDepartment } from "../../planning/pageKit.jsx";
import { usePlanningContext } from "../../shell/PlanningContext.jsx";
import { svg } from "../assets.js";
import { EmpHead } from "../EmployeeShell.jsx";
import EmpGrid from "../components/EmpGrid.jsx";
import { TableTools, dateWeekHint, exportShown, useTableFilters, weekHint } from "../../management/tableFilters.jsx";
import { weekOrder } from "./PlanningWeekPage.jsx";
import { COLORS, DonutRing } from "../components/charts.jsx";
import { ReasonSelect } from "../cells.jsx";
import { fiscalWeekLabel, number, oneDecimal, rupees, rupeesFit } from "../format.js";
import { useAllRows } from "../useGridRows.js";
import { reasonCount, reasonLines } from "../../management/components.jsx";

// Delay Report: three KPI cards, Delay Overview, Delay by Customer and "Delay Order Details". Customer and Planned Week are
// read-only; Reason for Delay is editable (delay-edit), as on the first design.
const icon = (name) => svg("delay", name);
const BASE = {};
const CATEGORY_COLORS = { design: COLORS.violet, process: COLORS.green, rm: COLORS.orange, "raw-material": COLORS.orange, production: COLORS.red, "customer-clearance": "#e840a0", external: "#e840a0", none: "#94a3b8" };
const ROW_COLORS = [COLORS.violet, COLORS.green, COLORS.orange, COLORS.red, "#e840a0"];
const STEP = 100;
const sum = (rows, f) => rows.reduce((a, r) => a + (Number(f(r)) || 0), 0);
const pct = (n, of) => (of > 0 ? Math.min(Math.round((n / of) * 100), 100) : 0);

function Kpi({ tone, iconName, title, value, sub, fill }) {
  return (
    <section className={`e-kpi e-kpi--${tone}`} aria-label={title}>
      <span className="e-kpi-icon"><img src={icon(iconName)} alt="" /></span>
      <h2>{title}</h2>
      <b>{value}</b>
      <p>{sub}</p>
      <span className="e-kpi-bar" aria-hidden="true"><i style={{ width: `${fill}%` }} /></span>
    </section>
  );
}

export default function DelayReportPage() {
  const { context } = usePlanningContext();
  const { param, label, empty, note } = useDepartment(context);
  const [sp, setSp] = useSearchParams();
  const needsReason = sp.get("needsReason") === "1"; // opened from the bell: only the open delays that still need a reason
  const base = useMemo(() => ({ ...BASE, division: param, ...(needsReason ? { needsReason: true } : {}) }), [param, needsReason]);
  const showAll = () => { const p = new URLSearchParams(sp); p.delete("needsReason"); setSp(p); };
  const grid = useAllRows("delays", base);
  const editor = useLineEditor(grid.replace, () => grid.reload());
  const [exporting, setExporting] = useState(false);
  const canDelay = Boolean(context?.capabilities?.includes("delay-edit"));
  const first = grid.first;
  const e = first?.employee;

  const columns = useMemo(() => (!context ? [] : [
    { id: "soNumber", label: "SO Number", w: 88, get: (l) => l.salesOrder, cell: (l) => <span className="e-link-cell">{l.salesOrder}</span> },
    { id: "item", label: "Line Item", w: 60 },
    { id: "schLine", label: "Sch Line", w: 65, get: (l) => l.scheduleLine.padStart(4, "0") },
    { id: "customer", label: "Customer", w: 125, get: (l) => l.customerName, cell: (l) => <span className="e-boxed">{l.customerName}</span> },
    { id: "material", label: "Material Code", w: 85 },
    { id: "description", label: "Description", w: 124, get: (l) => l.product },
    { id: "openQty", label: "Open Qty", w: 68, text: (l) => number(l.openQty) },
    { id: "totalPrice", label: "Total Price (₹)", w: 88, get: (l) => l.totalPrice ?? l.value,
      text: (l) => (l.currency && l.currency !== "INR" ? `${l.currency} ${number(l.value)}` : rupees(l.totalPrice ?? l.value)) },
    { id: "deliveryDate", label: "Customer Delivery Week", w: 104, get: (l) => l.customerDeliveryDate, hint: (l) => dateWeekHint(l.customerDeliveryDate),
      text: (l) => l.customerDeliveryWeekDisplay ?? fiscalWeekLabel(l.customerDeliveryDate),
      cell: (l) => <span className="e-weekdate e-weekdate--year">{l.customerDeliveryWeekDisplay ?? fiscalWeekLabel(l.customerDeliveryDate)}<img src={svg("planning", "calendar-days1")} alt="" /></span> },
    { id: "plannedWeek", label: "Planned Week", w: 104, get: (l) => l.plannedWeekDisplay ?? l.plannedWeekLabel, sortGet: weekOrder,
      hint: (l) => weekHint(l.plannedFy, l.plannedWeek),
      cell: (l) => <span className={`e-chip e-chip--week${l.notPlanned ? "" : " e-chip--blue"}`}>{l.plannedWeekDisplay ?? l.plannedWeekLabel}</span> },
    { id: "delayWeek", label: "Delay by Week", w: 100, get: (l) => (l.isDelayed ? Math.round(l.lateByWeeks) : null),
      cell: (l) => (l.isDelayed ? <span className="e-chip e-chip--red">{Math.round(l.lateByWeeks)}</span> : <span className="e-chip">—</span>) },
    { id: "reason", label: "Reason for Delay", w: 181, get: (l) => l.delayReasonLabel || "No reason",
      values: (l) => (l.delayReasonLabels?.length ? l.delayReasonLabels : l.delayReasonLabel ? [l.delayReasonLabel] : ["No reason"]),
      cell: (l) => <ReasonSelect line={l} context={context} editable={canDelay} status={editor.status[l.lineId]} onSave={editor.save} /> },
  ]), [context, canDelay, editor.status, editor.save]);
  const t = useTableFilters(grid.rows, columns, { column: "delayWeek", dir: "desc" }, "totalPrice", { id: "emp-delays" });
  const [limit, setLimit] = useState(STEP);
  useEffect(() => { setLimit(STEP); }, [t.rows.length, JSON.stringify(t.filters), t.sort]); // eslint-disable-line react-hooks/exhaustive-deps

  const exportExcel = async () => {
    setExporting(true);
    try {
      if (t.activeCount || t.hidden.size) await exportShown("Delay Order Details", t);  // exactly what is shown
      else downloadBlob(await planningApi.xlsx("delays", base), "delay-order-details.xlsx");
    } finally { setExporting(false); }
  };
  const viewAll = () => { t.setFilter("customer", undefined); document.getElementById("e-delay-table")?.scrollIntoView?.({ behavior: "smooth" }); };

  const dash = <span className="e-dash">—</span>;
  const totals = { openQty: number(sum(t.rows, (l) => l.openQty)), totalPrice: rupeesFit(sum(t.rows, (l) => l.totalPrice ?? l.value), { sign: false }),
    deliveryDate: dash, plannedWeek: dash, delayWeek: dash, reason: dash };
  const dist = first?.distribution ?? [];
  const distTotal = Math.round(dist.reduce((s, d) => s + d.count, 0));  // = delayed lines (several reasons are split)
  const head = <EmpHead title="Delay Report" description="Track delayed orders, customer details and reasons for delay." icon={icon("symbol0")} />;

  if (empty) return <>{head}<EmptyDepartment note={note} label={label} className="e-state" /></>;
  return (
    <>
      {head}
      {e && (
        <div className="e-row e-kpis">
          <Kpi tone="red" iconName="frame1" title="Total Delayed Orders" value={e.delayedOrders} sub={`out of ${e.totalOrders} total orders`} fill={pct(e.delayedOrders, e.totalOrders)} />
          <Kpi tone="blue" iconName="frame5" title="Avg. Delay (Days)" value={e.avgDelayDays === null ? "—" : oneDecimal(e.avgDelayDays)}
            sub={e.avgDelayDaysPrevWeek === null ? "no delays last week" : `vs ${oneDecimal(e.avgDelayDaysPrevWeek)} previous week`}
            fill={e.avgDelayDays === null ? 0 : pct(e.avgDelayDays, Math.max(e.avgDelayDays, e.avgDelayDaysPrevWeek ?? 0) * 1.7)} />
          <Kpi tone="green" iconName="frame9" title="On-Time Deliveries" value={e.onTime} sub={`${e.onTimePercent}% of total orders`} fill={e.onTimePercent} />
        </div>
      )}
      {e && (
        <div className="e-row e-delay-charts">
          <section className="e-card e-overview" aria-label="Delay Overview">
            <div><span className="e-badge"><img src={icon("chart-no-axes-column-increasing0")} alt="" /></span><h2>Delay Overview</h2></div>
            <div className="e-overview-body">
              <DonutRing size={137} thickness={26} gap={1.5} track="#f1f5f9" label="Delay overview"
                segments={dist.map((d) => ({ value: d.count, color: CATEGORY_COLORS[d.category] ?? "#94a3b8", label: d.label }))}>
                <b>{distTotal}</b><span>Delayed Orders</span>
              </DonutRing>
              <ul className="e-legend-list">
                {dist.map((d) => (
                  <li key={d.category} title={reasonLines(d) ? `${d.label}: ${reasonCount(d.count)} after splitting lines with several reasons; mentioned ${reasonLines(d)}` : undefined}>
                    <i style={{ background: CATEGORY_COLORS[d.category] ?? "#94a3b8" }} /><span>{d.label}{reasonLines(d) && <small className="e-reason-lines"> ({reasonLines(d)})</small>}</span>
                    <b>{reasonCount(d.count)}</b><em>{d.share}%</em></li>
                ))}
                {dist.length === 0 && <li className="e-none">No delays to show.</li>}
              </ul>
            </div>
          </section>
          <section className="e-card e-bycustomer" aria-label="Delay by Customer">
            <div><span className="e-badge e-badge--blue"><img src={icon("contacts-product1")} alt="" /></span><h2>Delay by Customer</h2>
              <button type="button" className="e-viewall" onClick={viewAll}>View All ›</button></div>
            <div className="e-bc-head"><span>Customer Name</span><span>Delayed Orders</span><span>% of Total</span></div>
            {e.byCustomer.map((c, i) => (
              <div className="e-bc-row" key={c.customer}>
                <span className="e-bc-name">{c.customer}</span><b>{c.count}</b>
                <span className="e-bc-track" aria-hidden="true"><i style={{ width: `${c.share}%`, background: ROW_COLORS[i % ROW_COLORS.length] }} /></span>
                <span className="e-bc-pct">{c.share}%</span>
              </div>
            ))}
            {e.byCustomer.length === 0 && <p className="e-none">No delayed customers.</p>}
          </section>
        </div>
      )}
      <section className="e-sheet e-sheet--delay" aria-label="Delay Order Details" id="e-delay-table">
        <div className="e-sheet-bar">
          <div className="e-sheet-title"><span className="e-sicon e-sicon--cal"><img src={icon("calendar-days1")} alt="" /></span><h2>Delay Order Details</h2></div>
          <div className="e-sheet-tools"><TableTools t={t} /></div>
          {needsReason && (
            <p className="e-needs-reason" role="status">
              Showing {grid.total} open {grid.total === 1 ? "delay that needs" : "delays that need"} a reason
              <button type="button" className="e-linkbtn" onClick={showAll}>Show all delays</button>
            </p>
          )}
          <button type="button" className="e-export" onClick={exportExcel} disabled={exporting}><img src={svg("planning", "file-spreadsheet0")} alt="" /> {exporting ? "Exporting…" : "Export to Excel"}</button>
        </div>
        {grid.error && grid.rows.length === 0 ? (
          <div className="e-state" role="alert"><p>{grid.error.message}</p><button type="button" className="e-btn" onClick={grid.reload}>Try again</button></div>
        ) : (
          <EmpGrid caption="Delay Order Details" t={t} rowKey={(l) => l.lineId} totals={totals} limit={limit} onNearEnd={() => setLimit((n) => n + STEP)}
            busy={grid.loading && grid.rows.length === 0} height="560px" />
        )}
      </section>
    </>
  );
}
