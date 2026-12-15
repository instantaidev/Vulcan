import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api } from "../../api/client.js";
import { path as planningPath } from "../../planning/planningApi.js";
import usePlanning from "../../planning/usePlanning.js";
import { DonutRing } from "../../portal/index.js";
import { MgmtHead, useLineDrawer } from "../ManagementShell.jsx";
import { StackedBars } from "../charts.jsx";
import { Card, Change, FilterStrip, KpiCard, PageState, Pill, inr, reasonCount, reasonLines } from "../components.jsx";
import Icon from "../icons.jsx";
import useManagementFilters from "../useManagementFilters.js";
import { FilterBody, FilterHead, TableTools, calMonth, exportShown, useTableFilters, weekHint } from "../tableFilters.jsx";

// Delays by Customer (design D6 of management-layout-v2, re-flowed by client-feedback-screens-nov D4): the line-level table
// (sortable, 50 rows at a time) across the width under Total Delays and Delays by Reason, Division-wise Delays beside the Delay List by Customer,
// Oldest Open Delays across the width, and the Excel export. There is no date range: the page covers the financial year and every open delay.
const STATUSES = [{ value: "open", label: "Open delays" }, { value: "late", label: "Dispatched late" }];
const REASON_COLORS = ["#2451f6", "#f59e0b", "#8b5cf6", "#22c55e", "#ef4444", "#14b8a6", "#ec4899", "#94a3b8"];
const BUCKET_COLORS = { "1-2": "#22c55e", "3-4": "#f59e0b", "over-4": "#ef4444" };
const lateTone = (w) => (w > 8 ? "red" : "amber");

function MiniBars({ tone }) {
  return <span className={`m-minibars tone-${tone}`} aria-hidden="true"><i /><i /><i /></span>;
}

const fmtDate = (iso) => (iso ? new Date(`${iso}T00:00:00`).toLocaleDateString("en-IN", { day: "2-digit", month: "short", year: "numeric" }) : "—");
const dateText = (key) => (r) => (r[key] ? fmtDate(r[key]) : "");
const RENDER_STEP = 100;
  // rows drawn at a time; the next ones as the scroll nears the end

/** Draw `step` more rows each time the scroll box nears its end (every row is loaded; this keeps the page light). */
function useRenderLimit(deps) {
  const [limit, setLimit] = useState(RENDER_STEP);
  useEffect(() => { setLimit(RENDER_STEP); }, deps); // eslint-disable-line react-hooks/exhaustive-deps
  const onScroll = (e) => {
    const el = e.currentTarget;
    if (el.scrollTop + el.clientHeight >= el.scrollHeight - 120) setLimit((n) => n + RENDER_STEP);
  };
  return { limit, onScroll };
}

// Oldest Open Delays: every open delay of the customers in view, oldest first, on the page itself (client, 3 Dec 2026).
const oldestColumns = (openLine) => [
  { id: "soLine", label: "SO / Line", cell: (o) => <button type="button" className="m-link" onClick={() => openLine(o.lineId, o.soLine)}>{o.soLine}</button> },
  { id: "customer", label: "Customer" }, { id: "division", label: "Division" },
  { id: "deliveryDate", label: "Customer Delivery Date", text: dateText("deliveryDate"), cell: (o) => fmtDate(o.deliveryDate) },
  { id: "plannedWeek", label: "Planned Week", sortGet: (o) => `${o.plannedFy ?? ""}-${String(o.plannedWeekNo ?? "").padStart(2, "0")}`, hint: (o) => weekHint(o.plannedFy, o.plannedWeekNo) },
  { id: "lateByWeeks", label: "Late By (weeks)", num: true, cell: (o) => <Pill tone={lateTone(o.lateByWeeks)}>{o.lateByWeeks} wk</Pill> },
  { id: "reason", label: "Reason", get: (o) => o.reason || "No reason yet", values: (o) => (o.reasons?.length ? o.reasons : ["No reason yet"]) },
  { id: "status", label: "Status", get: (o) => o.status?.label },
  { id: "value", label: "Value", num: true, text: (o) => inr(o.value) },
];

