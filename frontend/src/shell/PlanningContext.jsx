import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import { useAuth } from "../auth/AuthContext.jsx";
import { planningApi } from "../planning/planningApi.js";
import { useOnDataRefreshed } from "./dataRefreshed.js";

// The planning context (as-of date, weeks, FYs, frozen months, divisions, statuses, reasons, capabilities, bell count):
// loaded once per session for personas that have planning pages.
const Ctx = createContext({ context: null, loading: false, error: null, reload: () => {}, enabled: false });
export const usePlanningContext = () => useContext(Ctx);

export function PlanningContextProvider({ children }) {
  const { profile } = useAuth();
  const enabled = Boolean(profile?.entities?.includes("sales-plan"));
  const [state, setState] = useState({ context: null, loading: enabled, error: null });
  const [tick, setTick] = useState(0);

  useEffect(() => {
    if (!enabled) { setState({ context: null, loading: false, error: null }); return undefined; }
    let cancelled = false;
    setState((s) => ({ ...s, loading: true, error: null }));
    planningApi.context()
      .then((context) => { if (!cancelled) setState({ context, loading: false, error: null }); })
      .catch((error) => { if (!cancelled) setState((s) => ({ ...s, loading: false, error })); });
    return () => { cancelled = true; };
  }, [enabled, profile?.id, profile?.dataSource, tick]);

  const reload = useCallback(() => setTick((t) => t + 1), []);
  useOnDataRefreshed(() => { if (enabled) reload(); });  // the "Updated" time and the lists follow fresh SAP data
  const value = useMemo(() => ({ ...state, reload, enabled }), [state, reload, enabled]);
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}
