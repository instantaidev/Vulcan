import { useCallback, useEffect, useMemo, useState } from "react";
import Icon from "../../shell/icons.jsx";
import { usePlanningContext } from "../../shell/PlanningContext.jsx";
import { RemarkCell, StatusCell, WeekCell } from "../components/cells.jsx";
import Pager from "../components/Pager.jsx";
import PlanTable from "../components/PlanTable.jsx";
import { EmailButton, PrintButton, PrintHeader, loadEveryPage, usePrint } from "../components/Print.jsx";
import { EmptyState, ErrorState, SkeletonCard, Unavailable } from "../components/States.jsx";
import { formatInr, formatMonth } from "../format.js";
import EmptyDepartment from "../components/EmptyDepartment.jsx";
import { Card, FilterSelect, PageHead, WithContext, customersOf, has, sheetTitle, useDebounced, useDepartment, useUrlState } from "../pageKit.jsx";
import { planningApi } from "../planningApi.js";
import useLineEditor from "../useLineEditor.js";
import usePlanning from "../usePlanning.js";

const DEFAULTS = { page: "1", pageSize: "25", sort: "salesOrder:asc" };

function Page({ context }) {
  const { reload: reloadContext } = usePlanningContext();
  const url = useUrlState(DEFAULTS);
  const { division, label: department, empty, note } = useDepartment(context);
  const asOfMonth = context.asOf.slice(0, 7);
  const customer = url.get("customer");
  const month = url.sp.get("month") ?? asOfMonth; // "all" = every month
  const q = url.get("q");
  const overdue = url.get("overdue") === "1";
  const page = Number(url.get("page"));
  const pageSize = Number(url.get("pageSize"));
  const sort = url.get("sort");
  const [search, setSearch] = useState(q);
  const debounced = useDebounced(search, 300);
  useEffect(() => { setSearch(q); }, [q]);
  useEffect(() => { if (debounced !== q) url.set({ q: debounced }); }, [debounced]); // eslint-disable-line react-hooks/exhaustive-deps

  const params = { division, customer, month: month === "all" ? "all" : month, q, overdue, page, pageSize, sort };
  const { data, loading, error, reload, setData } = usePlanning("lines", params);

  const replace = useCallback((line) => setData((d) => (d ? { ...d, items: d.items.map((i) => (i.lineId === line.lineId ? line : i)) } : d)), [setData]);
  const editor = useLineEditor(replace, () => { setTimeout(reload, 400); reloadContext(); });
  const canPlan = has(context, "plan-edit");
  const canRemark = canPlan || has(context, "delay-edit");

  const fetchPage = useCallback((p) => planningApi.lines({ ...params, page: p, pageSize: 100 }), [JSON.stringify(params)]); // eslint-disable-line react-hooks/exhaustive-deps
  const print = usePrint(useCallback(() => loadEveryPage(fetchPage), [fetchPage]));

  const months = useMemo(() => context.fyList.slice().reverse().flatMap((f) => context.months[f.fy].map((m) => m.month)), [context]);
  const [sk, sd] = sort.split(":");
  const onSort = (key, dir) => url.set({ sort: `${key}:${dir}` });

  const columns = useMemo(() => [
    { key: "n", label: "#", className: "pmuted", render: (r, i) => (print.printing ? i + 1 : (page - 1) * pageSize + i + 1) },
    { key: "customer", label: "CUSTOMER", sortable: true, className: "pstrong", render: (r) => r.customerName },
    { key: "salesOrder", label: "SO NO.", sortable: true, render: (r) => r.salesOrder },
    { key: "item", label: "LINE", render: (r) => r.item },
    { key: "designNo", label: "DESIGN NO.", render: (r) => <Unavailable missing={r.unavailableFields.includes("designNo")}>{r.designNo}</Unavailable> },
    { key: "repeat", label: "REPEAT", render: (r) => (
      <Unavailable missing={r.unavailableFields.includes("repeat")}>
        {r.repeat && <span className={`prepeat prepeat--${r.repeat}`} title={r.repeat === "R" ? "Repeat order" : "New order"}>{r.repeat}<span className="sr-only">{r.repeat === "R" ? " repeat order" : " new order"}</span></span>}
      </Unavailable>) },
    { key: "product", label: "PRODUCT", sortable: true, render: (r) => r.product },
    { key: "qty", label: "QTY", sortable: true, align: "right", render: (r) => r.qty.toLocaleString("en-IN") },
    { key: "unit", label: "UNIT", render: (r) => r.unit },
    { key: "plannedWeek", label: "PLANNED", sortable: true, render: (r) => <WeekCell line={r} context={context} editable={canPlan && !print.printing} status={editor.status[r.lineId]} onSave={editor.save} /> },
    { key: "status", label: "STATUS", sortable: true, render: (r) => <StatusCell line={r} context={context} editable={canPlan && !print.printing} status={editor.status[r.lineId]} onSave={editor.save} /> },
    { key: "value", label: "VALUE", sortable: true, align: "right", render: (r) => formatInr(r.value, r.currency && r.currency !== "INR" ? {} : {}) },
    { key: "remarks", label: "REMARKS", render: (r) => <RemarkCell line={r} editable={canRemark && !print.printing} status={editor.status[r.lineId]} onSave={editor.save} /> },
  ], [context, canPlan, canRemark, editor.status, editor.save, page, pageSize, print.printing]);

  const items = print.printing ? print.printRows : data?.items ?? [];
  const emailFilters = { division, customer, q, overdue, sort }; // the month button adds the month; the quarter button covers the whole quarter
  const s = data?.summary;
  const filtersText = [customer && `customer ${customer}`, month !== "all" && `month ${formatMonth(month)}`, q && `search "${q}"`, overdue && "overdue only"].filter(Boolean).join(", ") || "none";

  if (empty) return <><PageHead title={sheetTitle("Planning Week update", department)} /><EmptyDepartment note={note} label={department} /></>;
  return (
    <>
      <PageHead title={sheetTitle("Planning Week update", department)} subtitle="Every open and completed line from SAP sales orders available for planning."
        actions={(
          <>
            {/* the spreadsheet's trigger buttons: "Email / Pdf plan for current month" and "... for qtr" */}
            {has(context, "email-reports") && (
              <>
                <EmailButton screen="sales-plan" kind="month" filters={{ ...emailFilters, ...(month === "all" ? {} : { month }) }} className="pbtn pbtn--light">Email plan for current month</EmailButton>
                <EmailButton screen="sales-plan" kind="quarter" filters={emailFilters} className="pbtn pbtn--light">Email plan for quarter</EmailButton>
              </>
            )}
            <PrintButton onPrint={print.start} busy={print.busy} />
          </>
        )} />
      <PrintHeader title={sheetTitle("Planning Week update", department)} filters={filtersText} data={data} context={context} />

      <Card className="pcard--filters">
        <div className="pfilters">
          <FilterSelect id="f-customer" label="CUSTOMER" value={customer} className="pfilter--wide" onChange={(v) => url.set({ customer: v })}>
            <option value="">All customers</option>
            {customersOf(context, division).map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
          </FilterSelect>
          <FilterSelect id="f-month" label="MONTH" value={month} onChange={(v) => url.set({ month: v === asOfMonth ? "" : v })}>
            <option value="all">All months</option>
            {months.map((m) => <option key={m} value={m}>{formatMonth(m)}</option>)}
          </FilterSelect>
          <div className="pfilter pfilter--search">
            <label htmlFor="f-search" className="pfilter-label">SEARCH</label>
            <div className="psearch"><Icon name="search" size={16} />
              <input id="f-search" type="search" placeholder="SO, design or product" value={search} onChange={(e) => setSearch(e.target.value)} />
            </div>
          </div>
          <label className="pcheck"><input type="checkbox" checked={overdue} onChange={(e) => url.set({ overdue: e.target.checked })} /> Overdue only</label>
          <button type="button" className="pbtn pbtn--soft" onClick={() => { setSearch(""); url.set({ customer: "", month: "", q: "", overdue: false, sort: "", pageSize: "" }); }}>CLEAR FILTERS</button>
        </div>
      </Card>

      {s && (
        <p className="psummary" role="status">
          <b>{s.lines} lines, {formatInr(s.value)}</b><span className="psummary-sep" aria-hidden="true">|</span>
          <span className="psummary-over">{s.overdue} overdue</span><span className="psummary-sep" aria-hidden="true">|</span>
          <span className="psummary-ok">{s.complete} complete ({context.dispatchTag})</span>
        </p>
      )}

      <Card className="pcard--table" aria-busy={loading || undefined}>
        {error && !data && <ErrorState error={error} onRetry={reload} />}
        {!data && !error && <SkeletonCard rows={6} label="Loading the sales plan" />}
        {error && data && <ErrorState error={error} onRetry={reload} />}
        {data && (items.length === 0 && !loading ? (
          <EmptyState title="No lines match these filters.">Clear the filters or choose another month.</EmptyState>
        ) : (
          <>
            <PlanTable id="sales-plan-table" dense title="Sales plan lines" columns={columns} rows={items} rowKey="lineId" sort={{ key: sk, dir: sd }} onSort={onSort}
              rowClass={(r) => (r.locked ? "is-locked" : "")} />
            {!print.printing && <Pager page={page} pageSize={pageSize} total={data.total} onPage={(p) => url.set({ page: p }, { keepPage: true })} onPageSize={(n) => url.set({ pageSize: n })} />}
          </>
        ))}
      </Card>
      <p className="pfootnote"><Icon name="info" size={14} /> Dispatched plans are subject to final logistics availability and credit control approvals. Values shown are estimates based on SAP price master.</p>
    </>
  );
}

export default function SalesPlanPage() {
  return <WithContext>{(context) => <Page context={context} />}</WithContext>;
}