function OldestTable({ rows, openLine }) {
  const columns = useMemo(() => oldestColumns(openLine), [openLine]);
  const tf = useTableFilters(rows, columns, { column: "lateByWeeks", dir: "desc" }, "value", { id: "oldest-delays-v2" });
  const { limit, onScroll } = useRenderLimit([tf.rows.length, JSON.stringify(tf.filters), tf.sort]);
  const [exporting, setExporting] = useState(false);
  const exportRows = async () => { setExporting(true); try { await exportShown("Oldest open delays", tf); } finally { setExporting(false); } };
  return (
    <Card id="m-oldest" icon="files" title="Oldest Open Delays" subtitle={`${rows.length} open delays, all customers in view`}
      action={(
        <div className="m-card-tools">
          <TableTools t={tf} noun="delays" />
          <button type="button" className="m-refresh-btn is-export" onClick={exportRows} disabled={exporting || !rows.length}>
            <Icon name="download" size={15} /><span>{exporting ? "Exporting…" : "Excel"}</span>
          </button>
        </div>
      )}>
      <div className="m-scroll" onScroll={onScroll} tabIndex={0} role="region" aria-label="Oldest open delays, scrollable">
        <table className="m-table">
          <FilterHead t={tf} />
          <FilterBody t={tf} rowKey={(o) => o.lineId} limit={limit} empty="No open delays." />
        </table>
      </div>
    </Card>
  );
}

const PAGE = 100;  // the server's largest page
const linesColumns = (openLine) => [
  { id: "soNumber", label: "SO Number", cell: (r) => <button type="button" className="m-link" onClick={() => openLine(r.lineId, `${r.soNumber}/${r.lineItem}`)}>{r.soNumber}</button> },
  { id: "lineItem", label: "Line Item" }, { id: "schLine", label: "Sch Line" },
  { id: "customer", label: "Customer" }, { id: "division", label: "Division" }, { id: "material", label: "Material Code" },
  { id: "description", label: "Description", className: "m-desc", cell: (r) => <span title={r.description}>{r.description}</span> },
  { id: "orderQty", label: "Order Qty", num: true }, { id: "openQty", label: "Open Qty", num: true },
  { id: "totalPrice", label: "Total Price", num: true, text: (r) => inr(r.totalPrice) },
  { id: "deliveryDate", label: "Customer Delivery Date", text: dateText("deliveryDate"), cell: (r) => fmtDate(r.deliveryDate) },
  { id: "releaseStatus", label: "SO Release Status", get: (r) => r.releaseStatus?.label, cell: (r) => <Pill tone={r.releaseStatus.tone}>{r.releaseStatus.label}</Pill> },
  { id: "plannedWeek", label: "Planned Week", sortGet: (r) => `${r.plannedFy ?? 9999}-${String(r.plannedWeekNo ?? 99).padStart(2, "0")}`, hint: (r) => weekHint(r.plannedFy, r.plannedWeekNo) },
  { id: "plannedMonth", label: "Planned Month", sortGet: (r) => r.plannedYm ?? "9999", calendar: calMonth((r) => (r.notPlanned ? null : r.plannedYm)) },
  { id: "delayReason", label: "Delay Reason", get: (r) => r.delayReason || "No reason yet", values: (r) => (r.delayReasons?.length ? r.delayReasons : ["No reason yet"]) },
];

/** The line-level table: every line of the page filters is loaded (100 at a time), then sorted and filtered here like
 * every other table; rows are drawn 100 at a time as the scroll nears the end. */
