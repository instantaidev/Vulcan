import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api } from "../api/client.js";
import { downloadBlob, path, planningApi } from "../planning/planningApi.js";
import CardList from "../shell/CardList.jsx";
import ScrollTable from "../shell/ScrollTable.jsx";
import { PairChart } from "./charts.jsx";
import { Card, Pill, inr } from "./components.jsx";
import Icon from "./icons.jsx";
import { FilterBody, FilterFoot, FilterHead, TableExport, TableTools, calMonth, exportShown, useTableFilters, weekHint } from "./tableFilters.jsx";
import { useOnDataRefreshed } from "../shell/dataRefreshed.js";

// Blocks of the management Sales Overview (live) and Frozen Plan & Efficiency pages
// (change management-sales-and-frozen-plan-pages, client 27 Nov 2026).

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
export const monthLabel = (ym) => `${MONTHS[Number(ym.slice(5)) - 1]} ${ym.slice(2, 4)}`;
const fmtDate = (iso) => (iso ? new Date(`${iso}T00:00:00`).toLocaleDateString("en-IN", { day: "2-digit", month: "short", year: "numeric" }) : "—");
const qty = (n) => (n == null ? "—" : Number(n).toLocaleString("en-IN", { maximumFractionDigits: 3 }));
const clock = (d) => d.toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit" });

