import { useEffect, useRef, useState } from "react";
import Icon from "../../shell/icons.jsx";
import { allowedWeeks } from "../weeks.js";
import StatusPill from "./StatusPill.jsx";

/** "Saving…", a brief "Saved", or the error next to the cell (the full text is announced to screen readers). */
export function CellFeedback({ status, field }) {
  if (!status || (field && status.field && status.field !== field)) return <span className="pcell-fb" aria-live="polite" />;
  if (status.state === "saving") return <span className="pcell-fb is-saving" role="status">Saving…</span>;
  if (status.state === "saved") return <span className="pcell-fb is-saved" role="status">Saved</span>;
  return <span className="pcell-fb is-error" role="alert" title={status.message}>{status.message}</span>;
}

export function WeekCell({ line, context, editable, status, onSave }) {
  const label = line.plannedWeekLabel;
  if (!editable || line.locked) {
    return (
      <span className={`pweek${line.locked ? " is-locked" : ""}`}>
        {line.locked && <Icon name="lock" size={12} className="pweek-lock" />}
        <span title={line.locked ? "This line is locked" : undefined}>{label}</span>
        {line.locked && <span className="sr-only"> (locked)</span>}
      </span>
    );
  }
  const weeks = allowedWeeks(context.currentWeek);
  const value = `${line.plannedFy}-${line.plannedWeek}`;
  return (
    <span className="pcell">
      <select className="pweek-select" aria-label={`Planned week for ${line.salesOrder} line ${line.item}`} value={value}
        onChange={(e) => { const w = weeks.find((x) => x.value === e.target.value); if (w) onSave(line, { plannedFy: w.fy, plannedWeek: w.week }); }}>
        {!weeks.some((w) => w.value === value) && <option value={value}>{label}</option>}
        {weeks.map((w) => <option key={w.value} value={w.value}>{w.text}</option>)}
      </select>
      <CellFeedback status={status} field="plannedWeek" />
    </span>
  );
}

export function StatusCell({ line, context, editable, status, onSave }) {
  const current = context.statuses.find((s) => s.id === line.status);
  if (!editable || line.locked || line.dispatched) {
    return <StatusPill status={current} label={line.statusLabel} />;
  }
  const editableStatuses = context.statuses.filter((s) => !s.system && (!s.hidden || s.id === line.status));
  return (
    <span className="pcell">
      <select className={`pstatus-select pp pp--${current?.tone || "slate"}`} aria-label={`Status for ${line.salesOrder} line ${line.item}`} value={line.status}
        onChange={(e) => onSave(line, { status: e.target.value })}>
        {editableStatuses.map((s) => <option key={s.id} value={s.id}>{s.label}</option>)}
      </select>
      <CellFeedback status={status} field="status" />
    </span>
  );
}

/** Inline text: saves on Enter or blur when changed, Esc puts the saved text back. */
export function RemarkCell({ line, editable, status, onSave, field = "remarks", value = line.remarks, placeholder = "Add remark…" }) {
  const [text, setText] = useState(value || "");
  const input = useRef(null);
  const cancelled = useRef(false);
  const stored = useRef(value || "");
  stored.current = value || ""; // always the latest stored text, also inside async continuations
  useEffect(() => { setText(value || ""); }, [value, line.version]);
  if (!editable) return <span className="premark">{value || <span className="premark-none">—</span>}</span>;
  const commit = async () => {
    if (cancelled.current) { cancelled.current = false; return; } // Escape: nothing is saved
    if (text === stored.current) return;
    const res = await onSave(line, { [field]: text });
    if (!res.ok) setText(stored.current); // the cell goes back to what is stored (after a conflict: the colleague's text)
  };
  return (
    <span className="pcell">
      <input ref={input} className="premark-input" type="text" maxLength={200} value={text} placeholder={placeholder}
        aria-label={`Remark for ${line.salesOrder} line ${line.item}`}
        onChange={(e) => setText(e.target.value)} onBlur={commit}
        onKeyDown={(e) => {
          if (e.key === "Enter") { e.preventDefault(); commit(); }
          else if (e.key === "Escape") { cancelled.current = true; setText(stored.current); input.current?.blur(); }
        }} />
      <CellFeedback status={status} field={field} />
    </span>
  );
}

export function ReasonCell({ line, context, editable, status, onSave }) {
  const reason = context.reasons.find((r) => r.id === line.delayReason);
  if (!editable) return <span className="preason">{reason?.label || (line.delayReason ? line.delayReason : "—")}</span>;
  const byCategory = context.categories.map((c) => ({ ...c, reasons: context.reasons.filter((r) => r.category === c.id) }));
  const missing = !line.delayReason && line.countedDelay;
  return (
    <span className="pcell">
      <select className={`preason-select${missing ? " is-missing" : ""}`} aria-label={`Delay reason for ${line.salesOrder} line ${line.item}`}
        value={line.delayReason || ""} onChange={(e) => onSave(line, { delayReason: e.target.value || null })}>
        <option value="">Select reason</option>
        {byCategory.map((c) => (
          <optgroup key={c.id} label={c.label}>{c.reasons.map((r) => <option key={r.id} value={r.id}>{r.label}</option>)}</optgroup>
        ))}
      </select>
      <CellFeedback status={status} field="delayReason" />
    </span>
  );
}

export function CommunicationCell({ line, editable, status, onSave }) {
  if (line.communicatedWeek) return <span className="pcomm"><Icon name="mail" size={14} /> Sent {line.communicatedWeek}</span>;
  if (!editable) return <span className="premark-none">—</span>;
  return (
    <span className="pcell">
      <button type="button" className="pbtn pbtn--small" onClick={() => onSave(line, { communicated: true })}
        aria-label={`Mark as sent for ${line.salesOrder} line ${line.item}`}>Mark as sent</button>
      <CellFeedback status={status} field="communicated" />
    </span>
  );
}