function LinesTable({ filters }) {
  const [state, setState] = useState({ rows: [], total: 0, loading: true, error: null });
  const { openLine } = useLineDrawer();
  const columns = useMemo(() => linesColumns(openLine), [openLine]);
  const tf = useTableFilters(state.rows, columns, { column: "soNumber", dir: "asc" }, "totalPrice", { id: "delayed-lines" });
  const { limit, onScroll } = useRenderLimit([tf.rows.length, JSON.stringify(tf.filters), tf.sort]);
  const seq = useRef(0);
  const key = JSON.stringify({ division: filters.division, customer: filters.customer, status: filters.status, week: filters.week || undefined });

  const fetchAll = useCallback(async () => {
    const id = ++seq.current;
    setState((s) => ({ ...s, loading: true, error: null }));
    try {
      let rows = [], total = Infinity;
      while (rows.length < total) {
        const d = await api(planningPath("delays/lines", { ...JSON.parse(key), sort: "soNumber", dir: "asc", offset: rows.length, limit: PAGE }));
        if (id !== seq.current) return;
        rows = [...rows, ...d.rows]; total = d.total;
        if (!d.rows.length) break;
      }
      setState({ rows, total, loading: false, error: null });
    } catch (error) { if (id === seq.current) setState((s) => ({ ...s, loading: false, error })); }
  }, [key]);
  useEffect(() => { fetchAll(); }, [fetchAll]);

  const [exporting, setExporting] = useState(false);
  const exportRows = async () => { setExporting(true); try { await exportShown("Delayed lines", tf); } finally { setExporting(false); } };
  const n = tf.visibleColumns.length;
  return (
    <Card id="m-lines" icon="clock-3" title="Delayed lines" subtitle={`${state.total} lines in view.`}
      action={(
        <div className="m-card-tools">
          <TableTools t={tf} />
          <button type="button" className="m-refresh-btn is-export" onClick={exportRows} disabled={exporting || state.loading}>
            <Icon name="download" size={15} /><span>{exporting ? "Exporting…" : "Excel"}</span>
          </button>
        </div>
      )}>
      <div className="m-scroll" onScroll={onScroll} tabIndex={0} role="region" aria-label="Delayed lines, scrollable">
        <table className="m-table">
          <FilterHead t={tf} />
          <FilterBody t={tf} rowKey={(r) => r.lineId} limit={limit} empty={state.loading || state.error ? null : "No lines for these filters."}>
            {state.loading && <tr><td colSpan={n} className="m-empty" aria-live="polite">Loading…</td></tr>}
            {state.error && <tr><td colSpan={n} className="m-empty" role="alert">Could not load the lines. <button type="button" className="m-link" onClick={fetchAll}>Try again</button></td></tr>}
          </FilterBody>
        </table>
      </div>
    </Card>
  );
}

