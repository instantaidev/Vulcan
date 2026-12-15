import { useCallback, useMemo } from "react";
import { useSearchParams } from "react-router-dom";
import { inDivisions } from "../shell/customerDivisions.js";
import { usePlanningContext } from "../shell/PlanningContext.jsx";

// The management filters live in the URL query (design D3): division, customer and each page's period values.
// Unknown values fall back to the defaults silently; changing the division drops a customer from another division.

const splitList = (text) => (text ? text.split(",").map((x) => x.trim()).filter(Boolean) : []);

/**
 * `allowed`: { key: [valid values] | (value) => boolean } for the page's own keys; `defaults`: { key: value }.
 * Division and Customer hold several values (design D2 of management-layout-v2): in the URL they are comma-separated
 * (`division=MMP,IGS`). `values.division` and `values.customer` are that same text, ready for the API; `lists` has the arrays.
 */
export default function useManagementFilters({ allowed = {}, defaults = {} } = {}) {
  const [sp, setSp] = useSearchParams();
  const { context } = usePlanningContext();
  const divisions = useMemo(() => context?.divisions ?? [], [context]);
  const customersAll = useMemo(() => context?.customers ?? [], [context]);

  const divisionList = splitList(sp.get("division")).filter((id) => divisions.some((d) => d.id === id));
  const customers = useMemo(
    () => customersAll.filter((c) => inDivisions(c, divisionList)),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [customersAll, divisionList.join(",")]);
  const customerList = splitList(sp.get("customer")).filter((id) => customers.some((c) => c.id === id));

  const values = { division: divisionList.join(","), customer: customerList.join(",") };
  for (const [key, rule] of Object.entries(allowed)) {
    const v = sp.get(key);
    const ok = v != null && (typeof rule === "function" ? rule(v) : rule.includes(v));
    values[key] = ok ? v : defaults[key] ?? "";
  }

  const set = useCallback((changes) => {
    setSp((prev) => {
      const next = new URLSearchParams(prev);
      const put = (k, v) => {
        const text = Array.isArray(v) ? v.join(",") : v;
        if (text === "" || text == null || text === defaults[k]) next.delete(k); else next.set(k, text);
      };
      for (const [k, v] of Object.entries(changes)) put(k, v);
      if ("division" in changes) {  // customers of a division that is no longer chosen are dropped
        const chosen = splitList(next.get("division"));
        const kept = splitList(next.get("customer")).filter((id) => !chosen.length || customersAll.some((x) => x.id === id && inDivisions(x, chosen)));
        if (kept.length) next.set("customer", kept.join(",")); else next.delete("customer");
      }
      return next;
    }, { replace: true });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [setSp, customersAll, JSON.stringify(defaults)]);

  return { values, lists: { division: divisionList, customer: customerList }, set, divisions, customers, ready: Boolean(context) };
}

/** The query the shell's sidebar links carry from page to page (division and customer only). */
export function carriedQuery(sp) {
  const out = new URLSearchParams();
  for (const k of ["division", "customer"]) if (sp.get(k)) out.set(k, sp.get(k));
  const s = out.toString();
  return s ? `?${s}` : "";
}
