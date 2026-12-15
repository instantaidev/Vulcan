import { useCallback, useEffect, useRef, useState } from "react";
import { planningApi } from "../planning/planningApi.js";

/** `col.<name>` query entries for the non-empty column filters ({ customer: "abc" } -> { "col.customer": "abc" }). */
export const columnParams = (filters = {}) =>
  Object.fromEntries(Object.entries(filters).filter(([, v]) => v !== "" && v != null).map(([k, v]) => [`col.${k}`, v]));

/**
 * Rows of an Employee table, 50 at a time: the first page loads when the filters change, `loadMore` appends the next one.
 * `endpoint` is "lines" or "delays". Returns the rows, the filtered total, the server's totals row, the first page's whole
 * response (`first`, for the cards above the table) and `replace(line)` to swap one edited row.
 */
export default function useGridRows(endpoint, params, filters, pageSize = 50) {
  const [state, setState] = useState({ rows: [], total: 0, totals: null, first: null, loading: true, error: null, page: 0 });
  const [tick, setTick] = useState(0);
  const seq = useRef(0);
  const busy = useRef(false);
  const key = JSON.stringify([params, filters]);

  const fetchPage = useCallback((page) => planningApi[endpoint]({ ...params, ...columnParams(filters), page, pageSize }),
    [endpoint, key, pageSize]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    const id = ++seq.current;
    busy.current = true;
    setState((s) => ({ ...s, loading: true, error: null }));
    fetchPage(1)
      .then((res) => { if (id === seq.current) setState({ rows: res.items, total: res.total, totals: res.totals ?? null, first: res, loading: false, error: null, page: 1 }); })
      .catch((error) => { if (id === seq.current) setState((s) => ({ ...s, loading: false, error })); })
      .finally(() => { if (id === seq.current) busy.current = false; });
  }, [fetchPage, tick]);

  const loadMore = useCallback(() => {
    if (busy.current) return;
    setState((s) => {
      if (s.loading || s.rows.length >= s.total) return s;
      busy.current = true;
      const id = seq.current;
      fetchPage(s.page + 1)
        .then((res) => { if (id === seq.current) setState((cur) => ({ ...cur, rows: [...cur.rows, ...res.items], total: res.total, totals: res.totals ?? cur.totals, page: s.page + 1, loading: false })); })
        .catch((error) => { if (id === seq.current) setState((cur) => ({ ...cur, loading: false, error })); })
        .finally(() => { busy.current = false; });
      return { ...s, loading: true };
    });
  }, [fetchPage]);

  const replace = useCallback((line) => setState((s) => ({ ...s, rows: s.rows.map((r) => (r.lineId === line.lineId ? line : r)) })), []);
  const reload = useCallback(() => setTick((t) => t + 1), []);
  return { ...state, loadMore, replace, reload };
}

/**
 * Every row of an Employee table, loaded 100 at a time until all are in (client, 3 Dec 2026: the tables filter and sort
 * in the browser, like Excel, so they need every row). Returns the rows, the total, the first page's whole response
 * (`first`, for the cards above the table), `replace(line)` to swap one edited row and `reload()`.
 */
export function useAllRows(endpoint, params, pageSize = 100) {
  const [state, setState] = useState({ rows: [], total: 0, first: null, loading: true, error: null });
  const [tick, setTick] = useState(0);
  const seq = useRef(0);
  const key = JSON.stringify(params);
  useEffect(() => {
    const id = ++seq.current;
    setState((s) => ({ ...s, loading: true, error: null }));
    (async () => {
      try {
        let rows = [], total = Infinity, first = null, page = 1;
        while (rows.length < total) {
          const res = await planningApi[endpoint]({ ...JSON.parse(key), page, pageSize });
          if (id !== seq.current) return;
          first = first ?? res;
          rows = [...rows, ...res.items]; total = res.total; page += 1;
          if (!res.items.length) break;
          setState({ rows, total, first, loading: rows.length < total, error: null });
        }
        setState({ rows, total: rows.length, first, loading: false, error: null });
      } catch (error) { if (id === seq.current) setState((s) => ({ ...s, loading: false, error })); }
    })();
  }, [endpoint, key, pageSize, tick]);
  const replace = useCallback((line) => setState((s) => ({ ...s, rows: s.rows.map((r) => (r.lineId === line.lineId ? line : r)) })), []);
  const reload = useCallback(() => setTick((t) => t + 1), []);
  return { ...state, replace, reload };
}