/** Loads a live block; `refresh()` asks the server to re-read the planning table first. Returns { data, loading, error, updatedAt }. */
export function useLive(endpoint, params, { enabled = true } = {}) {
  const [state, setState] = useState({ data: null, loading: enabled, error: null, updatedAt: null });
  const key = JSON.stringify(params ?? {});
  const seq = useRef(0);
  const load = useCallback((refresh) => {
    const id = ++seq.current;
    setState((s) => ({ ...s, loading: true, error: null }));
    api(path(endpoint, { ...params, refresh: refresh || undefined }))
      .then((data) => { if (id === seq.current) setState({ data, loading: false, error: null, updatedAt: new Date() }); })
      .catch((error) => { if (id === seq.current) setState((s) => ({ ...s, loading: false, error })); });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [endpoint, key]);
  useEffect(() => { if (enabled) load(false); }, [load, enabled]);
  useOnDataRefreshed(() => { if (enabled) load(true); });  // fresh SAP data (Refresh from SAP finished)
  return { ...state, refresh: () => load(true) };
}

export function RefreshButton({ onClick, busy, updatedAt, label }) {
  return (
    <span className="m-refresh">
      {updatedAt && <span className="m-refresh-time">Updated {clock(updatedAt)}</span>}
      <button type="button" className="m-refresh-btn" onClick={onClick} disabled={busy} aria-label={label} title={label}>
        <Icon name="refresh-cw" size={15} /><span>{busy ? "Refreshing…" : "Refresh"}</span>
      </button>
    </span>
  );
}

function MonthSelect({ label, value, months, onChange }) {
  return (
    <label className="m-period">
      <span className="sr-only">{label}</span>
      <select aria-label={label} value={value} onChange={(e) => onChange(e.target.value)}>
        {months.map((m) => <option key={m.month} value={m.month}>{m.label}</option>)}
      </select>
    </label>
  );
}

function ExportButton({ onClick, busy }) {
  return (
    <button type="button" className="m-refresh-btn is-export" onClick={onClick} disabled={busy}>
      <Icon name="download" size={15} /><span>{busy ? "Exporting…" : "Excel"}</span>
    </button>
  );
}

/** An order line as a card on a phone: SO / line / schedule line and customer, then the key figures, with the rest under "More". */
const lineTitle = (r) => ({ main: `${r.salesOrder} / ${r.item} / ${String(r.scheduleLine).padStart(4, "0")}`, sub: r.customerName });
const LINE_TITLE_KEYS = ["salesOrder", "item", "scheduleLine", "customerName"];

/** Sort choices of the phone cards: the heading sorts of the table, in both directions, as one select. */
function phoneSortOptions(columns, valueKey) {
  const out = [];
  for (const c of columns.filter((x) => x.sort !== false)) {
    const first = c.id === valueKey ? ["desc", "asc"] : ["asc", "desc"];
    const words = c.id === valueKey ? { desc: "highest first", asc: "lowest first" } : { asc: "earliest first", desc: "latest first" };
    for (const dir of first) out.push({ value: `${c.id}:${dir}`, label: `${c.label.replace(" (₹)", "")} – ${words[dir]}` });
  }
  return out;
}
const CARD_PAGE = 25;
function PhoneLines({ label, columns, cardOf, rows, valueKey, sort, setSort, totals, keyKeys, empty }) {
  const options = phoneSortOptions(columns, valueKey);
  const current = `${sort.column}:${sort.dir}`;
  // The whole month is already loaded; the cards are drawn 25 at a time so the page stays light.
  const [shown, setShown] = useState(CARD_PAGE);
  useEffect(() => { setShown(CARD_PAGE); }, [rows.length, current]);
  return (
    <CardList label={label} columns={asCardColumns(columns, cardOf)} rows={rows.slice(0, shown)} hasMore={rows.length > shown} auto={false} onNearEnd={() => setShown((n) => n + CARD_PAGE)} rowKey={(r) => r.lineId} title={lineTitle} titleKeys={LINE_TITLE_KEYS} keyKeys={keyKeys}
      totals={totals} empty={empty}
      sort={{ options: options.some((o) => o.value === current) ? options : [{ value: current, label: "Default order" }, ...options], value: current,
        onChange: (v) => { const [column, dir] = v.split(":"); setSort({ column, dir }); } }} />
  );
}

// ------------------------------------------------------------------------------------------------ Sales Planning (live)
// Every column sorts and has the same Excel-like filter (tableFilters.jsx). `text` is what the filter list shows.
const shown = (f, key) => (r) => (r[key] == null || r[key] === "" ? "" : f(r[key]));
const titled = (key) => (r) => <span title={r[key] ?? ""}>{r[key] || "—"}</span>;
/** Planned week in time order ("Not planned" last). */
export const weekOrder = (r) => (r.notPlanned || !r.plannedWeek ? "9999-99" : `${r.plannedFy}-${String(r.plannedWeek).padStart(2, "0")}`);
const LINE_COLUMNS_HEAD = [
  { id: "salesOrder", label: "SO Number" }, { id: "item", label: "Line Item" },
  { id: "scheduleLine", label: "Sch Line", get: (r) => String(r.scheduleLine).padStart(4, "0") },
  { id: "customerName", label: "Customer", className: "m-desc", cell: titled("customerName") },
  { id: "divisionLabel", label: "Division" }, { id: "material", label: "Material Code" },
  { id: "product", label: "Description", className: "m-desc", cell: titled("product") },
  { id: "customerPo", label: "Customer PO Number", cell: (r) => r.customerPo || "—" },
  { id: "status", label: "SO Release Status", get: (r) => r.statusPill?.label ?? r.status, cell: (r) => <Pill tone={r.statusPill.tone}>{r.statusPill.label}</Pill> },
  { id: "qty", label: "Order Qty", num: true, text: shown(qty, "qty") },
  { id: "openQty", label: "Open Qty", num: true, text: shown(qty, "openQty") },
];
// Client, 3 Dec 2026: Customer Delivery Date and Planned Week use the Excel-like checkbox list; Planned Month the calendar
const DELIVERY_COLUMN = { id: "customerDeliveryDate", label: "Customer Delivery Date", text: shown(fmtDate, "customerDeliveryDate"), cell: (r) => fmtDate(r.customerDeliveryDate) };
const REMARKS_COLUMN = { id: "remarks", label: "Remarks", className: "m-desc", cell: titled("remarks") };
const PLANNING_COLUMNS = [
  ...LINE_COLUMNS_HEAD,
  { id: "value", label: "Total Price (₹)", num: true, text: shown(inr, "value") },
  DELIVERY_COLUMN,
  { id: "plannedWeekDisplay", label: "Planned Week", sortGet: weekOrder, hint: (r) => (r.notPlanned ? undefined : weekHint(r.plannedFy, r.plannedWeek)) },
  REMARKS_COLUMN,
];
const sumOf = (rows, key) => rows.reduce((a, r) => a + (Number(r[key]) || 0), 0);
/** The cells of the phone card, by column id (the table draws the same values inline). */
const planningCard = (r) => ({
  salesOrder: r.salesOrder, item: r.item, scheduleLine: String(r.scheduleLine).padStart(4, "0"), customerName: r.customerName, divisionLabel: r.divisionLabel,
  material: r.material, product: r.product, customerPo: r.customerPo || "—", status: <Pill tone={r.statusPill.tone}>{r.statusPill.label}</Pill>,
  qty: qty(r.qty), openQty: qty(r.openQty), value: inr(r.value), customerDeliveryDate: fmtDate(r.customerDeliveryDate), plannedWeekDisplay: r.plannedWeekDisplay, remarks: r.remarks || "—",
});
const asCardColumns = (columns, cardOf) => columns.map((c) => ({ key: c.id, label: c.label.replace(" (₹)", ""), cell: (r) => cardOf(r)[c.id] }));

/** Sales Planning – <months>: the planning table as the planners keep it, for the months chosen in the filter strip
 * (default the current month), all divisions in view. Dispatched lines stay in; the status filter removes them. */
export function SalesPlanning({ filters, month, enabled, onLoaded }) {
  const params = { division: filters.division, customer: filters.customer, month: month || undefined };
  const { data, loading, error, updatedAt, refresh } = useLive("sales-planning", params, { enabled });
  useEffect(() => { if (data && onLoaded) onLoaded({ months: data.months, monthOptions: data.monthOptions, currentMonth: data.currentMonth }); }, [data, onLoaded]);
  const tf = useTableFilters(data?.rows ?? [], PLANNING_COLUMNS, { column: "plannedWeekDisplay", dir: "asc" }, "value", { id: "sales-planning" });
  const { rows: sorted, sort, setSort } = tf;
  const phone = false;  // client, 28 Nov 2026: phones get the table too (scrolls both ways), not cards
  const [exporting, setExporting] = useState(false);
  const exportXlsx = async () => {
    setExporting(true);
    try {
      if (tf.activeCount || tf.hidden.size) await exportShown(`Sales Planning ${data?.label ?? ""}`, tf);  // only what is shown
      else downloadBlob(await planningApi.xlsx("sales-planning", params), "sales-planning.xlsx");
    } finally { setExporting(false); }
  };
  // The totals add up the rows in view: all of them, or those the column filters leave
  const t = data && (tf.activeCount ? { ...data.total, orderQty: sumOf(sorted, "qty"), openQty: sumOf(sorted, "openQty"), value: sumOf(sorted, "value"),
    sold: sumOf(sorted, "soldValue"), pending: sumOf(sorted, "pendingValue") } : data.total);
  const count = tf.activeCount ? sorted.length : data?.count;
  return (
    <Card id="m-sales-planning" icon="files" className="m-span" title="Sales Plan"
      subtitle={data ? `${count} lines · Sold ${inr(t.sold ?? 0)} · Pending ${inr(t.pending ?? 0)}` : undefined}
      action={(
        <div className="m-card-tools">
          <TableTools t={tf} />
          <RefreshButton onClick={refresh} busy={loading} updatedAt={updatedAt} label="Refresh the sales planning table" />
          <ExportButton onClick={exportXlsx} busy={exporting} />
        </div>
      )}>
      {error && <div className="m-state" role="alert">Could not load the sales planning. <button type="button" className="m-link" onClick={refresh}>Try again</button></div>}
      {!data && !error && <div className="m-state" aria-live="polite">Loading…</div>}
      {data && phone && (
        <PhoneLines label="Sales planning" columns={PLANNING_COLUMNS} cardOf={planningCard} rows={sorted} valueKey="value" sort={sort} setSort={setSort}
          keyKeys={["value", "plannedWeekDisplay", "status", "customerDeliveryDate"]} empty={data.months?.length === 1 && data.months[0] === "none" ? "No lines are waiting to be planned for these filters." : `Nothing is planned in ${data.label} for these filters.`}
          totals={sorted.length ? { heading: `Total · ${count} lines`, items: [{ label: "Total Price", value: inr(t.value) }, { label: "Open Qty", value: qty(t.openQty) }] } : undefined} />
      )}
      {data && !phone && (
        <div className="m-scroll m-full-scroll" tabIndex={0} role="region" aria-label="Sales planning, scrollable">
          <table className="m-table m-frozen-table">
            <FilterHead t={tf} />
            <FilterBody t={tf} rowKey={(r) => r.lineId} rowClass={(r) => (r.done ? "is-done" : "")} empty={data.months?.length === 1 && data.months[0] === "none" ? "No lines are waiting to be planned for these filters." : `Nothing is planned in ${data.label} for these filters.`} />
            {sorted.length > 0 && (
              <FilterFoot t={tf} label={`Total (${count} lines)`} values={{ qty: qty(t.orderQty), openQty: qty(t.openQty), value: inr(t.value) }} />
            )}
          </table>
        </div>
      )}
    </Card>
  );
}

// ------------------------------------------------------------------------------------------------ Sales vs plan (live)
/** Sales Overview (client, 3 Dec 2026): each month's invoices against the live plan of that month (the Sales Planning
 * table's total). Months before the planning table started read "No plan"; months to come have no invoiced bar yet.
 * Refresh re-reads the planning table, as the planners keep changing it. */
export function SalesVsPlan({ filters, enabled }) {
  const params = { division: filters.division, customer: filters.customer };
  const { data, loading, error, updatedAt, refresh } = useLive("sales-vs-plan", params, { enabled });
  return (
    <Card id="m-trend-chart" icon="chart-pie" title="Sales Trend" subtitle={data ? `₹ Cr · ${data.fyLabel}` : undefined}
      action={(
        <div className="m-card-tools">
          <div className="m-legend"><span><i className="is-sales" />Sales (Invoiced)</span><span><i className="is-target" />Sales (Planned)</span></div>
          <RefreshButton onClick={refresh} busy={loading} updatedAt={updatedAt} label="Refresh the sales plan from the planning table" />
        </div>
      )}>
      {error && <div className="m-state" role="alert">Could not load the sales trend. <button type="button" className="m-link" onClick={refresh}>Try again</button></div>}
      {!data && !error && <div className="m-state" aria-live="polite">Loading…</div>}
      {data && (
        <PairChart data={data.months.map((m) => ({ label: m.label, a: m.invoiced, b: m.planned }))}
          names={["Sales (Invoiced)", "Sales (Planned)"]} missingB="No plan" missingA="Not yet" caption="Monthly invoiced sales and planned sales" />
      )}
    </Card>
  );
}

/** Target vs achieved (moved from Sales Overview to Frozen Plan & Efficiency, client 3 Dec 2026): invoiced vs frozen target. */
export function TargetTrend({ trend, fyLabel, month }) {
  return (
    <Card id="m-target-trend" icon="chart-pie" className="m-span" title="Sales Trend" subtitle={`₹ Cr · ${fyLabel}${month ? ` · ${monthLabel(month)} highlighted` : ""}`}
      action={<div className="m-legend"><span><i className="is-sales" />Sales (Invoiced)</span><span><i className="is-target" />Target (Frozen)</span></div>}>
      <PairChart data={(trend ?? []).map((m) => ({ key: m.month, label: m.label, a: m.sales, b: m.target }))} highlight={month}
        names={["Sales (Invoiced)", "Target (Frozen)"]} missingB="Not frozen yet" missingA="Not yet" caption="Monthly invoiced sales and frozen target" />
    </Card>
  );
}

// ------------------------------------------------------------------------------------------------ Rolling plan (live)
export function RollingPlan({ filters, enabled }) {
  const params = { division: filters.division, customer: filters.customer };
  const { data: rolling, loading, error, updatedAt, refresh } = useLive("rolling", params, { enabled });
  const columns = useMemo(() => [
    { id: "label", label: "MRP Controller / Division", rowHeader: true },
    ...(rolling?.months ?? []).map((m, j) => ({ id: `m${j}`, label: m.label, num: true, get: (r) => r.months[j], text: (r) => inr(r.months[j]),
      className: (r) => (r.months[j] ? "" : "m-zero") })),
    { id: "total", label: "Total", num: true, text: (r) => inr(r.total), cell: (r) => <b>{inr(r.total)}</b> },
  ], [rolling]);
  const tf = useTableFilters(rolling?.rows ?? [], columns, { column: null, dir: "asc" }, undefined, { id: "rolling-plan" });
  const monthTotals = (rolling?.months ?? []).map((_, j) => tf.rows.reduce((a, r) => a + (r.months[j] || 0), 0));
  const foot = rolling && Object.fromEntries([
    ...(tf.activeCount ? monthTotals : rolling.grandTotal.months).map((v, j) => [`m${j}`, inr(v)]),
    ["total", inr(tf.activeCount ? monthTotals.reduce((a, v) => a + v, 0) : rolling.grandTotal.total)],
  ]);
  return (
    <Card id="m-rolling" icon="files" title="Rolling 3-month sales plan – open lines"
      action={(
        <div className="m-card-tools">
          <TableTools t={tf} noun="divisions" />
          {rolling && <span className="m-chip">{rolling.divisionCount} Divisions</span>}
          <RefreshButton onClick={refresh} busy={loading} updatedAt={updatedAt} label="Refresh the rolling plan" />
          <TableExport t={tf} title="Rolling 3-month sales plan" />
        </div>
      )}>
      {error && <div className="m-state" role="alert">Could not load the rolling plan. <button type="button" className="m-link" onClick={refresh}>Try again</button></div>}
      {!rolling && !error && <div className="m-state" aria-live="polite">Loading…</div>}
      {rolling && (
        <ScrollTable label="Rolling 3-month sales plan">
          <table className="m-table">
            <FilterHead t={tf} />
            <FilterBody t={tf} rowKey={(r) => r.divisionId} empty="No department in view." />
            <FilterFoot t={tf} label="Monthly total" values={foot} />
          </table>
        </ScrollTable>
      )}
    </Card>
  );
}

// ------------------------------------------------------------------------------------------------ Frozen Orders
const frozenCard = (r) => ({ ...planningCard(r), frozenValue: inr(r.frozenValue), plannedWeek: r.plannedWeekDisplay, plannedMonth: monthLabel(r.plannedMonth) });
const FROZEN_COLUMNS = [
  ...LINE_COLUMNS_HEAD,
  { id: "frozenValue", label: "Total Price (₹)", num: true, text: shown(inr, "frozenValue") },
  DELIVERY_COLUMN,
  { id: "plannedWeek", label: "Planned Week", get: (r) => r.plannedWeekDisplay, sortGet: weekOrder, hint: (r) => weekHint(r.plannedFy, r.plannedWeek) },
  { id: "plannedMonth", label: "Planned Month", get: (r) => monthLabel(r.plannedMonth), sortGet: (r) => r.plannedMonth, calendar: calMonth((r) => r.plannedMonth) },
  REMARKS_COLUMN,
];

/** Frozen Orders: the lines of a month's frozen list, read-only, all divisions unless the Division filter narrows it. */
export function FrozenOrders({ orders, month, onMonth, onExport, exporting }) {
  const tf = useTableFilters(orders.rows, FROZEN_COLUMNS, { column: "customerDeliveryDate", dir: "asc" }, "frozenValue", { id: "frozen-orders" });
  const { rows, sort, setSort } = tf;
  const phone = false;  // client, 28 Nov 2026: phones get the table too (scrolls both ways), not cards
  const t = tf.activeCount ? { ...orders.total, orderQty: sumOf(rows, "qty"), openQty: sumOf(rows, "openQty"), value: sumOf(rows, "frozenValue") } : orders.total;
  const count = tf.activeCount ? rows.length : orders.count;
  const [ownExport, setOwnExport] = useState(false);
  // With column filters on (or columns hidden), the Excel holds exactly what is shown; otherwise the page's full export
  const exportXlsx = tf.activeCount || tf.hidden.size
    ? async () => { setOwnExport(true); try { await exportShown(`Frozen Orders ${orders.label}`, tf); } finally { setOwnExport(false); } }
    : onExport;
  const subtitle = orders.frozen
    ? `${orders.count} frozen lines, ${inr(orders.total.value)}${orders.missing ? ` · ${orders.missing} no longer in SAP` : ""}`
    : `${orders.label} is not frozen yet`;
  return (
    <Card id="m-frozen" icon="files" className="m-span" title={`Frozen Orders – ${orders.label}`} subtitle={subtitle}
      action={(
        <div className="m-card-tools">
          <TableTools t={tf} />
          {onMonth && <MonthSelect label="Frozen month" value={month || orders.month} months={orders.months} onChange={onMonth} />}
          {exportXlsx && <ExportButton onClick={exportXlsx} busy={exporting || ownExport} />}
        </div>
      )}>
      {phone ? (
        <PhoneLines label="Frozen orders" columns={FROZEN_COLUMNS} cardOf={frozenCard} rows={rows} valueKey="frozenValue" sort={sort} setSort={setSort}
          keyKeys={["frozenValue", "plannedWeek", "status", "customerDeliveryDate"]} empty={orders.frozen ? "No frozen lines for these filters." : `${orders.label} is not frozen yet.`}
          totals={rows.length ? { heading: `Total · ${count} lines`, items: [{ label: "Total Price", value: inr(t.value) }, { label: "Open Qty", value: qty(t.openQty) }] } : undefined} />
      ) : (
      <div className="m-scroll m-full-scroll" tabIndex={0} role="region" aria-label="Frozen orders, scrollable">
        <table className="m-table m-frozen-table">
          <FilterHead t={tf} />
          <FilterBody t={tf} rowKey={(r) => r.lineId} empty={orders.frozen ? "No frozen lines for these filters." : `${orders.label} is not frozen yet.`} />
          {rows.length > 0 && (
            <FilterFoot t={tf} label={`Total (${count} lines)`} values={{ qty: qty(t.orderQty), openQty: qty(t.openQty), frozenValue: inr(t.value) }} />
          )}
        </table>
      </div>
      )}
    </Card>
  );
}

// ------------------------------------------------------------------------------------------------ Efficiency
export function Efficiency({ report }) {
  return report.rule === "invoice-ready" ? <InvoiceReadyEfficiency report={report} /> : <LegacyEfficiency report={report} />;
}

const pctText = (v) => (v == null ? "—" : `${v.toFixed(1)}%`);
const pctCell = (v, strong = true) => (v == null ? "—" : strong ? <b className="m-eff-pct">{v.toFixed(1)}%</b> : <b>{v.toFixed(1)}%</b>);
/** "Not frozen" / "—" for a month without figures, shown in the first figure column. */
const markOf = (r) => (r.state === "not-frozen" ? "Not frozen" : r.state === "future" ? "—" : null);
const effLabelColumn = (monthly) => ({
  id: "label", label: monthly ? "Month" : "Division", rowHeader: true,
  get: (r) => (monthly ? monthLabel(r.month) : r.label), sortGet: (r) => r.month ?? r.label,
  ...(monthly ? { calendar: calMonth((r) => r.month, null) } : {}),
});

function LegacyEfficiency({ report }) {
  const monthly = report.mode === "month";
  const v2 = report.rule === "v2"; // EFFICIENCY_V2_MANAGEMENT: by value and by quantity (Dharmesh, 30 Nov 2026)
  const show = v2 ? report.show ?? "both" : "value"; // client, 1 Dec 2026: management sees quantity only for now
  const byValue = show !== "qty", byQty = v2 && show !== "value";
  const num = (v) => (v == null ? "" : Number(v).toLocaleString("en-IN", { maximumFractionDigits: 2 }));
  const columns = useMemo(() => {
    const money = (key, first) => ({ text: (r) => (r.state && r.state !== "frozen" ? "" : inr(r[key])),
      cell: (r) => (first ? markOf(r) : markOf(r) ? "" : null) ?? (r.state && r.state !== "frozen" ? "" : inr(r[key])) });
    const pct = (key) => ({ text: (r) => (markOf(r) ? "" : pctText(r[key])), cell: (r) => (markOf(r) ? "" : pctCell(r[key])) });
    const count = (key, first) => ({ text: (r) => (markOf(r) ? "" : num(r[key])),
      cell: (r) => (markOf(r) ? (first ? markOf(r) : "") : num(r[key])) });
    return [
      effLabelColumn(monthly),
      ...(byValue ? [
        { id: "plannedValue", label: v2 ? "Target (₹)" : "Planned Lines (₹)", num: true, ...money("plannedValue", true) },
        { id: "actualValue", label: v2 ? "Achieved (₹)" : "Actual Lines – Ready (₹)", num: true, ...money("actualValue", false) },
        { id: "efficiencyValue", label: v2 ? "By Value" : "Efficiency", num: true, ...pct("efficiencyValue") }] : []),
      ...(byQty ? [
        { id: "plannedQty", label: "Target Qty", num: true, ...count("plannedQty", !byValue) },
        { id: "actualQty", label: "Achieved Qty", num: true, ...count("actualQty", false) },
        { id: "efficiencyQty", label: "By Quantity", num: true, ...pct("efficiencyQty") }] : []),
    ];
  }, [monthly, v2, byValue, byQty]);
  const tf = useTableFilters(report.rows, columns, { column: null, dir: "asc" }, undefined, { id: "efficiency" });
  const t = report.total;
  return (
    <Card id="m-efficiency" icon="trending-up" className="m-span" title={report.heading}
      subtitle={`${byValue && byQty ? "By value and by quantity" : byQty ? "By quantity" : "By value"}, ${monthly ? "month by month" : "over the frozen months of the year"}. ${report.basis ?? ""}`}
      action={<div className="m-card-tools"><TableTools t={tf} noun="rows" /><TableExport t={tf} title={report.heading} /></div>}>
      <ScrollTable label="Efficiency report">
        <table className="m-table m-overall">
          <FilterHead t={tf} />
          <FilterBody t={tf} rowKey={(r) => r.month ?? r.divisionId} empty="No frozen month yet." />
          <FilterFoot t={tf} values={{
            plannedValue: inr(t.plannedValue), actualValue: inr(t.actualValue), efficiencyValue: pctCell(t.efficiencyValue, false),
            plannedQty: num(t.plannedQty), actualQty: num(t.actualQty), efficiencyQty: pctCell(t.efficiencyQty, false),
          }} />
        </table>
      </ScrollTable>
    </Card>
  );
}

/** Efficiency = (I − C + U) ÷ T (client, 4 Dec 2026): frozen target, achieved and efficiency by department. */
function InvoiceReadyEfficiency({ report }) {
  const monthly = report.mode === "month";
  const money = (v) => (v == null ? "—" : inr(v));
  const columns = useMemo(() => {
    const fig = (key, first) => ({ text: (r) => (markOf(r) ? "" : money(r[key])),
      cell: (r) => (markOf(r) ? (first ? markOf(r) : "") : money(r[key])) });
    return [
      effLabelColumn(monthly),
      // Achieved = I − C + U; only the four figures are shown (client, 4 Dec 2026)
      { id: "plannedValue", label: "Frozen Target (₹)", num: true, ...fig("plannedValue", true) },
      { id: "actualValue", label: "Achieved (₹)", num: true, ...fig("actualValue") },
      { id: "efficiencyValue", label: "Efficiency", num: true, text: (r) => (markOf(r) ? "" : pctText(r.efficiencyValue)),
        cell: (r) => (markOf(r) ? "" : pctCell(r.efficiencyValue)) },
    ];
  }, [monthly]); // eslint-disable-line react-hooks/exhaustive-deps
  const tf = useTableFilters(report.rows, columns, { column: null, dir: "asc" }, undefined, { id: "efficiency-ir" });
  const t = report.total;
  const empty = report.frozen === false ? `${monthLabel(report.month)} is not frozen yet.` : "No frozen lines in view.";
  return (
    <Card id="m-efficiency" icon="trending-up" className="m-span" title={report.heading}
      action={<div className="m-card-tools"><TableTools t={tf} noun="rows" /><TableExport t={tf} title={report.heading} /></div>}>
      <ScrollTable label="Efficiency report">
        <table className="m-table m-overall">
          <FilterHead t={tf} />
          <FilterBody t={tf} rowKey={(r) => r.month ?? r.divisionId} empty={empty} />
          {report.frozen !== false && (
            <FilterFoot t={tf} values={{
              plannedValue: money(t.plannedValue), actualValue: money(t.actualValue), efficiencyValue: pctCell(t.efficiencyValue, false),
            }} />
          )}
        </table>
      </ScrollTable>
    </Card>
  );
}
