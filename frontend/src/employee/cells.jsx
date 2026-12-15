import { useEffect, useRef, useState } from "react";
import { allowedWeeks } from "../planning/weeks.js";
import { useCardVariant } from "../shell/CardList.jsx";
import { svg } from "./assets.js";
import { FilterPopover } from "./components/FilterPopover.jsx";

// Editable cells of the Employee tables. They call `onSave(line, changes)` of useLineEditor and show its feedback.
export function Feedback({ status, field, onRetry }) {
  if (!status || (status.field && status.field !== field)) return <span className="e-fb" aria-live="polite" />;
  if (status.state === "saving") return <span className="e-fb is-saving" role="status">Saving…</span>;
  if (status.state === "saved") return <span className="e-fb is-saved" role="status">Saved</span>;
  // A failed save on a phone card offers a retry (not after a conflict: the card then shows the colleague's values).
  return (
    <span className="e-fb is-error" role="alert" title={status.message}>
      {status.message}
      {onRetry && !status.conflict && status.changes && <button type="button" className="cl-retry" onClick={onRetry}>Retry</button>}
    </span>
  );
}

/** On a card, a failed save keeps what the user picked visible (with Retry) instead of snapping back to the saved value. */
const attempted = (status, field, key, saved) => (status?.state === "error" && !status.conflict && status.field === field && status.changes && key in status.changes ? status.changes[key] : saved);

const Lock = ({ children }) => (
  <span className="cl-lock">
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><rect x="5" y="11" width="14" height="10" rx="2" /><path d="M8 11V8a4 4 0 0 1 8 0v3" /></svg>
    {children}
  </span>
);

const TONE = { slate: "grey", gray: "grey", indigo: "blue", blue: "blue", yellow: "amber", amber: "amber", orange: "amber", green: "green", emerald: "green", red: "red", rose: "red" };
export const pillClass = (tone) => TONE[tone] ?? "grey";

/** SO Release Status: a coloured pill, or the same pill as a select when the user may change it. */
export function StatusCell({ line, context, editable, status, onSave }) {
  const card = useCardVariant();
  const shown = card ? attempted(status, "status", "status", line.status) : line.status;
  const current = context.statuses.find((s) => s.id === shown);
  const cls = `e-pill is-${pillClass(current?.tone)}`;
  if (!editable || line.locked || line.dispatched) return card && (line.locked || line.dispatched) && editable ? <Lock>{line.statusLabel}</Lock> : <span className={cls}>{line.statusLabel}</span>;
  return (
    <span className="e-cellwrap">
      <select className={cls} aria-label={`Status of ${line.salesOrder} line ${line.item}`} value={shown} onChange={(e) => onSave(line, { status: e.target.value })}>
        {context.statuses.filter((s) => !s.system && (!s.hidden || s.id === shown)).map((s) => <option key={s.id} value={s.id}>{s.label}</option>)}
      </select>
      <Feedback status={status} field="status" onRetry={card ? () => onSave(line, status.changes) : undefined} />
    </span>
  );
}

/** Planned Week: a select of the weeks a planner may pick; read-only (with a lock) when the week is frozen or past. */
export function PlannedWeekCell({ line, context, editable, status, onSave }) {
  const card = useCardVariant();
  if (!editable || line.locked) {
    if (card && line.locked) return <Lock>{line.plannedWeekDisplay ?? line.plannedWeekLabel} <span className="sr-only">(locked)</span></Lock>;
    return <span className={`e-select is-locked`}><span className="e-weektext">{line.plannedWeekDisplay ?? line.plannedWeekLabel}</span>{line.locked && <span className="sr-only"> (locked)</span>}</span>;
  }
  const weeks = allowedWeeks(context.currentWeek);
  const saved = line.notPlanned ? "" : `${line.plannedFy}-${line.plannedWeek}`;
  const tried = card && status?.state === "error" && !status.conflict && status.field === "plannedWeek" && status.changes ? `${status.changes.plannedFy}-${status.changes.plannedWeek}` : null;
  const value = tried ?? saved;
  return (
    <span className="e-cellwrap">
      <span className="e-select">
        <select aria-label={`Planned week of ${line.salesOrder} line ${line.item}`} value={value}
          onChange={(e) => { const w = weeks.find((x) => x.value === e.target.value); if (w) onSave(line, { plannedFy: w.fy, plannedWeek: w.week }); }}>
          {line.notPlanned && <option value="">Not planned</option>}
          {!line.notPlanned && !weeks.some((w) => w.value === saved) && <option value={saved}>{line.plannedWeekDisplay ?? line.plannedWeekLabel}</option>}
          {weeks.map((w) => <option key={w.value} value={w.value} title={w.text}>{`${w.label} ${w.year}`}</option>)}
        </select>
        <img src={svg("planning", "chevron-down3")} alt="" />
      </span>
      <Feedback status={status} field="plannedWeek" onRetry={card ? () => onSave(line, status.changes) : undefined} />
    </span>
  );
}

