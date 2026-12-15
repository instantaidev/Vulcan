import { useCallback, useEffect, useMemo, useState } from "react";
import Icon from "../../shell/icons.jsx";
import usePeriod from "../../shell/usePeriod.js";
import { usePlanningContext } from "../../shell/PlanningContext.jsx";
import { CommunicationCell, ReasonCell, RemarkCell } from "../components/cells.jsx";
import { StackedReasonBar } from "../components/charts.jsx";
import KpiCard from "../components/KpiCard.jsx";
import Pager from "../components/Pager.jsx";
import PlanTable from "../components/PlanTable.jsx";
import { EmailButton, PrintButton, PrintHeader, loadEveryPage, usePrint } from "../components/Print.jsx";
import { EmptyState, ErrorState, SkeletonCard, Unavailable } from "../components/States.jsx";
import { formatDate, formatMonth } from "../format.js";
import EmptyDepartment from "../components/EmptyDepartment.jsx";
import { Card, FilterSelect, PageHead, WithContext, customersOf, has, sheetTitle, useDepartment, useUrlState } from "../pageKit.jsx";
import { downloadText, planningApi } from "../planningApi.js";
import useLineEditor from "../useLineEditor.js";
import usePlanning from "../usePlanning.js";

const DEFAULTS = { page: "1", pageSize: "25" };
const weeksText = (n) => `${n % 1 === 0 ? n : n.toFixed(1)} ${n === 1 ? "Week" : "Weeks"}`;
const pad2 = (n) => String(n).padStart(2, "0");

function SapStatus({ line }) {
  const icon = line.dispatched ? "truck" : line.status === "qa-review" ? "check" : line.status === "ready" ? "box" : "factory";
  return <span className={`psap psap--${line.dispatched ? "ship" : line.status}`}><Icon name={icon} size={14} /> {line.sapStatusLabel}</span>;
}

