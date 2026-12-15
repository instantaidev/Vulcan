import { useRef, useState } from "react";
import { formatInr } from "../format.js";

// Chart colours from the designs (D15). Every chart can also be shown as a table.
export const CATEGORY_COLORS = { "raw-material": "#172b4d", design: "#f2c94c", qa: "#d45342", mitigation: "#2563eb", external: "#25a779", none: "#94a3b8" };
const colorOf = (id) => CATEGORY_COLORS[id] || "#64748b";

function ChartShell({ title, subtitle, legend, children, table, className = "" }) {
  const [asTable, setAsTable] = useState(false);
  return (
    <section className={`pchart ${className}`} aria-label={title}>
      <header className="pchart-head">
        <div><h3 className="pchart-title">{title}</h3>{subtitle && <p className="pchart-sub">{subtitle}</p>}</div>
        <div className="pchart-tools">
          {legend}
          <button type="button" className="pbtn pbtn--link" aria-pressed={asTable} onClick={() => setAsTable((v) => !v)}>
            {asTable ? "Show as chart" : "Show as table"}
          </button>
        </div>
      </header>
      {asTable ? table : children}
    </section>
  );
}

const DataTable = ({ head, rows }) => (
  <table className="pchart-table">
    <thead><tr>{head.map((h) => <th key={h} scope="col">{h}</th>)}</tr></thead>
    <tbody>{rows.map((r) => <tr key={r[0]}>{r.map((c, i) => (i === 0 ? <th key={i} scope="row">{c}</th> : <td key={i}>{c}</td>))}</tr>)}</tbody>
  </table>
);

/** 100% stacked bar of counted delays by reason category (Delays Management). items: [{category,label,count,share}] */
export function StackedReasonBar({ title, subtitle, items }) {
  const legend = (
    <ul className="pchart-legend" aria-hidden="true">
      {items.map((i) => <li key={i.category}><span className="pchart-dot" style={{ background: colorOf(i.category) }} />{i.label.toUpperCase()}</li>)}
    </ul>
  );
  return (
    <ChartShell title={title} subtitle={subtitle} legend={legend} className="pchart--stack"
      table={<DataTable head={["Reason category", "Delays", "Share"]} rows={items.map((i) => [i.label, i.count, `${i.share}%`])} />}>
      {items.length === 0 ? <p className="pchart-empty">No delays to show.</p> : (
        <div className="pstack" role="list">
          {items.map((i) => (
            <div key={i.category} role="listitem" tabIndex={0} className="pstack-seg" style={{ flexGrow: Math.max(i.count, 0.0001), background: colorOf(i.category), color: i.category === "design" ? "#17232d" : "#fff" }}
              aria-label={`${i.label}: ${i.count} delay${i.count === 1 ? "" : "s"}, ${i.share}%`} title={`${i.label}: ${i.count} (${i.share}%)`}>
              <span className="pstack-n">{i.count}</span>
            </div>
          ))}
        </div>
      )}
    </ChartShell>
  );
}

/** Horizontal bars of open delays by reason category (Delays by customer). items: [{category,label,count}] */
export function ReasonBars({ title, subtitle, items, emptyText = "No open delays." }) {
  const max = Math.max(1, ...items.map((i) => i.count));
  return (
    <ChartShell title={title} subtitle={subtitle} className="pchart--bars"
      table={<DataTable head={["Reason category", "Open delays"]} rows={items.map((i) => [i.label, i.count])} />}>
      {items.length === 0 ? <p className="pchart-empty">{emptyText}</p> : (
        <>
          <ul className="pbars">
            {items.map((i) => (
              <li key={i.category} tabIndex={0} className="pbars-row" aria-label={`${i.label}: ${i.count} open delay${i.count === 1 ? "" : "s"}`}>
                <span className="pbars-label">{i.label}</span>
                <span className="pbars-track"><span className="pbars-bar" style={{ width: `${(i.count / max) * 100}%`, background: colorOf(i.category) }}><b>{i.count}</b></span></span>
              </li>
            ))}
          </ul>
          <ul className="pchart-legend pchart-legend--grid" aria-hidden="true">
            {items.map((i) => <li key={i.category}><span className="pchart-dot" style={{ background: colorOf(i.category) }} />{i.label}</li>)}
          </ul>
        </>
      )}
    </ChartShell>
  );
}