/** Remarks: saves on Enter or blur when changed; Escape puts the saved text back. */
export function RemarkInput({ line, editable, status, onSave, field = "remarks", value = line.remarks }) {
  const [text, setText] = useState(value || "");
  const ref = useRef(null);
  const cancelled = useRef(false);
  const stored = useRef(value || "");
  stored.current = value || "";
  useEffect(() => { setText(value || ""); }, [value, line.version]);
  if (!editable) return <span className="e-cell-muted">{value || ""}</span>;
  const commit = async () => {
    if (cancelled.current) { cancelled.current = false; return; }
    if (text === stored.current) return;
    const res = await onSave(line, { [field]: text });
    if (!res.ok) setText(stored.current);
  };
  return (
    <span className="e-cellwrap">
      <input ref={ref} className="e-remark" type="text" maxLength={200} value={text} placeholder="Add remark…"
        aria-label={`Remarks of ${line.salesOrder} line ${line.item}`}
        onChange={(e) => setText(e.target.value)} onBlur={commit}
        onKeyDown={(e) => {
          if (e.key === "Enter") { e.preventDefault(); commit(); }
          else if (e.key === "Escape") { cancelled.current = true; setText(stored.current); ref.current?.blur(); }
        }} />
      <Feedback status={status} field={field} />
    </span>
  );
}

/** Remarks: a select of the configured options (or the empty choice). A stored free-text remark that is not an option is shown
 * as the current value marked "(old)" until someone picks a new one. Read-only users see the text. */
export function RemarkSelect({ line, options, editable, status, onSave }) {
  const card = useCardVariant();
  const saved = line.remarks || "";
  const current = card ? attempted(status, "remarks", "remarks", saved) : saved;
  const old = saved && !options.includes(saved);
  if (!editable) return <span className="e-cell-muted">{saved}</span>;
  return (
    <span className="e-cellwrap">
      <span className="e-select e-select--remark">
        <select aria-label={`Remarks of ${line.salesOrder} line ${line.item}`} value={current} onChange={(e) => onSave(line, { remarks: e.target.value })}>
          <option value="">Select remark</option>
          {old && <option value={saved}>{`${saved} (old)`}</option>}
          {options.map((o) => <option key={o} value={o}>{o}</option>)}
        </select>
        <img src={svg("planning", "chevron-down3")} alt="" />
      </span>
      <Feedback status={status} field="remarks" onRetry={card ? () => onSave(line, status.changes) : undefined} />
    </span>
  );
}

/** Reason for Delay: a select grouped by category, for users with delay-edit. */
/** Reason for Delay: several reasons can be ticked (client, 3 Dec 2026). A button lists the chosen reasons; it opens the
 * reasons by category as checkboxes, saved together with "Save". Read-only: the reasons as text. */
export function ReasonSelect({ line, context, editable, status, onSave }) {
  const saved = line.delayReasons ?? (line.delayReason ? [line.delayReason] : []);
  const labelOf = (id) => context.reasons.find((r) => r.id === id)?.label ?? id;
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState(saved);
  const box = useRef(null);
  if (!editable) return <span className="e-cell-muted">{saved.map(labelOf).join(", ")}</span>;
  const groups = context.categories.map((c) => ({ ...c, reasons: context.reasons.filter((r) => r.category === c.id) })).filter((g) => g.reasons.length);
  const toggle = (id) => setDraft((d) => (d.includes(id) ? d.filter((x) => x !== id) : [...d, id]));
  const start = () => { setDraft(saved); setOpen(true); };
  const save = () => {
    setOpen(false);
    if (draft.length !== saved.length || draft.some((x) => !saved.includes(x))) onSave(line, { delayReasons: draft });
  };
  const name = `Reason for delay of ${line.salesOrder} line ${line.item}`;
  return (
    <span className="e-cellwrap" ref={box}>
      <button type="button" className="e-select e-select--reason e-reasons-btn" aria-label={name} aria-haspopup="dialog" aria-expanded={open}
        onClick={() => (open ? setOpen(false) : start())} title={saved.map(labelOf).join(", ")}>
        <span className={saved.length ? "" : "e-filter-ph"}>{saved.length ? saved.map(labelOf).join(", ") : "Select reasons"}</span>
        {saved.length > 1 && <b className="e-reasons-n">{saved.length}</b>}
        <img src={svg("planning", "chevron-down3")} alt="" />
      </button>
      {open && (
        <FilterPopover anchor={box} onClose={save} className="m-colpop e-reasons-pop" label={name}>
          <div className="e-reasons-list" role="group" aria-label="Reasons for delay">
            {groups.map((g) => (
              <fieldset key={g.id}>
                <legend>{g.label}</legend>
                {g.reasons.map((r) => (
                  <label key={r.id}><input type="checkbox" checked={draft.includes(r.id)} onChange={() => toggle(r.id)} /><span>{r.label}</span></label>
                ))}
              </fieldset>
            ))}
          </div>
          <div className="m-colpop-foot">
            <button type="button" className="m-link" onClick={() => setDraft([])}>Clear</button>
            <button type="button" className="m-colpop-done" onClick={save}>Save</button>
          </div>
        </FilterPopover>
      )}
      <Feedback status={status} field="delayReasons" />
    </span>
  );
}
