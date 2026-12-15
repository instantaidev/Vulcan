import { useCallback } from "react";
import { useSearchParams } from "react-router-dom";
import { usePlanningContext } from "./PlanningContext.jsx";

/**
 * The selected financial year and month, kept in the URL (`fy`, `m`) so a reload keeps them.
 * Defaults to the as-of month. Changing the year resets the month to that year's default.
 */
export default function usePeriod() {
  const { context } = usePlanningContext();
  const [sp, setSp] = useSearchParams();
  const currentFy = context?.currentFy ?? new Date().getFullYear();
  const asOfMonth = context?.asOf?.slice(0, 7);
  const fy = Number(sp.get("fy")) || currentFy;
  const months = context?.months?.[fy] ?? [];
  const raw = sp.get("m"); // "10" in the URL (m=10); the month of the selected FY with that number
  const requested = raw ? months.find((m) => m.month.slice(5) === raw.padStart(2, "0"))?.month : null;
  const month = requested ? requested
    : fy === currentFy && asOfMonth ? asOfMonth : months[0]?.month ?? asOfMonth;

  const setFy = useCallback((next) => setSp((prev) => {
    const p = new URLSearchParams(prev);
    p.set("fy", String(next));
    p.delete("m");
    return p;
  }, { replace: true }), [setSp]);
  const setMonth = useCallback((next) => setSp((prev) => {
    const p = new URLSearchParams(prev);
    p.set("m", next.slice(5));
    p.set("fy", String(fy));
    return p;
  }, { replace: true }), [setSp, fy]);
  return { fy, month, months, setFy, setMonth, currentFy };
}
