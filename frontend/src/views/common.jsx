import { useDashboardData, useTableData } from "../hooks/useApi.js";
import { useViewParams } from "../hooks/useViewParams.js";
import { ENTITIES } from "../entities.jsx";
import DataTable from "../widgets/DataTable.jsx";
import FiltersBar from "../widgets/FiltersBar.jsx";

export const currencyOf = (currencies) => (currencies?.length === 1 ? currencies[0] : "");

export function DashboardFrame({ view, children }) {
  const { data, error, loading, reload } = useDashboardData(view);
  return (
    <>
      <div className="toolbar">
        {data?.poolLimited && <span className="note-inline">Based on the latest 1,000 records</span>}
        <button onClick={reload} disabled={loading}>{loading ? "Loading…" : "Refresh"}</button>
      </div>
      {error && <div className="error">Could not load data: {error}</div>}
      {data && children(data)}
    </>
  );
}

export function CurrencyNote({ currencies }) {
  if (!currencies || currencies.length <= 1) return null;
  return <p className="note">Note: multiple currencies ({currencies.join(", ")}); totals are not converted.</p>;
}

// Local table: the dashboard payload already holds the rows; sorting and row count are client side.
export function LocalTable({ entity, id, title, rows }) {
  const vp = useViewParams();
  const cfg = ENTITIES[entity];
  return (
    <DataTable id={id} title={title} mode="local" columns={cfg.columns} rows={rows} rowKey={cfg.keyField}
               rowLimit={vp.rows} onRowsChange={vp.setRows} sort={vp.sort} onSort={vp.setSort}
               onOpen={(key) => vp.openRecord(cfg.recordType, key)} />
  );
}

// Server table: filters, sort and row count go to the backend query endpoint.
export function TableView({ entity, id, title }) {
  const vp = useViewParams();
  const cfg = ENTITIES[entity];
  const { data, error, loading, reload } = useTableData(entity, vp);
  return (
    <>
      <div className="toolbar">
        <button onClick={reload} disabled={loading}>{loading ? "Loading…" : "Refresh"}</button>
      </div>
      <FiltersBar entity={entity} filters={vp.filters} onAdd={vp.addFilter} onRemove={vp.removeFilter} onClear={vp.clearFilters} />
      <DataTable id={id} title={title} mode="server" columns={cfg.columns} rows={data?.rows ?? []}
                 total={data?.total} poolLimited={data?.poolLimited} loading={loading} error={error}
                 rowKey={cfg.keyField} rowLimit={vp.rows} onRowsChange={vp.setRows}
                 sort={vp.sort} onSort={vp.setSort}
                 onOpen={(key) => vp.openRecord(cfg.recordType, key)} />
    </>
  );
}