function Page({ context }) {
  const { reload: reloadContext } = usePlanningContext();
  const { fy, month } = usePeriod();
  const url = useUrlState(DEFAULTS);
  const { division, label: department, empty, note } = useDepartment(context);
  // Customer, reason and status are applied with the "Apply Filters" button; search and paging apply at once.
  const applied = { customer: url.get("customer"), reason: url.get("reason"), status: url.get("status") };
  const [draft, setDraft] = useState(applied);
  useEffect(() => { setDraft({ customer: url.get("customer"), reason: url.get("reason"), status: url.get("status") }); }, [url.get("customer"), url.get("reason"), url.get("status")]); // eslint-disable-line react-hooks/exhaustive-deps
  const q = url.get("q");
  const page = Number(url.get("page"));
  const pageSize = Number(url.get("pageSize"));
  const params = { division, fy, month, customer: applied.customer, reason: applied.reason, status: applied.status, q, page, pageSize };
  const { data, loading, error, reload, setData } = usePlanning("delays", params);

  const replace = useCallback((line) => setData((d) => (d ? { ...d, items: d.items.map((i) => (i.lineId === line.lineId ? line : i)) } : d)), [setData]);
  const editor = useLineEditor(replace, () => { reload(); reloadContext(); }); // KPIs, chart and the bell update without a page reload
  const canDelay = has(context, "delay-edit");

  const fetchPage = useCallback((p) => planningApi.delays({ ...params, page: p, pageSize: 100 }), [JSON.stringify(params)]); // eslint-disable-line react-hooks/exhaustive-deps
  const print = usePrint(useCallback(() => loadEveryPage(fetchPage), [fetchPage]));

  const columns = useMemo(() => [
    { key: "n", label: "#", className: "pmuted", render: (r, i) => pad2((print.printing ? 0 : (page - 1) * pageSize) + i + 1) },
    { key: "so", label: "SO/LINE", className: "plink-cell", render: (r) => `${r.salesOrder}/${r.item}` },
    { key: "customer", label: "CUSTOMER", render: (r) => r.customerName },
    { key: "design", label: "DESIGN NO.", render: (r) => <Unavailable missing={r.unavailableFields.includes("designNo")}>{r.designNo}</Unavailable> },
    { key: "planned", label: "PLANNED", render: (r) => formatDate(r.plannedWeekEnd) },
    { key: "dispatched", label: "DISPATCHED", render: (r) => (r.dispatchDate ? formatDate(r.dispatchDate) : r.unavailableFields.includes("dispatchDate")
      ? <Unavailable missing /> : <b className="pred">Open</b>) },
    { key: "late", label: "LATE BY", render: (r) => (
      <span className="plate-wrap">
        <span className={`plate ${!r.dispatched && r.countedDelay ? "plate--open" : "plate--done"}`}>{weeksText(r.lateByWeeks)}</span>
        {r.notCounted && <small className="pnotcounted">{r.notCounted}</small>}
      </span>) },
    { key: "reason", label: "REASON CATEGORY", render: (r) => <ReasonCell line={r} context={context} editable={canDelay && !print.printing} status={editor.status[r.lineId]} onSave={editor.save} /> },
    { key: "sap", label: "SAP STATUS", render: (r) => <SapStatus line={r} /> },
    { key: "comm", label: "COMMUNICATION", render: (r) => <CommunicationCell line={r} editable={canDelay && !print.printing} status={editor.status[r.lineId]} onSave={editor.save} /> },
    { key: "remarks", label: "REMARKS", render: (r) => <RemarkCell line={r} editable={canDelay && !print.printing} status={editor.status[r.lineId]} onSave={editor.save} /> },
  ], [context, canDelay, editor.status, editor.save, page, pageSize, print.printing]);

  const items = print.printing ? print.printRows : data?.items ?? [];
  const k = data?.kpis;
  const grace = context.graceWeeks;

  if (empty) return <><PageHead title={sheetTitle("Delay", department)} /><EmptyDepartment note={note} label={department} /></>;
  return (
    <>
      <PageHead title={sheetTitle("Delay", department)} subtitle="Review and reconcile line items that missed their planned dispatch weeks."
        actions={(
          <div className="ppage-actionrow">
            {has(context, "email-reports") && (
              <EmailButton screen="delays" kind="month" filters={{ division, fy, month, customer: applied.customer, reason: applied.reason, status: applied.status, q }} className="pbtn pbtn--light">Email delay report</EmailButton>
            )}
            <PrintButton onPrint={print.start} busy={print.busy} light />
          </div>
        )} />
      <PrintHeader title={sheetTitle("Delay", department)} filters={`${formatMonth(month)} and earlier`} data={data} context={context} />

      <div className="plogic" role="note">
        <Icon name="info" size={18} />
        <p><b>Logic:</b> All SO lines with a "Planned Dispatch Date" prior to the current reporting week ({context.currentWeek.label}) that remain "Open"
          or were "Dispatched" after the planned date are flagged here. Delays of up to {grace} week{grace === 1 ? "" : "s"} and customer-caused reasons are
          listed greyed and not counted. Reason assignment is mandatory for monthly closing.</p>
      </div>

      <Card className="pcard--filters">
        <form className="pfilters" onSubmit={(e) => { e.preventDefault(); url.set(draft); }}>
          <FilterSelect id="f-customer" label="CUSTOMER" value={draft.customer} className="pfilter--wide" onChange={(v) => setDraft((d) => ({ ...d, customer: v }))}>
            <option value="">All customers</option>
            {customersOf(context, division).map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
          </FilterSelect>
          <FilterSelect id="f-reason" label="DELAY REASON" value={draft.reason} className="pfilter--wide" onChange={(v) => setDraft((d) => ({ ...d, reason: v }))}>
            <option value="">All Reasons</option>
            <option value="none">No reason</option>
            {context.reasons.map((r) => <option key={r.id} value={r.id}>{r.label}</option>)}
          </FilterSelect>
          <FilterSelect id="f-status" label="CURRENT STATUS" value={draft.status} className="pfilter--wide" onChange={(v) => setDraft((d) => ({ ...d, status: v }))}>
            <option value="">All Statuses</option>
            <option value="open">Open</option>
          </FilterSelect>
          <button type="submit" className="pbtn pbtn--dark pbtn--apply">Apply Filters</button>
        </form>
      </Card>

      {error && !data && <Card><ErrorState error={error} onRetry={reload} /></Card>}
      {!data && !error && <Card><SkeletonCard rows={5} label="Loading delays" /></Card>}
      {data && (
        <div className="pdelay-top" aria-busy={loading || undefined}>
          <div className="pgrid pgrid--kpi2">
            <KpiCard tone="danger" label="Open Delays" value={pad2(k.openDelays)} sub={k.openDelays > 0 ? "CRITICAL ATTENTION REQUIRED" : "NO OPEN DELAYS"} />
            <KpiCard label="Dispatched Late" value={pad2(k.dispatchedLate)} sub="CURRENT MONTH TOTAL" />
            <KpiCard label="Average Delay" value={k.averageDelay == null ? "—" : String(k.averageDelay)} unit={k.averageDelay == null ? "" : " wk"} sub="ACROSS ALL ACTIVE ITEMS" tone="blue" />
            <KpiCard label="Top Reason" value={k.topReason.label || "—"} sub={k.topReason.rising ? "INCREASING TREND" : k.topReason.label ? "STEADY" : "NO REASONS SET YET"} tone={k.topReason.rising ? "rising" : "default"} />
          </div>
          <StackedReasonBar title={`Delay Reason Distribution (${data.windowLabel})`} items={data.distribution} />
        </div>
      )}

      <Card title="Detailed Delay Register" className="pcard--table"
        right={(
          <div className="pregister-tools">
            <div className="psearch psearch--small"><Icon name="search" size={14} />
              <input type="search" aria-label="Search the register" placeholder="Search SO, Design…" value={q} onChange={(e) => url.set({ q: e.target.value })} />
            </div>
            <button type="button" className="pbtn pbtn--icon" aria-label="Download the register as CSV"
              onClick={async () => downloadText(await planningApi.csv("delays", { ...params, page: undefined, pageSize: undefined }), "delays.csv")}><Icon name="download" size={18} /></button>
          </div>
        )}>
        {data && (items.length === 0 && !loading ? (
          <EmptyState title="No delays match these filters.">Try All Reasons and All Statuses, or another customer.</EmptyState>
        ) : data && (
          <>
            <PlanTable id="delay-register" dense title="Detailed delay register" columns={columns} rows={items} rowKey="lineId" rowClass={(r) => (r.countedDelay ? "" : "is-notcounted")} />
            {!print.printing && <Pager page={page} pageSize={pageSize} total={data.total} label="Rows" onPage={(p) => url.set({ page: p }, { keepPage: true })} onPageSize={(n) => url.set({ pageSize: n })} />}
          </>
        ))}
      </Card>
    </>
  );
}

export default function DelaysPage() {
  return <WithContext>{(context) => <Page context={context} />}</WithContext>;
}
