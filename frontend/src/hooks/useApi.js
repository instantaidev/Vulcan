import { useEffect, useState } from "react";
import { api } from "../api/client.js";

// Small fetch hook: keeps the previous data on screen while reloading.
export function useFetch(fn, deps) {
  const [state, setState] = useState({ data: null, error: "", loading: true });
  const [tick, setTick] = useState(0);

  useEffect(() => {
    let cancelled = false;
    setState((s) => ({ ...s, loading: true, error: "" }));
    fn()
      .then((data) => { if (!cancelled) setState({ data, error: "", loading: false }); })
      .catch((e) => { if (!cancelled) setState((s) => ({ ...s, error: e.message, loading: false })); });
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, tick]);

  return { ...state, reload: () => setTick((t) => t + 1) };
}

export const useDashboardData = (view) => useFetch(() => api(`/api/dashboard?view=${view}`), [view]);

export const useTableData = (entity, { filters, rows, sort }) =>
  useFetch(
    () => api(`/api/query/${entity}`, { method: "POST", body: { filters, top: rows, orderBy: sort || undefined } }),
    [entity, JSON.stringify(filters), rows, sort?.column, sort?.direction],
  );
