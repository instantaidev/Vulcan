import { useRef } from "react";
import { fyLabel, formatMonth } from "../planning/format.js";
import Icon from "./icons.jsx";
import usePeriod from "./usePeriod.js";
import { usePlanningContext } from "./PlanningContext.jsx";

/** FINANCIAL YEAR select and the Apr-Mar tabs (arrow keys, Home and End), plus the freeze lock text. */
export default function MonthStrip() {
  const { context } = usePlanningContext();
  const { fy, month, months, setFy, setMonth } = usePeriod();
  const tabs = useRef([]);
  if (!context) return null;

  const move = (to) => { const m = months[(to + months.length) % months.length]; if (m) { setMonth(m.month); tabs.current[months.indexOf(m)]?.focus(); } };
  const onKey = (e, i) => {
    if (e.key === "ArrowRight") { e.preventDefault(); move(i + 1); }
    else if (e.key === "ArrowLeft") { e.preventDefault(); move(i - 1); }
    else if (e.key === "Home") { e.preventDefault(); move(0); }
    else if (e.key === "End") { e.preventDefault(); move(months.length - 1); }
  };
  return (
    <div className="vs-strip">
      <label className="vs-strip-fy" htmlFor="vs-strip-fy">FINANCIAL YEAR</label>
      <select id="vs-strip-fy" className="vs-select-dark" value={fy} onChange={(e) => setFy(Number(e.target.value))}>
        {context.fyList.map((f) => <option key={f.fy} value={f.fy}>{`${f.fy}-${String(f.fy + 1).slice(2)}`}</option>)}
      </select>
      <div role="tablist" aria-label="Month" className="vs-months">
        {months.map((m, i) => (
          <button key={m.month} ref={(el) => { tabs.current[i] = el; }} role="tab" type="button" aria-selected={m.month === month}
            tabIndex={m.month === month ? 0 : -1} className={`vs-month${m.month === month ? " is-selected" : ""}`}
            onClick={() => setMonth(m.month)} onKeyDown={(e) => onKey(e, i)}
            title={m.frozen ? `${formatMonth(m.month)} is frozen` : undefined}>
            {m.label}
          </button>
        ))}
      </div>
      {context.frozenThroughLabel && (
        <p className="vs-lock"><Icon name="lock" size={14} /> <span>{context.frozenThroughLabel}</span></p>
      )}
      <span className="sr-only">{fyLabel(fy)}</span>
    </div>
  );
}