const niceMax = (v) => { if (v <= 0) return 1; const p = 10 ** Math.floor(Math.log10(v)); const n = v / p; return (n <= 1 ? 1 : n <= 2 ? 2 : n <= 5 ? 5 : 10) * p; };

/** Vertical bars of open plan value by planned week; the current week is red, future weeks grey (Reports). */
export function WeeklyBars({ title, subtitle, data }) {
  const [focus, setFocus] = useState(-1);
  const refs = useRef([]);
  const W = 1000, H = 300, L = 54, B = 26, T = 8;
  const max = niceMax(Math.max(0, ...data.map((d) => d.value)));
  const bw = data.length ? (W - L) / data.length : 0;
  const y = (v) => T + (H - T - B) * (1 - v / max);
  const ticks = [0, 1, 2, 3, 4, 5].map((i) => (max / 5) * i);
  const legend = (
    <ul className="pchart-legend" aria-hidden="true">
      <li><span className="pchart-dot" style={{ background: "#d45342" }} />CURRENT WEEK</li>
      <li><span className="pchart-dot" style={{ background: "#586571" }} />FUTURE PLAN</li>
    </ul>
  );
  const move = (i, e) => {
    const next = e.key === "ArrowRight" ? i + 1 : e.key === "ArrowLeft" ? i - 1 : e.key === "Home" ? 0 : e.key === "End" ? data.length - 1 : null;
    if (next === null) return;
    e.preventDefault();
    const n = Math.max(0, Math.min(data.length - 1, next));
    refs.current[n]?.focus();
  };
  const readout = focus >= 0 && data[focus] ? `${data[focus].week}: ${formatInr(data[focus].value)}${data[focus].current ? ", current week" : ""}` : "";
  return (
    <ChartShell title={title} subtitle={subtitle} legend={legend} className="pchart--weekly"
      table={<DataTable head={["Week", "Open plan value"]} rows={data.map((d) => [d.week + (d.current ? " (current)" : ""), formatInr(d.value)])} />}>
      {data.length === 0 ? <p className="pchart-empty">No open plan to show.</p> : (
        <>
          <svg className="pweekly" viewBox={`0 0 ${W} ${H}`} role="group" aria-label={`${title}. Use the arrow keys to move between weeks.`} preserveAspectRatio="none">
            {ticks.map((t) => (
              <g key={t}>
                <line x1={L} x2={W} y1={y(t)} y2={y(t)} stroke="#e2e8f0" strokeWidth="1" />
                <text x={L - 8} y={y(t) + 4} textAnchor="end" fontSize="11" fill="#64748b">{t === 0 ? "0 L" : formatInr(t, { sign: false })}</text>
              </g>
            ))}
            {data.map((d, i) => {
              const h = (H - T - B) * (d.value / max);
              return (
                <g key={d.weekIndex} ref={(el) => { refs.current[i] = el; }} tabIndex={i === 0 || focus === i ? 0 : -1} className="pweekly-bar"
                  aria-label={`${d.week}: ${formatInr(d.value)}${d.current ? ", current week" : ""}`} role="img"
                  onFocus={() => setFocus(i)} onBlur={() => setFocus(-1)} onKeyDown={(e) => move(i, e)}>
                  <title>{`${d.week}: ${formatInr(d.value)}`}</title>
                  <rect x={L + i * bw + 3} y={H - B - h} width={Math.max(bw - 6, 2)} height={Math.max(h, 0)} fill={d.current ? "#d45342" : "#586571"} />
                  <text x={L + i * bw + bw / 2} y={H - 8} textAnchor="middle" fontSize="10" fill="#64748b">{d.week}</text>
                </g>
              );
            })}
          </svg>
          <p className="sr-only" role="status" aria-live="polite">{readout}</p>
        </>
      )}
    </ChartShell>
  );
}
