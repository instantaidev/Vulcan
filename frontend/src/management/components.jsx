import { useEffect, useId, useMemo, useRef, useState } from "react";
import { inDivisions } from "../shell/customerDivisions.js";
import PhoneFilters, { CheckList } from "../shell/PhoneFilters.jsx";
import useFocusTrap from "../shell/useFocusTrap.js";
import useIsPhone from "../shell/useIsPhone.js";
import Icon from "./icons.jsx";

// Building blocks of the management pages (design: `Vulcan Design Folder ( Management )`).

/** ₹ in the design's short form: ₹15.16 Cr, ₹64.4 L, ₹9,500. */
export function inr(value, { decimals = 2 } = {}) {
  const v = Number(value);
  if (!Number.isFinite(v)) return "—";
  const sign = v < 0 ? "-" : "";
  const n = Math.abs(v);
  if (n >= 1e7) return `${sign}₹${(n / 1e7).toFixed(decimals)} Cr`;
  if (n >= 1e5) return `${sign}₹${(n / 1e5).toFixed(1)} L`;
  return `${sign}₹${Math.round(n).toLocaleString("en-IN")}`;
}

/** "+12.4%" / "−3.0%"; null shows nothing. */
export const pct = (v, d = 1) => (v == null || !Number.isFinite(Number(v)) ? "" : `${Number(v).toFixed(d)}%`);