export default function DelaysByCustomerPage() {
  const { values: f, set, divisions, customers, ready } = useManagementFilters({
    allowed: { status: (v) => v.split(",").every((x) => STATUSES.some((s) => s.value === x)), week: (v) => /^W([1-9]|[1-4]\d|5[0-3])$/.test(v) },
    defaults: { status: "", week: "" },
  });
  const params = { division: f.division, customer: f.customer, status: f.status || undefined, week: f.week || undefined };
  const { data, loading, error, reload } = usePlanning("delays/by-customer", params, { enabled: ready });
  const { openLine } = useLineDrawer();

  const k = data?.kpiChanges;
  const reasons = data?.reasons ?? [];
  const totalReasons = Math.round(reasons.reduce((s, r) => s + r.count, 0));  // = delayed lines (several reasons are split)

  return (
    <>
      <div className="m-intro">
        <MgmtHead icon="clock-3" title="Delays by Customer" description="All divisions, customer-wise SOs, sales, delays and reasons." />
        <FilterStrip filters={f} set={set} divisions={divisions} customers={customers} clearKeys={["week"]}
          extra={[{ key: "status", label: "Status", options: STATUSES, multi: true, allLabel: "All status", noun: "statuses" }]} />
      </div>
      <PageState loading={loading && !data} error={error} onRetry={reload}>
        {data && !(data?.kpiChanges && data?.divisionBuckets) && <div className="m-state" role="status">This page needs a newer server. Restart the backend.</div>}
        {data?.kpiChanges && data?.divisionBuckets && (
          <>
            {/* 11 Dec 2026 (client): the delayed-lines table runs across the full width, like the tables on the Sales and
                Frozen pages; Total Delays and Delays by Reason sit in a row above it */}
            <div className="m-row m-row-delay-sum">
              <KpiCard icon="clock-3" tone="red" label="Total Delays" value={k.totalDelays.value} spark={<MiniBars tone="blue" />}>
                <Change value={k.totalDelays.changePercent} goodWhenUp={false} against={`vs last week (${k.totalDelays.comparedWith})`} />
              </KpiCard>
              <Card id="m-reasons" icon="files" title="Delays by Reason" subtitle={`${totalReasons} delayed lines`}>
                <div className="m-donut">
                  <DonutRing size={170} thickness={30} label="Open delays by reason"
                    segments={reasons.map((r, i) => ({ value: r.count, color: REASON_COLORS[i % REASON_COLORS.length], label: r.label }))}>
                    <b className="m-donut-total">{totalReasons}</b><span className="m-donut-cap">Total Delays</span>
                  </DonutRing>
                  <ul className="m-donut-legend">
                    {reasons.map((r, i) => (
                      <li key={r.category} title={reasonLines(r) ? `${r.label}: ${reasonCount(r.count)} after splitting lines with several reasons; mentioned ${reasonLines(r)}` : undefined}>
                        <i style={{ background: REASON_COLORS[i % REASON_COLORS.length] }} /><span>{r.label}{reasonLines(r) && <small className="m-reason-lines"> ({reasonLines(r)})</small>}</span>
                        <b>{reasonCount(r.count)}</b><em>{Math.round(r.share)}%</em></li>
                    ))}
                    {!reasons.length && <li className="m-empty">No open delays.</li>}
                  </ul>
                </div>
              </Card>
            </div>
            <LinesTable filters={f} />

            <div className="m-row m-row-wide">
              <Card id="m-div-bars" icon="chart-bars" title="Division-wise Delays">
                {data.divisionBuckets.length
                  ? <StackedBars caption="Open delays by department and weeks late" rows={data.divisionBuckets}
                      keys={data.ageBuckets.map((b) => ({ id: b.id, label: `Delayed ${b.label.toLowerCase()}`, color: BUCKET_COLORS[b.id] }))} />
                  : <p className="m-empty">No open delays.</p>}
              </Card>
              <Card id="m-by-cust" icon="circle-dot" title="Delay List by Customer" subtitle="Top 5 customers by delayed orders">
                <ol className="m-rank-list">
                  {data.delayListByCustomer.map((r, i) => {
                    const max = data.delayListByCustomer[0]?.count || 1;
                    return (
                      <li key={r.customerId}><span>{i + 1}.</span><span className="m-rank-name" title={r.customer}>{r.customer}</span>
                        <span className="m-mini-track"><span style={{ width: `${(r.count / max) * 100}%` }} /></span><b>{r.count}</b></li>
                    );
                  })}
                  {!data.delayListByCustomer.length && <li className="m-empty">No delayed orders.</li>}
                </ol>
                <label className="m-period">
                  <span>Filter by period:</span>
                  <select value={f.week || "all"} onChange={(e) => set({ week: e.target.value === "all" ? "" : e.target.value })}>
                    {data.weekOptions.map((w) => <option key={w.id} value={w.id}>{w.label}</option>)}
                  </select>
                </label>
              </Card>
            </div>

            <OldestTable rows={data.oldest} openLine={openLine} />
          </>
        )}
      </PageState>
    </>
  );
}
