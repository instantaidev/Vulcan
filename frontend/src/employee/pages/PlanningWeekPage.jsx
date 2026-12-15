import { useEffect, useMemo, useState } from "react";
import useLineEditor from "../../planning/useLineEditor.js";
import { downloadBlob, planningApi } from "../../planning/planningApi.js";
import EmptyDepartment from "../../planning/components/EmptyDepartment.jsx";
import { useDepartment } from "../../planning/pageKit.jsx";
import { usePlanningContext } from "../../shell/PlanningContext.jsx";
import { svg } from "../assets.js";
import { EmpHead } from "../EmployeeShell.jsx";
import EmpGrid from "../components/EmpGrid.jsx";
import { TableTools, calMonth, exportShown, useTableFilters, weekHint } from "../../management/tableFilters.jsx";
import { PlannedWeekCell, RemarkSelect, StatusCell } from "../cells.jsx";
import { dayMonthYear, monthYear, number, rupees, rupeesFit } from "../format.js";
import { useAllRows } from "../useGridRows.js";

// Planning Week Update: "Sales Order Details". Planned Week, SO Release Status and Remarks are editable (as before);
// everything else, including Customer and Planned Month, is read-only. Every row of the department is loaded; sorting,
// the Excel-like column filters, Clear all filters and Columns work as on the management tables (client, 3 Dec 2026).
const STEP = 100;

const price = (l) => (l.currency && l.currency !== "INR" ? `${l.currency} ${number(l.value)}` : rupees(l.totalPrice ?? l.value));
const notInSap = (line, field, value) => value || (line.unavailableFields.includes(field) ? <span className="e-cell-note">Not in SAP yet</span> : "");
/** Planned week in time order ("Not planned" last). */
export const weekOrder = (l) => (l.notPlanned || !l.plannedWeek ? "9999-99" : `${l.plannedFy}-${String(l.plannedWeek).padStart(2, "0")}`);
const sum = (rows, f) => rows.reduce((a, r) => a + (Number(f(r)) || 0), 0);

