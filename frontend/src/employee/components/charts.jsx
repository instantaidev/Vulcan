import { useId, useState } from "react";
import { rupees } from "../format.js";
import useChartWidth, { labelEvery } from "../../shell/useChartWidth.js";

// The design's charts as small SVG components (design D4): ring, bar pairs with a trend line, horizontal bars.
// Every chart also renders a visually hidden table with its numbers.

export const COLORS = {
  blue: "#2451f6", blueLight: "#6c8bff", violet: "#8b5cf6", violetLight: "#b79cff", green: "#22c55e", track: "#e2e8f0",
  orange: "#f59e0b", red: "#ef4444", pink: "#ec4899",
};

/** Indian short form for axis labels: 12.5 Cr, 8 L, 5,000. */
export function shortInr(v) {
  const n = Math.abs(Number(v) || 0);
  if (n >= 1e7) return `${+(n / 1e7).toFixed(2)} Cr`;
  if (n >= 1e5) return `${+(n / 1e5).toFixed(1)} L`;
  return n.toLocaleString("en-IN");
}

/** "Nice" axis maximum and step for a set of values: 5 ticks from 0. */
export function niceScale(max, ticks = 4) {
  if (!(max > 0)) return { max: 1, step: 1 / ticks };
  const raw = max / ticks;
  const pow = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * pow).find((s) => s >= raw) ?? raw;
  return { max: step * ticks, step };
}

function SrTable({ caption, columns, rows }) {
  return (
    <div className="sr-only">
      <table>
        <caption>{caption}</caption>
        <thead><tr>{columns.map((c) => <th key={c} scope="col">{c}</th>)}</tr></thead>
        <tbody>{rows.map((r, i) => <tr key={i}>{r.map((c, j) => (j === 0 ? <th key={j} scope="row">{c}</th> : <td key={j}>{c}</td>))}</tr>)}</tbody>
      </table>
    </div>
  );
}

/**
 * A ring. `segments` = [{ value, color, label }]; with `total` the ring shows value/total of the circle (efficiency),
 * otherwise the segments share it (delay overview). `gap` leaves a small space between segments.
 */
