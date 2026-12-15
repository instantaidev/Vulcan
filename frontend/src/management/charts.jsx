import { useId, useState } from "react";
import { niceScale } from "../portal/index.js";
import useChartWidth, { labelEvery } from "../shell/useChartWidth.js";
import { inr } from "./components.jsx";

// Management charts (design: Sales Trend, Financial Year Performance, Division-wise Delays, Customer-wise Delays).
// Every chart has a visually hidden table with its numbers.

function SrTable({ caption, columns, rows }) {
  return (
    <table className="sr-only">
      <caption>{caption}</caption>
      <thead><tr>{columns.map((c) => <th key={c} scope="col">{c}</th>)}</tr></thead>
      <tbody>{rows.map((r, i) => <tr key={i}>{r.map((c, j) => (j === 0 ? <th key={j} scope="row">{c}</th> : <td key={j}>{c}</td>))}</tr>)}</tbody>
    </table>
  );
}

const crore = (v) => +(Number(v) / 1e7).toFixed(2);

/**
 * Bar pairs in crore (first series solid blue, second light), an optional line through the first series, value labels
 * optional, and a tooltip on hover or keyboard focus. data = [{ label, a, b }]; names = [first, second].
 */
export function PairChart({ data, names = ["Sales", "Target"], caption, height = 220, line = true, labels = false, tooltipTitle = (d) => d.label, missingB = "—", missingA = "—", highlight }) {
  // A null second value (e.g. a month that is not frozen) draws no bar and reads `missingB`; a null first value (a month
  // not reached yet) draws no bar and no point and reads `missingA`.
  const bText = (d) => (d.b == null ? missingB : inr(d.b));
  const aText = (d) => (d.a == null ? missingA : inr(d.a));
  const id = useId().replace(/:/g, "");
  const [hover, setHover] = useState(null);
  const [box, width, phone] = useChartWidth(560);
  const pad = { l: 34, r: 8, t: labels ? 22 : 12, b: 26 };
  const w = width - pad.l - pad.r, h = height - pad.t - pad.b;
  const { max, step } = niceScale(Math.max(...data.map((d) => Math.max(crore(d.a), crore(d.b))), 0));
  const ticks = Array.from({ length: Math.round(max / step) + 1 }, (_, i) => +(i * step).toFixed(2));
  const slot = w / Math.max(data.length, 1);
  const bw = Math.min(30, slot / 3);
  const y = (v) => pad.t + h - (crore(v) / max) * h;
  const pts = data.flatMap((d, i) => (d.a == null ? [] : [[pad.l + slot * i + slot / 2 - bw / 2, y(d.a)]]));
  const tip = hover != null ? data[hover] : null;
  const every = phone ? labelEvery(slot) : 1;  // thin the labels on a phone only
  return (
    <div className="m-chart" ref={box}>
      <svg viewBox={`0 0 ${width} ${height}`} width="100%" role="img" aria-label={caption}>
        <defs>
          <linearGradient id={`${id}a`} x1="0" y1="0" x2="0" y2="1"><stop offset="0" stopColor="#38aeff" /><stop offset="1" stopColor="#0065ff" /></linearGradient>
        </defs>
        {ticks.map((t) => (
          <g key={t}>
            <line x1={pad.l} x2={width - pad.r} y1={pad.t + h - (t / max) * h} y2={pad.t + h - (t / max) * h} stroke="#eef2f7" />
            <text x={pad.l - 8} y={pad.t + h - (t / max) * h + 3} textAnchor="end" className="m-axis">{t}</text>
          </g>
        ))}
        {data.map((d, i) => {
          const cx = pad.l + slot * i + slot / 2;
          return (
            <g key={d.label} tabIndex={0} role="button" aria-label={`${tooltipTitle(d)}: ${names[0]} ${aText(d)}, ${names[1]} ${bText(d)}`}
              onMouseEnter={() => setHover(i)} onMouseLeave={() => setHover(null)} onFocus={() => setHover(i)} onBlur={() => setHover(null)} onClick={() => setHover(i)} className="m-bar-group">
              <rect x={cx - slot / 2} y={pad.t} width={slot} height={h} fill={d.key != null && d.key === highlight ? "#eef4ff" : "transparent"} rx="4" />
              {d.a != null && <rect x={cx - bw - 1} y={y(d.a)} width={bw} height={Math.max(pad.t + h - y(d.a), 0)} rx="3" fill={`url(#${id}a)`} />}
              {d.b != null && <rect x={cx + 1} y={y(d.b)} width={bw} height={Math.max(pad.t + h - y(d.b), 0)} rx="3" fill="#dbe7ff" />}
              {labels && d.a != null && <text x={cx - bw / 2 - 1} y={y(d.a) - 6} textAnchor="middle" className="m-bar-label">{crore(d.a).toFixed(1)}</text>}
              {labels && d.b != null && <text x={cx + bw / 2 + 1} y={y(d.b) - 6} textAnchor="middle" className="m-bar-label">{crore(d.b).toFixed(1)}</text>}
              {i % every === 0 && <text x={cx} y={height - 8} textAnchor="middle" className="m-axis" fontWeight={d.key != null && d.key === highlight ? 700 : undefined}>{d.label}</text>}
            </g>
          );
        })}
        {line && pts.length > 1 && (
          <g pointerEvents="none">
            <polyline points={pts.map((p) => p.join(",")).join(" ")} fill="none" stroke="#2451f6" strokeWidth="2" />
            {pts.map(([x, py], i) => <circle key={i} cx={x} cy={py} r="3.5" fill="#2451f6" stroke="#fff" strokeWidth="1.5" />)}
          </g>
        )}
      </svg>
      {tip && (
        <div className="m-tooltip" role="status" style={{ left: `${((pad.l + slot * hover + slot / 2) / width) * 100}%` }}>
          <b>{tooltipTitle(tip)}</b>
          <span><i>{names[0]}</i>{aText(tip)}</span>
          <span><i>{names[1]}</i>{bText(tip)}</span>
        </div>
      )}
      <SrTable caption={caption} columns={["Period", names[0], names[1]]} rows={data.map((d) => [d.label, aText(d), bText(d)])} />
    </div>
  );
}

