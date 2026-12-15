// Filters, row count, sort and the open record live in the URL, so mouse and assistant share one state.
import { useCallback, useMemo } from "react";
import { useSearchParams } from "react-router-dom";

export const DEFAULT_ROWS = 25;
export const MAX_ROWS = 500;
export const ROW_OPTIONS = [10, 25, 50, 100, 500];

const parseFilters = (raw) => {
  try { const v = raw ? JSON.parse(raw) : []; return Array.isArray(v) ? v : []; } catch { return []; }
};

export function useViewParams() {
  const [sp, setSp] = useSearchParams();
  const update = useCallback((fn) => setSp((prev) => { const n = new URLSearchParams(prev); fn(n); return n; }, { replace: true }), [setSp]);

  const rowsParam = Number(sp.get("rows"));
  const rows = Number.isInteger(rowsParam) && rowsParam >= 1 && rowsParam <= MAX_ROWS ? rowsParam : DEFAULT_ROWS;

  const [sortColumn, sortDir] = (sp.get("sort") || "").split(":");
  const sort = sortColumn ? { column: sortColumn, direction: sortDir === "desc" ? "desc" : "asc" } : null;

  const filtersRaw = sp.get("filters");
  const filters = useMemo(() => parseFilters(filtersRaw), [filtersRaw]);

  const [recordType, recordId] = (sp.get("record") || "").split(":");

  return {
    rows, sort, filters,
    record: recordType && recordId ? { type: recordType, id: recordId } : null,
    setRows: (n) => update((p) => p.set("rows", String(n))),
    setSort: (column, direction) => update((p) => p.set("sort", `${column}:${direction}`)),
    addFilter: (f) => update((p) => {
      const cur = parseFilters(p.get("filters")).filter((x) => !(x.field === f.field && x.op === f.op));
      p.set("filters", JSON.stringify([...cur, f]));
    }),
    removeFilter: (index) => update((p) => {
      const cur = parseFilters(p.get("filters")).filter((_, i) => i !== index);
      cur.length ? p.set("filters", JSON.stringify(cur)) : p.delete("filters");
    }),
    clearFilters: () => update((p) => p.delete("filters")),
    openRecord: (type, id) => update((p) => p.set("record", `${type}:${id}`)),
    closeRecord: () => update((p) => p.delete("record")),
  };
}