/** A labelled native select, styled as the design's dropdown (native keeps keyboard and screen readers right). */
export function Select({ label, value, onChange, options, id, wide = false }) {
  const auto = useId();
  const sid = id ?? `m-sel-${auto.replace(/:/g, "")}`;
  return (
    <div className={`m-filter${wide ? " is-wide" : ""}`}>
      <label htmlFor={sid}>{label}</label>
      <div className="m-select">
        <select id={sid} value={value} onChange={(e) => onChange(e.target.value)}>
          {options.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
        </select>
        <Icon name="chevron-down" size={16} />
      </div>
    </div>
  );
}

const listOf = (text) => (text ? String(text).split(",").filter(Boolean) : []);

/**
 * A dropdown that takes several values (design D2 of management-layout-v2). `value` is a list; `onChange` gets the new list.
 * A checkbox list with a search box when there are more than 8 options. The trigger reads "All …", the one name, or
 * "N selected". Keyboard: arrows move, Space or Enter toggle, Escape closes. ARIA: listbox, aria-multiselectable.
 */
/** `selectAll` (month filter): the first row ticks every (searched) option instead of clearing; empty shows `allLabel`. */
export function MultiSelect({ label, value, onChange, options, allLabel = "All", noun = "selected", id, wide = false, selectAll = false, search = false }) {
  const auto = useId().replace(/:/g, "");
  const sid = id ?? `m-multi-${auto}`;
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);
  const root = useRef(null);
  const chosen = useMemo(() => new Set(value), [value]);
  const shown = useMemo(() => options.filter((o) => !query || o.label.toLowerCase().includes(query.toLowerCase())), [options, query]);
  const names = options.filter((o) => chosen.has(o.value)).map((o) => o.label);
  const text = !value.length ? allLabel : names.length === 1 ? names[0] : `${value.length} ${noun}`;

  useEffect(() => {
    if (!open) return undefined;
    const close = (e) => { if (!root.current?.contains(e.target)) setOpen(false); };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, [open]);
  useEffect(() => { setActive(0); }, [query, open]);

  const toggle = (v) => onChange(chosen.has(v) ? value.filter((x) => x !== v) : options.map((o) => o.value).filter((x) => chosen.has(x) || x === v));
  const onKey = (e) => {
    if (e.key === "Escape") { setOpen(false); root.current?.querySelector("button.m-multi-trigger")?.focus(); return; }
    if (e.key === "ArrowDown") { e.preventDefault(); setOpen(true); setActive((a) => Math.min(a + 1, shown.length - 1)); }
    else if (e.key === "ArrowUp") { e.preventDefault(); setActive((a) => Math.max(a - 1, 0)); }
    else if ((e.key === "Enter" || e.key === " ") && open && shown[active] && e.target.tagName !== "BUTTON" && !(e.key === " " && e.target.tagName === "INPUT")) {
      e.preventDefault(); toggle(shown[active].value);
    }
  };
  return (
    <div className={`m-filter m-multi${wide ? " is-wide" : ""}`} ref={root} onKeyDown={onKey}>
      <span id={`${sid}-label`} className="m-filter-label">{label}</span>
      <div className="m-select">
        <button type="button" id={sid} className="m-multi-trigger" aria-haspopup="listbox" aria-expanded={open}
          aria-labelledby={`${sid}-label ${sid}`} onClick={() => setOpen((o) => !o)}>{text}</button>
        <Icon name="chevron-down" size={16} />
      </div>
      {open && (
        <div className="m-multi-pop">
          {(search || options.length > 8) && (
            <input type="search" className="m-multi-search" aria-label={`Search ${label}`} placeholder="Search" value={query}
              onChange={(e) => setQuery(e.target.value)} autoFocus />
          )}
          <ul role="listbox" aria-multiselectable="true" aria-labelledby={`${sid}-label`} tabIndex={-1}
            aria-activedescendant={shown[active] ? `${sid}-o-${shown[active].value}` : undefined}>
            {selectAll ? (() => {
              const every = shown.length > 0 && shown.every((o) => chosen.has(o.value));
              const pick = () => onChange(every ? value.filter((v) => !shown.some((o) => o.value === v))
                : options.map((o) => o.value).filter((v) => chosen.has(v) || shown.some((o) => o.value === v)));
              return (
                <li role="option" aria-selected={every} className="m-multi-all" onClick={pick}>
                  <input type="checkbox" tabIndex={-1} readOnly checked={every} aria-hidden="true" /> Select all
                </li>
              );
            })() : (
              <li role="option" aria-selected={!value.length} className="m-multi-all" onClick={() => onChange([])}>
                <input type="checkbox" tabIndex={-1} readOnly checked={!value.length} aria-hidden="true" /> {allLabel}
              </li>
            )}
            {shown.map((o, i) => (
              <li key={o.value} id={`${sid}-o-${o.value}`} role="option" aria-selected={chosen.has(o.value)}
                className={i === active ? "is-active" : ""} onClick={() => toggle(o.value)}>
                <input type="checkbox" tabIndex={-1} readOnly checked={chosen.has(o.value)} aria-hidden="true" /> {o.label}
              </li>
            ))}
            {!shown.length && <li className="m-multi-none" aria-disabled="true">No match</li>}
          </ul>
        </div>
      )}
    </div>
  );
}

/** Division and Customer (several each), then the page's own dropdowns, then an optional Export button.
 * `extra`: [{ key, label, options, multi?, allLabel?, noun? }]; a `multi` one holds a list, the others one value. */
/** `showCustomer` false hides the Customer filter (Frozen Plan, client 3 Dec 2026). "Clear all filters" resets Division,
 * Customer, the page's own filters (`extra`) and `clearKeys` (filters kept elsewhere on the page) to their defaults. */
export function FilterStrip({ filters, set, divisions, customers, extra = [], onExport, exporting, divisionLabel = "Division", customerLabel = "Customer",
  showCustomer = true, clearKeys = [] }) {
  const phone = useIsPhone();
  const clearAll = () => set({ division: [], customer: [], ...Object.fromEntries([...extra.map((e) => e.key), ...clearKeys].map((k) => [k, ""])) });
  if (phone) return <PhoneStrip filters={filters} set={set} divisions={divisions} customers={customers} extra={extra} onExport={onExport} exporting={exporting} divisionLabel={divisionLabel} customerLabel={customerLabel} showCustomer={showCustomer} />;
  return (
    <div className="m-filters" role="group" aria-label="Filters">
      <MultiSelect label={divisionLabel} allLabel="All divisions" noun="divisions" value={listOf(filters.division)} onChange={(v) => set({ division: v })}
        options={divisions.map((d) => ({ value: d.id, label: d.label }))} />
      {showCustomer && (
        <MultiSelect label={customerLabel} allLabel="All customers" noun="customers" value={listOf(filters.customer)} onChange={(v) => set({ customer: v })}
          options={customers.map((c) => ({ value: c.id, label: c.name }))} />
      )}
      {extra.map((e) => (e.multi
        ? <MultiSelect key={e.key} label={e.label} allLabel={e.allLabel} noun={e.noun} value={listOf(filters[e.key])} onChange={(v) => set({ [e.key]: v })} options={e.options}
            selectAll={e.selectAll} search={e.search} />
        : <Select key={e.key} label={e.label} value={filters[e.key]} onChange={(v) => set({ [e.key]: v })} options={e.options} />))}
      {(() => {
        const picked = listOf(filters.division);
        const notes = divisions.filter((d) => picked.includes(d.id) && d.dataNote).map((d) => d.dataNote);
        return notes.length ? <p className="m-note m-filter-note" role="note">{[...new Set(notes)].join(" ")}</p> : null;
      })()}
      <button type="button" className="m-link m-strip-clear" onClick={clearAll}><Icon name="funnel" size={14} /> Clear all filters</button>
      {onExport && (
        <button type="button" className="m-export" onClick={onExport} disabled={exporting}>
          <Icon name="download" size={18} /> {exporting ? "Exporting…" : "Export to Excel"}
        </button>
      )}
    </div>
  );
}

/** The filter strip on a phone: one "Filters (n)" button and chips; the dropdowns are in a bottom sheet. Same query values as the strip. */
function PhoneStrip({ filters, set, divisions, customers, extra, onExport, exporting, divisionLabel, customerLabel, showCustomer = true }) {
  const keys = ["division", ...(showCustomer ? ["customer"] : []), ...extra.map((e) => e.key)];
  const read = () => Object.fromEntries(keys.map((k) => [k, k === "division" || k === "customer" || extra.find((e) => e.key === k)?.multi ? listOf(filters[k]) : filters[k]]));
  const allOf = (e) => e.options[0]?.value ?? "";
  const names = (k, list) => (k === "division" ? divisions.filter((d) => list.includes(d.id)).map((d) => d.label) : customers.filter((c) => list.includes(c.id)).map((c) => c.name));
  const chips = [];
  for (const k of ["division", ...(showCustomer ? ["customer"] : [])]) for (const [id, text] of listOf(filters[k]).map((id, i) => [id, names(k, listOf(filters[k]))[i] ?? id])) chips.push({ key: `${k}:${id}`, text });
  for (const e of extra) {
    if (e.multi && e.defaultValue != null && listOf(filters[e.key]).join(",") === e.defaultValue) continue;  // the default is no filter
    if (e.multi) for (const id of listOf(filters[e.key])) chips.push({ key: `${e.key}:${id}`, text: e.options.find((o) => o.value === id)?.label ?? id });
    else if (filters[e.key] && filters[e.key] !== allOf(e)) chips.push({ key: `${e.key}:`, text: `${e.label}: ${e.options.find((o) => o.value === filters[e.key])?.label ?? filters[e.key]}` });
  }
  const remove = (chip) => {
    const [k, id] = chip.split(/:(.*)/s);
    const e = extra.find((x) => x.key === k);
    if (e && !e.multi) set({ [k]: allOf(e) });
    else set({ [k]: listOf(filters[k]).filter((x) => x !== id) });
  };
  const clearAll = () => set(Object.fromEntries(keys.map((k) => [k, extra.find((e) => e.key === k && !e.multi) ? allOf(extra.find((e) => e.key === k)) : []])));
  const picked = listOf(filters.division);
  const notes = divisions.filter((d) => picked.includes(d.id) && d.dataNote).map((d) => d.dataNote);
  return (
    <div className="m-filters m-filters--phone" role="group" aria-label="Filters">
      <PhoneFilters count={chips.length} chips={chips} initial={read()} onApply={(d) => set(d)} onRemove={remove} onClear={clearAll}
        extra={onExport && <button type="button" className="m-export" onClick={onExport} disabled={exporting}><Icon name="download" size={18} /> {exporting ? "Exporting…" : "Export to Excel"}</button>}>
        {(draft, patch) => (
          <>
            <CheckList label={divisionLabel} allLabel="All divisions" value={draft.division} onChange={(v) => patch({ division: v })} options={divisions.map((d) => ({ value: d.id, label: d.label }))} />
            {showCustomer && (
              <CheckList label={customerLabel} allLabel="All customers" value={draft.customer}
                onChange={(v) => patch({ customer: v })}
                options={customers.filter((c) => inDivisions(c, draft.division)).map((c) => ({ value: c.id, label: c.name }))} />
            )}
            {extra.map((e) => (e.multi
              ? <CheckList key={e.key} label={e.label} allLabel={e.allLabel} value={draft[e.key] ?? listOf(filters[e.key])} onChange={(v) => patch({ [e.key]: v })} options={e.options} />
              : (
                <div className="sheet-field" key={e.key}>
                  <label htmlFor={`pf-${e.key}`}>{e.label}</label>
                  <select id={`pf-${e.key}`} value={draft[e.key]} onChange={(ev) => patch({ [e.key]: ev.target.value })}>
                    {e.options.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
                  </select>
                </div>
              )))}
          </>
        )}
      </PhoneFilters>
      {notes.length > 0 && <p className="m-note m-filter-note" role="note">{[...new Set(notes)].join(" ")}</p>}
    </div>
  );
}

/** Tiny decorative line of a card's last months, with an accessible text equivalent. */
export function Sparkline({ values = [], color = "#2451f6", label }) {
  if (values.length < 2) return null;
  const max = Math.max(...values), min = Math.min(...values);
  const span = max - min || 1;
  const pts = values.map((v, i) => `${(i / (values.length - 1)) * 48},${18 - ((v - min) / span) * 16 + 1}`).join(" ");
  return (
    <svg className="m-spark" viewBox="0 0 48 20" width="48" height="20" role="img" aria-label={label}>
      <polyline points={pts} fill="none" stroke={color} strokeWidth="1.5" strokeLinejoin="round" strokeLinecap="round" />
    </svg>
  );
}

/** Up/down change line: arrow and colour by sign. `goodWhenUp` false turns a rise red (delays). */
export function Change({ value, suffix = "%", against, goodWhenUp = true, text }) {
  if (value == null && !text) return null;
  const up = Number(value) >= 0;
  const good = goodWhenUp ? up : !up;
  return (
    <div className="m-change">
      {value != null && (
        <span className={`m-delta ${good ? "is-good" : "is-bad"}`}>
          <Icon name={up ? "arrow-up" : "arrow-down"} size={14} /> {Math.abs(Number(value)).toFixed(1)}{suffix}
        </span>
      )}
      {text && <span className="m-delta is-good">{text}</span>}
      {against && <span className="m-against">{against}</span>}
    </div>
  );
}

export function KpiCard({ icon, tone = "blue", label, value, children, spark, accent = false }) {
  return (
    <div className={`m-kpi${accent ? " has-accent" : ""}`}>
      <div className="m-kpi-row">
        <div className={`m-kpi-icon tone-${tone}`}><Icon name={icon} size={20} /></div>
        <div className="m-kpi-body">
          <div className="m-kpi-label">{label}</div>
          <div className="m-kpi-value">{value}</div>
          {children}
        </div>
      </div>
      {spark}
    </div>
  );
}

export function Card({ icon, title, subtitle, action, className = "", children, id }) {
  return (
    <section className={`m-card ${className}`} aria-labelledby={id}>
      <div className="m-card-head">
        {icon && <div className="m-card-icon"><Icon name={icon} size={18} /></div>}
        <div className="m-card-titles">
          <h2 id={id}>{title}</h2>
          {subtitle && <p>{subtitle}</p>}
        </div>
        {action && <div className="m-card-action">{action}</div>}
      </div>
      {children}
    </section>
  );
}

export function Pill({ tone = "slate", children }) {
  return <span className={`m-pill tone-${tone}`}>{children}</span>;
}

/** A side panel with a focus trap; Escape and the close button call onClose. */
export function Drawer({ title, onClose, children, wide = false }) {
  const ref = useRef(null);
  useFocusTrap(ref, true, onClose);
  useEffect(() => { ref.current?.querySelector("button")?.focus(); }, []);
  return (
    <>
      <div className="m-scrim" onClick={onClose} aria-hidden="true" />
      <aside ref={ref} className={`m-drawer${wide ? " is-wide" : ""}`} role="dialog" aria-modal="true" aria-label={title}>
        <div className="m-drawer-head">
          <h2>{title}</h2>
          <button type="button" className="m-icon-btn" onClick={onClose} aria-label="Close"><Icon name="x" size={20} /></button>
        </div>
        <div className="m-drawer-body">{children}</div>
      </aside>
    </>
  );
}

export function PageState({ loading, error, onRetry, children }) {
  if (error) return <div className="m-state" role="alert">Could not load this page. <button type="button" className="m-link" onClick={onRetry}>Try again</button></div>;
  if (loading) return <div className="m-state" aria-live="polite">Loading…</div>;
  return children;
}

/** A reason count: whole, or one decimal when a line with several reasons is split across them (client, 3 Dec 2026). */
export const reasonCount = (n) => (Number.isInteger(Math.round(n * 10) / 10) ? String(Math.round(n)) : (Math.round(n * 10) / 10).toFixed(1));
/** "in 6 lines" when some lines also have other reasons, so the count is not the number of lines mentioning it. */
export const reasonLines = (d) => (d.lines != null && Math.abs(d.lines - d.count) > 0.01 ? `in ${d.lines} line${d.lines === 1 ? "" : "s"}` : "");
