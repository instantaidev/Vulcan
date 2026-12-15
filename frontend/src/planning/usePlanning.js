import { useCallback, useEffect, useRef, useState } from "react";
import { path } from "./planningApi.js";
import { api } from "../api/client.js";
import { useOnDataRefreshed } from "../shell/dataRefreshed.js";

/**
 * Loads `/api/planning/{endpoint}` with params. Aborts the previous request when the params change.
 * Returns { data, loading, error, reload, setData }. `enabled: false` waits (for example until the context is known).
 */
export default function usePlanning(endpoint, params, { enabled = true } = {}) {
  const [state, setState] = useState({ data: null, loading: enabled, error: null });
  const [tick, setTick] = useState(0);
  const key = JSON.stringify(params ?? {});
  const seq = useRef(0);

  useEffect(() => {
    if (!enabled) return undefined;
    const controller = new AbortController();
    const id = ++seq.current;
    setState((s) => ({ ...s, loading: true, error: null }));
    api(path(endpoint, params), { signal: controller.signal })
      .then((data) => { if (id === seq.current) setState({ data, loading: false, error: null }); })
      .catch((error) => {
        if (error.name === "AbortError" || id !== seq.current) return;
        setState((s) => ({ ...s, loading: false, error }));
      });
    return () => controller.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [endpoint, key, enabled, tick]);

  const reload = useCallback(() => setTick((t) => t + 1), []);
  useOnDataRefreshed(() => { if (enabled) reload(); });  // fresh SAP data: load again, keeping what is shown meanwhile
  const setData = useCallback((updater) => setState((s) => ({ ...s, data: typeof updater === "function" ? updater(s.data) : updater })), []);
  return { ...state, reload, setData };
}