/** Stacked vertical bars: rows = [{ label, total, segments: {key: n} }], keys = [{ id, label, color }]. */
export function StackedBars({ rows, keys, caption, height = 200 }) {
  const [box, width, phone] = useChartWidth(540);
  const pad = { l: 28, r: 8, t: 22, b: 24 };
  const w = width - pad.l - pad.r, h = height - pad.t - pad.b;
  const { max, step } = niceScale(Math.max(...rows.map((r) => r.total), 0));
  const ticks = Array.from({ length: Math.round(max / step) + 1 }, (_, i) => Math.round(i * step));
  const slot = w / Math.max(rows.length, 1);
  const bw = Math.min(66, slot * 0.6);
  const every = phone ? labelEvery(slot, 44) : 1;
  return (
    <div className="m-chart" ref={box}>
      <svg viewBox={`0 0 ${width} ${height}`} width="100%" role="img" aria-label={caption}>
        {ticks.map((t) => (
          <g key={t}>
            <line x1={pad.l} x2={width - pad.r} y1={pad.t + h - (t / max) * h} y2={pad.t + h - (t / max) * h} stroke="#eef2f7" />
            <text x={pad.l - 6} y={pad.t + h - (t / max) * h + 3} textAnchor="end" className="m-axis">{t}</text>
          </g>
        ))}
        {rows.map((r, i) => {
          const cx = pad.l + slot * i + slot / 2;
          let top = pad.t + h;
          return (
            <g key={r.label}>
              {keys.map((k) => {
                const n = r.segments[k.id] ?? 0;
                const hh = (n / max) * h;
                top -= hh;
                return n > 0 ? <rect key={k.id} x={cx - bw / 2} y={top} width={bw} height={Math.max(hh - 1, 0)} fill={k.color} /> : null;
              })}
              <text x={cx} y={pad.t + h - (r.total / max) * h - 6} textAnchor="middle" className="m-bar-label">{r.total}</text>
              {i % every === 0 && <text x={cx} y={height - 6} textAnchor="middle" className="m-axis">{r.label}</text>}
            </g>
          );
        })}
      </svg>
      <div className="m-legend">{keys.map((k) => <span key={k.id}><i style={{ background: k.color }} />{k.label}</span>)}</div>
      <SrTable caption={caption} columns={["Department", ...keys.map((k) => k.label), "Total"]}
        rows={rows.map((r) => [r.label, ...keys.map((k) => String(r.segments[k.id] ?? 0)), String(r.total)])} />
    </div>
  );
}

/** Horizontal bars with the value at the end: rows = [{ label, value, color? }]. */
export function HBars({ rows, caption, colors = ["#2451f6", "#f59e0b", "#22c55e", "#8b5cf6", "#94a3b8"], format = (v) => v }) {
  const max = Math.max(...rows.map((r) => r.value), 1);
  return (
    <div className="m-hbars">
      {rows.map((r, i) => (
        <div className="m-hbar" key={`${r.label}-${i}`}>
          <span className="m-hbar-label" title={r.label}>{r.label}</span>
          <span className="m-hbar-track"><span style={{ width: `${Math.max((r.value / max) * 100, 2)}%`, background: r.color ?? colors[i % colors.length] }} /></span>
          <b>{format(r.value)}</b>
        </div>
      ))}
      <SrTable caption={caption} columns={["Item", "Value"]} rows={rows.map((r) => [r.label, String(format(r.value))])} />
    </div>
  );
}