export default function PlanningWeekPage() {
  const { context } = usePlanningContext();
  const { param, label, empty, note } = useDepartment(context);
  const base = useMemo(() => ({ month: "all", sort: "salesOrder:asc", division: param }), [param]);
  const grid = useAllRows("lines", base);
  const editor = useLineEditor(grid.replace);
  const [exporting, setExporting] = useState(false);
  const canPlan = Boolean(context?.capabilities?.includes("plan-edit"));
  const canRemark = canPlan || Boolean(context?.capabilities?.includes("delay-edit"));

  const remarkOptions = useMemo(() => context?.remarkOptions ?? [], [context]);
  const columns = useMemo(() => (!context ? [] : [
    { id: "soNumber", label: "SO Number", w: 76.23, first: true, get: (l) => l.salesOrder },
    { id: "item", label: "Line Item", w: 51.11 },
    { id: "schLine", label: "Sch Line", w: 56.31, get: (l) => l.scheduleLine.padStart(4, "0") },
    { id: "customer", label: "Customer", w: 110.02, get: (l) => l.customerName },
    { id: "material", label: "Material Code", w: 89.23 },
    { id: "description", label: "Description", w: 110.88, get: (l) => l.product },
    { id: "customerPo", label: "Customer PO Number", w: 82.3, cell: (l) => notInSap(l, "customerPo", l.customerPo) },
    { id: "status", label: "SO Release Status", w: 76.23, align: "center", get: (l) => l.statusLabel,
      cell: (l) => <StatusCell line={l} context={context} editable={canPlan} status={editor.status[l.lineId]} onSave={editor.save} /> },
    { id: "orderQty", label: "Order Qty", w: 62.37, get: (l) => l.qty, text: (l) => number(l.qty) },
    { id: "openQty", label: "Open Qty", w: 64.1, text: (l) => number(l.openQty), cell: (l) => <span className="e-cell-muted">{number(l.openQty)}</span> },
    { id: "totalPrice", label: "Total Price (₹)", w: 77.96, get: (l) => l.totalPrice ?? l.value, text: price },
    { id: "deliveryDate", label: "Customer Delivery Date", w: 80.56, get: (l) => l.customerDeliveryDate, text: (l) => dayMonthYear(l.customerDeliveryDate) },
    { id: "plannedWeek", label: "Planned Week", w: 100, get: (l) => l.plannedWeekDisplay ?? (l.notPlanned ? "Not planned" : `${l.plannedWeekLabel} ${l.plannedFy}`), sortGet: weekOrder,
      hint: (l) => weekHint(l.plannedFy, l.plannedWeek),
      cell: (l) => <PlannedWeekCell line={l} context={context} editable={canPlan} status={editor.status[l.lineId]} onSave={editor.save} /> },
    { id: "plannedMonth", label: "Planned Month", w: 79.7, tint: "green", get: (l) => (l.notPlanned ? "Not planned" : monthYear(l.plannedMonth)),
      sortGet: (l) => (l.notPlanned ? "9999" : l.plannedMonth), calendar: calMonth((l) => (l.notPlanned ? null : l.plannedMonth)),
      cell: (l) => (l.notPlanned ? <span className="e-cell-muted">—</span> : <span className="e-month"><img src={svg("planning", "calendar-days2")} alt="" />{monthYear(l.plannedMonth)}</span>) },
    { id: "remarks", label: "Remarks", w: 71.9, cell: (l) => <RemarkSelect line={l} options={remarkOptions} editable={canRemark} status={editor.status[l.lineId]} onSave={editor.save} /> },
  ]), [context, canPlan, canRemark, editor.status, editor.save, remarkOptions]);
  const t = useTableFilters(grid.rows, columns, { column: "soNumber", dir: "asc" }, "totalPrice", { id: "emp-planning-week" });
  const [limit, setLimit] = useState(STEP);
  useEffect(() => { setLimit(STEP); }, [t.rows.length, JSON.stringify(t.filters), t.sort]); // eslint-disable-line react-hooks/exhaustive-deps

  const exportExcel = async () => {
    setExporting(true);
    try {
      if (t.activeCount || t.hidden.size) await exportShown("Planning Week Update", t);  // exactly what is shown
      else downloadBlob(await planningApi.xlsx("lines", base), "planning-week-update.xlsx");
    } finally { setExporting(false); }
  };

  const totals = { orderQty: number(sum(t.rows, (l) => l.qty)), openQty: number(sum(t.rows, (l) => l.openQty)), totalPrice: rupeesFit(sum(t.rows, (l) => l.totalPrice ?? l.value)) };
  const head = <EmpHead title="Planning Week Update" description="View and manage sales orders, planning weeks and workflow status." icon={svg("planning", "chart-no-axes-column-increasing1")} />;
  if (empty) return <>{head}<EmptyDepartment note={note} label={label} className="e-state" /></>;
  return (
    <>
      {head}
      <section className="e-sheet e-sheet--fill" aria-label="Sales Order Details">
        <div className="e-sheet-bar">
          <div className="e-sheet-title"><span className="e-sicon"><img src={svg("planning", "chart-no-axes-combined0")} alt="" /></span><h2>Sales Order Details</h2></div>
          <div className="e-sheet-tools"><TableTools t={t} /></div>
          <button type="button" className="e-export" onClick={exportExcel} disabled={exporting}><img src={svg("planning", "file-spreadsheet0")} alt="" /> {exporting ? "Exporting…" : "Export to Excel"}</button>
        </div>
        {grid.error && grid.rows.length === 0 ? (
          <div className="e-state" role="alert"><p>{grid.error.message}</p><button type="button" className="e-btn" onClick={grid.reload}>Try again</button></div>
        ) : (
          <EmpGrid caption="Sales Order Details" t={t} rowKey={(l) => l.lineId} totals={totals} limit={limit} onNearEnd={() => setLimit((n) => n + STEP)}
            busy={grid.loading && grid.rows.length === 0} height="max(360px, calc(100vh - 275px))" />
        )}
      </section>
    </>
  );
}
