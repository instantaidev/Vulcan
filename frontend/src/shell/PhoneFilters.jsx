import { useState } from "react";
import Sheet from "./Sheet.jsx";

/**
 * Phone filters: a "Filters (n)" button, the active filters as removable chips, and a bottom sheet that edits a draft copy
 * and applies it on "Apply" (so the list does not reload on every tap). The page decides what the filters are:
 * `initial` is the draft's start (the applied filters), `chips` is [{ key, text }], `onRemove(key)` clears one,
 * `onApply(draft)` applies, `onClear()` clears all, and `children(draft, patch)` draws the controls.
 */
export default function PhoneFilters({ count, chips = [], initial, onApply, onRemove, onClear, children, extra }) {
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState(initial);
  const show = () => { setDraft(initial); setOpen(true); };
  const patch = (changes) => setDraft((d) => ({ ...d, ...changes }));
  return (
    <div className="pf">
      <button type="button" className="pf-btn" aria-haspopup="dialog" onClick={show}>
        Filters{count > 0 ? ` (${count})` : ""}
      </button>
      {extra}
      {chips.length > 0 && (
        <ul className="pf-chips" aria-label="Active filters">
          {chips.map((c) => (
            <li key={c.key} className="pf-chip">
              <span>{c.text}</span>
              <button type="button" aria-label={`Remove filter ${c.text}`} onClick={() => onRemove(c.key)}>✕</button>
            </li>
          ))}
        </ul>
      )}
      {open && (
        <Sheet title="Filters" onClose={() => setOpen(false)}
          footer={(
            <>
              <button type="button" onClick={() => { onClear(); setOpen(false); }}>Clear all</button>
              <button type="button" className="is-primary" onClick={() => { onApply(draft); setOpen(false); }}>Apply</button>
            </>
          )}>
          {children(draft, patch)}
        </Sheet>
      )}
    </div>
  );
}

/** A list of checkboxes for a multi-value filter; `value` is the list of chosen ids. With many options it gets a search box. */
export function CheckList({ label, options, value, onChange, allLabel = "All" }) {
  const [q, setQ] = useState("");
  const shown = options.filter((o) => !q || o.label.toLowerCase().includes(q.toLowerCase()));
  const toggle = (id) => onChange(value.includes(id) ? value.filter((x) => x !== id) : options.map((o) => o.value).filter((x) => value.includes(x) || x === id));
  return (
    <div className="sheet-field" role="group" aria-label={label}>
      <span className="sheet-label">{label}{value.length ? ` (${value.length})` : ` · ${allLabel}`}</span>
      {options.length > 8 && <input type="search" aria-label={`Search ${label}`} placeholder="Search" value={q} onChange={(e) => setQ(e.target.value)} />}
      <div className="pf-multi">
        {shown.map((o) => (
          <label key={o.value}><input type="checkbox" checked={value.includes(o.value)} onChange={() => toggle(o.value)} /> {o.label}</label>
        ))}
        {!shown.length && <span className="cl-empty">No match</span>}
      </div>
    </div>
  );
}