export function DonutRing({ segments, total, size = 150, thickness = 16, gap = 0, track = COLORS.track, label, children, round = false, start = -90 }) {
  const r = (size - thickness) / 2;
  const c = 2 * Math.PI * r;
  const sum = total ?? segments.reduce((s, x) => s + x.value, 0);
  let offset = 0;
  const arcs = segments.filter((s) => s.value > 0).map((s) => {
    const len = sum > 0 ? (s.value / sum) * c : 0;
    const arc = { ...s, len: Math.max(len - gap, 0), at: offset };
    offset += len;
    return arc;
  });
  return (
    <div className="e-ring" style={{ width: size, height: size }}>
      <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`} role="img" aria-label={label}>
        <g transform={`rotate(${start} ${size / 2} ${size / 2})`} fill="none" strokeWidth={thickness}>
          <circle cx={size / 2} cy={size / 2} r={r} stroke={track} />
          {arcs.map((a, i) => (
            <circle key={i} cx={size / 2} cy={size / 2} r={r} stroke={a.color} strokeLinecap={round ? "round" : "butt"}
              strokeDasharray={`${a.len} ${c - a.len}`} strokeDashoffset={-a.at} />
          ))}
        </g>
      </svg>
      <div className="e-ring-center">{children}</div>
      <SrTable caption={label} columns={["Part", "Value"]} rows={segments.map((s) => [s.label ?? "", String(s.value)])} />
    </div>
  );
}

/**
 * Pairs of gradient bars (Sales blue, Target violet) with an optional line through the Sales bar tops.
 * data = [{ label, sales, target }]; `line`: "trend" (green with dots) or "arrow" (blue with an arrowhead) or none.
 */
export function BarPairs({ data, width: designWidth = 420, height = 200, line = "trend", barWidth = 14, caption }) {
  const [box, width, phone] = useChartWidth(designWidth);
  const id = useId().replace(/:/g, "");
  const pad = { l: 44, r: 8, t: 10, b: 28 };
  const w = width - pad.l - pad.r;
  const h = height - pad.t - pad.b;
  // A null target (a month or quarter not frozen) draws no target bar and reads "Not frozen yet" (client, 3 Dec 2026)
  const { max, step } = niceScale(Math.max(...data.map((d) => Math.max(d.sales, d.target ?? 0)), 0));
  const targetText = (d) => (d.target == null ? "Not frozen yet" : rupees(d.target));
  const ticks = Array.from({ length: Math.round(max / step) + 1 }, (_, i) => i * step);
  const slot = w / Math.max(data.length, 1);
  const y = (v) => pad.t + h - (v / max) * h;
  const pts = data.map((d, i) => [pad.l + slot * i + slot / 2, y(d.sales)]);
  const [active, setActive] = useState(null); // index of the period under the pointer or keyboard focus
  const tip = active != null && data[active];
  const every = phone ? labelEvery(slot) : 1;  // thin the labels on a phone only
  return (
    <div className="e-bars" ref={box} onMouseLeave={() => setActive(null)}>
      <svg viewBox={`0 0 ${width} ${height}`} width="100%" role="img" aria-label={caption}>
        <defs>
          <linearGradient id={`${id}s`} x1="0" y1="0" x2="0" y2="1"><stop offset="0" stopColor={COLORS.blueLight} /><stop offset="1" stopColor={COLORS.blue} /></linearGradient>
          <linearGradient id={`${id}t`} x1="0" y1="0" x2="0" y2="1"><stop offset="0" stopColor={COLORS.violetLight} /><stop offset="1" stopColor={COLORS.violet} /></linearGradient>
          <marker id={`${id}a`} viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0 0 10 5 0 10z" fill="#1d9bf0" /></marker>
        </defs>
        {ticks.map((t) => (
          <g key={t}>
            <line x1={pad.l} x2={width - pad.r} y1={y(t)} y2={y(t)} stroke="#eef2f7" />
            <text x={pad.l - 8} y={y(t) + 4} textAnchor="end" className="e-axis">{shortInr(t)}</text>
          </g>
        ))}
        {data.map((d, i) => {
          const cx = pad.l + slot * i + slot / 2;
          return (
            <g key={d.label}>
              <rect x={cx - barWidth} y={y(d.sales)} width={barWidth - 1} height={Math.max(pad.t + h - y(d.sales), 0)} rx="2" fill={`url(#${id}s)`} />
              {d.target != null && <rect x={cx + 1} y={y(d.target)} width={barWidth - 1} height={Math.max(pad.t + h - y(d.target), 0)} rx="2" fill={`url(#${id}t)`} />}
              {i % every === 0 && <text x={cx} y={height - 8} textAnchor="middle" className="e-axis">{d.label}</text>}
              {active === i && <rect className="e-bars-focus" x={cx - slot / 2} y={pad.t} width={slot} height={h} fill="#2451f6" opacity="0.06" pointerEvents="none" />}
            </g>
          );
        })}
        {line !== "none" && pts.length > 1 && (
          <g fill="none">
            <polyline points={pts.map((p) => p.join(",")).join(" ")} stroke={line === "arrow" ? "#1d9bf0" : COLORS.green} strokeWidth="2"
              markerEnd={line === "arrow" ? `url(#${id}a)` : undefined} />
            {line === "trend" && pts.map(([x, py], i) => <circle key={i} cx={x} cy={py} r="3" fill="#fff" stroke={COLORS.green} strokeWidth="1.5" />)}
          </g>
        )}
      </svg>
      <div className="e-bars-hits">
        {data.map((d, i) => (
          <span key={d.label} className="e-bars-hit" tabIndex={0} aria-label={`${d.label}: sales (invoiced) ${rupees(d.sales)}, target (frozen) ${targetText(d)}${d.note ? `. ${d.note}` : ""}`}
            style={{ left: `${((pad.l + slot * i) / width) * 100}%`, width: `${(slot / width) * 100}%` }}
            onMouseEnter={() => setActive(i)} onFocus={() => setActive(i)} onBlur={() => setActive(null)} onClick={() => setActive(i)} />
        ))}
      </div>
      {tip && (
        <div className="e-bars-tip" role="tooltip" style={{ left: `${((pad.l + slot * active + slot / 2) / width) * 100}%` }}>
          <b>{tip.label}</b>
          <span><i className="is-sales" />Sales (Invoiced) <strong>{rupees(tip.sales)}</strong></span>
          <span><i className="is-target" />Target (Frozen) <strong>{targetText(tip)}</strong></span>
          {tip.note && <small className="e-bars-note">{tip.note}</small>}
        </div>
      )}
      <SrTable caption={caption} columns={["Period", "Sales (Invoiced)", "Target (Frozen)"]} rows={data.map((d) => [d.label, String(d.sales), d.target == null ? "Not frozen yet" : String(d.target)])} />
    </div>
  );
}

/** Horizontal bars with a label and a value on each row (the month list). rows = [{ label, value, display }]. */
export function HBarList({ rows, caption, trackColor = "#eef2fb" }) {
  const id = useId().replace(/:/g, "");
  const max = Math.max(...rows.map((r) => r.value), 1);
  return (
    <div className="e-hbars">
      {rows.map((r) => (
        <div className="e-hbar" key={r.label}>
          <span className="e-hbar-label">{r.label}</span>
          <svg className="e-hbar-svg" viewBox="0 0 100 14" preserveAspectRatio="none" aria-hidden="true">
            <defs><linearGradient id={`${id}g`} x1="0" x2="1"><stop offset="0" stopColor={COLORS.blue} /><stop offset="1" stopColor={COLORS.blueLight} /></linearGradient></defs>
            <rect x="0" y="0" width="100" height="14" rx="7" fill={trackColor} />
            {r.value > 0 && <rect x="0" y="0" width={Math.max((r.value / max) * 100, 2)} height="14" rx="7" fill={`url(#${id}g)`} />}
          </svg>
          <span className="e-hbar-value">{r.display}</span>
        </div>
      ))}
      <SrTable caption={caption} columns={["Month", "Amount"]} rows={rows.map((r) => [r.label, r.display])} />
    </div>
  );
}
