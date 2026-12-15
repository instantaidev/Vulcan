import { useCallback, useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { usePlanningContext } from "../shell/PlanningContext.jsx";
import { departmentState } from "./departments.js";
import { ErrorState, SkeletonCard } from "./components/States.jsx";
import { inDivisions } from "../shell/customerDivisions.js";

/** Typed access to URL parameters: get(name, default) and set({name: value}) (empty or default values are removed). */
export function useUrlState(defaults = {}) {
  const [sp, setSp] = useSearchParams();
  const get = useCallback((k) => sp.get(k) ?? defaults[k] ?? "", [sp, defaults]); // eslint-disable-line react-hooks/exhaustive-deps
  const set = useCallback((changes, { keepPage = false } = {}) => setSp((prev) => {
    const p = new URLSearchParams(prev);
    for (const [k, v] of Object.entries(changes)) {
      if (v === "" || v === null || v === undefined || v === false || String(v) === String(defaults[k] ?? "")) p.delete(k);
      else p.set(k, v === true ? "1" : String(v));
    }
    if (!keepPage && !("page" in changes)) p.delete("page");
    return p;
  }, { replace: true }), [setSp]); // eslint-disable-line react-hooks/exhaustive-deps
  return { get, set, sp };
}

/** Waits for the planning context (as-of date, weeks, FYs ...) and shows its loading and error states. */
export function WithContext({ children }) {
  const { context, loading, error, reload } = usePlanningContext();
  if (error && !context) return <section className="pcard"><ErrorState error={error} onRetry={reload} /></section>;
  if (!context) return <section className="pcard"><SkeletonCard rows={4} label={loading ? "Loading the planning context" : "Loading"} /></section>;
  return children(context);
}

export function PageHead({ title, subtitle, actions }) {
  return (
    <div className="ppage-head">
      <div>
        <h1 className="ppage-title" tabIndex={-1}>{title}</h1>
        {subtitle && <p className="ppage-sub">{subtitle}</p>}
      </div>
      {actions && <div className="ppage-actions">{actions}</div>}
    </div>
  );
}

export function FilterSelect({ id, label, value, onChange, children, className = "" }) {
  return (
    <div className={`pfilter ${className}`.trim()}>
      <label htmlFor={id} className="pfilter-label">{label}</label>
      <select id={id} className="pfilter-select" value={value} onChange={(e) => onChange(e.target.value)}>{children}</select>
    </div>
  );
}

export const Card = ({ title, subtitle, right, children, className = "", id, ...rest }) => (
  <section className={`pcard ${className}`.trim()} id={id} aria-label={title} {...rest}>
    {(title || right) && (
      <header className="pcard-head">
        <h2 className="pcard-title">{title}{subtitle && <small>{subtitle}</small>}</h2>
        {right && <div className="pcard-right">{right}</div>}
      </header>
    )}
    {children}
  </section>
);

/** Debounced copy of a value, for search boxes. */
export function useDebounced(value, ms = 300) {
  const [v, setV] = useState(value);
  useEffect(() => { const t = setTimeout(() => setV(value), ms); return () => clearTimeout(t); }, [value, ms]);
  return v;
}

export const has = (context, capability) => context.capabilities.includes(capability);
export const customersOf = (context, division) => context.customers.filter((c) => inDivisions(c, division ? [division] : []));

/**
 * The department a page shows: `?division=` (picked in the sidebar) or, for a planner, their only one.
 * Returns { division, label, empty, note } ("" and null when the page covers several departments); `empty` and `note`
 * describe a department without lines (see departments.js).
 */
export function useDepartment(context) {
  const [sp] = useSearchParams();
  return departmentState(context, sp.get("division") || "");
}

/** "Sales Summary - MMP": like the spreadsheet's sheet names, page titles carry the department. */
export const sheetTitle = (name, label) => (label ? `${name} - ${label}` : name);
