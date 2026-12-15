import "./tableFilters.css";
import { Fragment, useEffect, useId, useMemo, useRef, useState } from "react";
import { api } from "../api/client.js";
import { FilterPopover } from "../employee/components/FilterPopover.jsx";
import { downloadBlob } from "../planning/planningApi.js";
import { weekRange, weekStartMs, weeksInYear } from "../planning/weeks.js";
import Icon from "./icons.jsx";

// Filters, sorting and the Columns menu of every table on the management and employee screens (client, 3 Dec 2026:
// "same like Excel", so planners move over from their sheets quickly). Every column:
//   - sorts on a click of its heading (again to reverse);
//   - has the same filter: a list of every value in the column, with a search box, "Select all" and (Blanks), as in
//     Excel. All values are ticked to begin with; untick to hide rows. The list shows the values left by the other filters.
// "Clear all filters" clears every column at once. "Columns" hides or shows columns (the hidden ones are not drawn at
// all, so it works in every browser) and Reset brings them and their widths back; this is kept per table in this browser.
//
// A column: { id, label, num?, get?(row) -> value (sorting and the default text), text?(row) -> the words shown in the
//   filter list (default: the value), sortGet?(row), cell?(row) -> what the table cell shows (default: the text),
//   className?, rowHeader? (a <th scope="row">), filter?: false, sort?: false, export?: false, exportGet?(row) }.
// Date, week and month columns (client, 3 Dec 2026) keep the calendar filter instead of the value list: `calendar` is
// calDate(row -> ISO date), calMonth(row -> "YYYY-MM") or calWeek(row -> { year, week }); the filter is "YYYY", "YYYY-MM",
// "YYYY-Www" (a week) or "none" (no date / not planned), the same on the management and employee screens.
// Filtering and sorting run in the browser: every table holds all its rows (a few thousand at most).

const LAYOUT_KEY = (id) => `m-table-layout:${id}`;
function readLayout(id) {
  if (!id) return { widths: {}, hidden: [] };
  try {
    const v = JSON.parse(window.localStorage.getItem(LAYOUT_KEY(id)) || "null");
    return { widths: v?.widths && typeof v.widths === "object" ? v.widths : {}, hidden: Array.isArray(v?.hidden) ? v.hidden : [] };
  } catch { return { widths: {}, hidden: [] }; }
}
function writeLayout(id, layout) {
  if (!id) return;
  try { window.localStorage.setItem(LAYOUT_KEY(id), JSON.stringify(layout)); } catch { /* private mode: not kept */ }
}

export const BLANK = "(Blanks)";
const valueOf = (c, r) => (c.get ? c.get(r) : r[c.id]);
/** The words of a cell in the filter list and the Excel export of what is shown. */
export const textOf = (c, r) => {
  const v = c.text ? c.text(r) : valueOf(c, r);
  return v == null || v === "" ? "" : String(v);
};
const sortKey = (c, r) => { const v = c.sortGet ? c.sortGet(r) : valueOf(c, r); return v == null ? "" : v; };
const compare = (x, y) => (typeof x === "number" && typeof y === "number" ? x - y : String(x).localeCompare(String(y), "en", { numeric: true }));
const filterable = (c) => c.filter !== false;
// A filter is the list of ticked values (no entry: every value is ticked, no filter), or a calendar choice (a string).
const isActive = (v) => Array.isArray(v) || (typeof v === "string" && v !== "");
/** The values a row offers in a column's list: one, or several for a column with `values(row)` (e.g. delay reasons). */
const listValues = (c, r) => { if (!c.values) return [textOf(c, r)]; const xs = c.values(r) ?? []; return xs.length ? xs.map(String) : [""]; };
const keep = (c, v, r) => {
  if (!c.calendar) return listValues(c, r).some((x) => v.includes(x));
  const w = c.calendar.when(r);
  if (v === "none") return w == null;
  if (w == null) return false;
  return v.includes("-W") ? w.week === v : v.length === 7 ? w.month === v : w.year === v;
};

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const pad2 = (n) => String(n).padStart(2, "0");
/** The month (YYYY-MM) of an ISO week: the month of its Thursday, the rule the server uses for Planned Month. */
const weekMonth = (year, week) => { const d = new Date(weekStartMs(year, week) + 3 * 86_400_000); return `${d.getUTCFullYear()}-${pad2(d.getUTCMonth() + 1)}`; };
/** A date column: `get(row)` gives an ISO date (or a timestamp). */
export const calDate = (get, blank) => ({ kind: "date", blank, when: (r) => { const v = get(r); return v ? { year: v.slice(0, 4), month: v.slice(0, 7) } : null; } });
/** A month column: `get(row)` gives "YYYY-MM", or nothing for a line that is not planned. */
export const calMonth = (get, blank = "Not planned") => ({ kind: "month", blank, when: (r) => { const v = get(r); return v ? { year: v.slice(0, 4), month: v.slice(0, 7) } : null; } });
/** A week column: `get(row)` gives { year (ISO week-year), week }, or nothing for a line that is not planned. */
export const calWeek = (get, blank = "Not planned") => ({
  kind: "week", blank,
  when: (r) => { const x = get(r); return x && x.year && x.week ? { year: String(x.year), week: `${x.year}-W${x.week}`, month: weekMonth(Number(x.year), Number(x.week)) } : null; },
});
/** Hover text of a week in a filter list: "W50 2026: 7 Dec — 13 Dec 2026" (ISO week, Monday to Sunday). */
export const weekHint = (year, week) => {
  const y = Number(year), w = Number(week);
  if (!y || !w) return "";
  const end = new Date(weekStartMs(y, w) + 6 * 86_400_000).getUTCFullYear();
  return `W${w} ${y}: ${weekRange(y, w)} ${end}`;
};
/** The same for the week holding an ISO date (e.g. a customer delivery week). */
export const dateWeekHint = (iso) => {
  if (!iso) return "";
  const d = new Date(`${iso.slice(0, 10)}T00:00:00Z`);
  const thu = new Date(d.getTime() + (3 - ((d.getUTCDay() + 6) % 7)) * 86_400_000);  // the Thursday of its ISO week
  const y = thu.getUTCFullYear();
  const w = Math.floor((thu - Date.UTC(y, 0, 1)) / (7 * 86_400_000)) + 1;
  return weekHint(y, w);
};

/** Words of a calendar filter: "2026", "Dec 2026", "W50 2026" or "Not planned". */
export function calendarText(c, v) {
  if (!v) return "";
  if (v === "none") return c.calendar.blank ?? "(Blanks)";
  const wk = /^(\d{4})-W(\d{1,2})$/.exec(v);
  if (wk) return `W${Number(wk[2])} ${wk[1]}`;
  return v.length === 7 ? `${MONTHS[Number(v.slice(5)) - 1]} ${v.slice(0, 4)}` : v;
}

/** Filtered and sorted rows of a table, with the state the heading controls need. */
export function useTableFilters(rows, columns, initialSort = { column: null, dir: "asc" }, valueKey, opts = {}) {
  const [filters, setFilters] = useState({});
  const [layout, setLayout] = useState(() => readLayout(opts.id));
  useEffect(() => { writeLayout(opts.id, layout); }, [opts.id, layout]);
  const [sort, setSort] = useState(initialSort);
  const byId = useMemo(() => Object.fromEntries(columns.map((c) => [c.id, c])), [columns]);
  const active = Object.entries(filters).filter(([id, v]) => byId[id] && isActive(v));
  const fkey = JSON.stringify(active);
  const shown = useMemo(() => {
    const out = rows.filter((r) => active.every(([id, v]) => keep(byId[id], v, r)));
    const c = byId[sort.column];
    if (!c) return out;
    out.sort((a, b) => { const cmp = compare(sortKey(c, a), sortKey(c, b)); return sort.dir === "asc" ? cmp : -cmp; });
    return out;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rows, fkey, sort, byId]);
  const sortBy = (id) => setSort((s) => (s.column === id ? { column: id, dir: s.dir === "asc" ? "desc" : "asc" }
    : { column: id, dir: id === valueKey ? "desc" : "asc" }));
  const hidden = new Set(layout.hidden.filter((id) => byId[id]));
  /** The rows the other columns' filters leave: the values offered in this column's list (as in Excel). */
  const rowsExcept = (id) => rows.filter((r) => active.every(([k, v]) => k === id || keep(byId[k], v, r)));
  return {
    rows: shown, total: rows.length, sort, sortBy, setSort, filters, columns, all: rows, rowsExcept,
    widths: layout.widths, hidden, visibleColumns: columns.filter((c) => !hidden.has(c.id)),
    // at least 64 px: room for the sort and filter buttons even when the name no longer shows (client, 3 Dec 2026)
    setWidth: (id, w) => setLayout((l) => ({ ...l, widths: { ...l.widths, [id]: Math.max(64, Math.min(800, Math.round(w))) } })),
    toggleHidden: (id) => setLayout((l) => ({ ...l, hidden: l.hidden.includes(id) ? l.hidden.filter((x) => x !== id) : [...l.hidden, id] })),
    resetLayout: () => setLayout({ widths: {}, hidden: [] }),
    activeCount: active.length, isFiltered: (id) => Boolean(byId[id]) && isActive(filters[id]),
    setFilter: (id, v) => setFilters((f) => { const n = { ...f }; if (v == null) delete n[id]; else n[id] = v; return n; }),
    clear: () => setFilters({}),
  };
}

/** The values of a column (words and how many rows have each), in the column's own order. */
function valuesOf(column, rows) {
  const m = new Map();
  for (const r of rows) {
    for (const k of listValues(column, r)) {
      const e = m.get(k);
      if (e) e.n += 1; else m.set(k, { n: 1, order: column.values ? k : sortKey(column, r), row: r });
    }
  }
  return [...m.entries()].sort(([ka, a], [kb, b]) => (ka === "" ? 1 : kb === "" ? -1 : compare(a.order, b.order) || compare(ka, kb)));
}

/** Excel's filter list: search, (Select all), every value with its count, (Blanks) last. */
function SetFilter({ column, t, onDone }) {
  const [q, setQ] = useState("");
  const before = useRef(undefined);  // the ticks from before a search, brought back when the search is cleared
  const values = useMemo(() => valuesOf(column, t.rowsExcept(column.id)), [t.all, t.filters, column]); // eslint-disable-line react-hooks/exhaustive-deps
  const all = values.map(([k]) => k);
  const chosen = t.filters[column.id];  // undefined: every value is ticked
  const ticked = (k) => !chosen || chosen.includes(k);
  const needle = q.trim().toLowerCase();
  const visible = needle ? values.filter(([k]) => (k || BLANK).toLowerCase().includes(needle)) : values;
  const keys = visible.map(([k]) => k);
  // Ticking every value is the same as no filter
  const set = (list) => t.setFilter(column.id, all.every((k) => list.includes(k)) ? undefined : list);
  const toggle = (k) => {
    const cur = chosen ?? all;
    set(cur.includes(k) ? cur.filter((x) => x !== k) : [...cur, k]);
  };
  // Like Excel: typing ticks exactly the values that match; clearing the search brings back the earlier ticks
  const search = (text) => {
    setQ(text);
    const n = text.trim().toLowerCase();
    if (!n) {
      if (before.current !== undefined) t.setFilter(column.id, before.current ?? undefined);
      before.current = undefined;
      return;
    }
    if (before.current === undefined) before.current = chosen ?? null;
    t.setFilter(column.id, values.filter(([k]) => (k || BLANK).toLowerCase().includes(n)).map(([k]) => k));
  };
  const every = keys.length > 0 && keys.every(ticked);
  const selectAll = () => {
    const cur = chosen ?? all;
    set(every ? cur.filter((k) => !keys.includes(k)) : [...new Set([...cur, ...keys])]);
  };
  return (
    <>
      <input type="search" className="m-colpop-search" placeholder="Search" aria-label={`Search ${column.label}`}
        value={q} onChange={(e) => search(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") onDone(); }} autoFocus />
      <ul className="m-colpop-list" role="group" aria-label={typeof column.label === "string" ? column.label : column.id}>
        {visible.length > 0 && (
          <li className="m-colpop-all"><label><input type="checkbox" checked={every} onChange={selectAll} />
            <span>{needle ? "(Select all search results)" : "(Select all)"}</span></label></li>
        )}
        {visible.map(([k, { n, row }]) => {
          // a week column says which dates the week covers on hover (client, 3 Dec 2026)
          const tip = (k && column.hint?.(row)) || k || BLANK;
          return (
            <li key={k || BLANK}><label title={tip}><input type="checkbox" checked={ticked(k)} onChange={() => toggle(k)} />
              <span>{k || BLANK}</span><small>{n}</small></label></li>
          );
        })}
        {!visible.length && <li className="m-colpop-none">No match</li>}
      </ul>
      <div className="m-colpop-foot">
        <button type="button" className="m-link" onClick={() => { before.current = undefined; setQ(""); t.setFilter(column.id, undefined); }}>
          Clear filter
        </button>
        <button type="button" className="m-colpop-done" onClick={onDone}>Done</button>
      </div>
    </>
  );
}

/** The calendar filter of a date, week or month column: a year, then a month (and, for a week column, one week of it). */
function CalendarFilter({ column, t, onDone }) {
  const c = column.calendar;
  const value = t.filters[column.id] ?? "";
  const wk = /^(\d{4})-W(\d{1,2})$/.exec(value);
  const now = new Date().getFullYear();
  const [year, setYear] = useState(() => Number(wk?.[1] ?? (value && value !== "none" ? value.slice(0, 4) : now)));
  const [month, setMonth] = useState(() => (wk ? Number(weekMonth(Number(wk[1]), Number(wk[2])).slice(5)) : value.length === 7 ? Number(value.slice(5)) : 0));
  const years = useMemo(() => {
    const ys = new Set([now - 1, now, now + 1, year]);
    for (const r of t.all) { const w = c.when(r); if (w) ys.add(Number(w.year)); }
    return [...ys].sort();
  }, [t.all, c, now, year]);
  const set = (v) => t.setFilter(column.id, v || undefined);
  const ym = (m) => `${year}-${pad2(m)}`;
  const pickMonth = (m) => {
    setMonth(m);
    set(ym(m));
    if (c.kind !== "week") onDone();  // a week column stays open so a week can be picked next
  };
  // ISO weeks whose Thursday falls in the chosen month (at the year's edges the week-year can differ by one)
  const weeks = [];
  if (c.kind === "week" && month) {
    for (const y of [year - 1, year, year + 1]) for (let w = 1; w <= weeksInYear(y); w += 1) if (weekMonth(y, w) === ym(month)) weeks.push({ y, w });
  }
  return (
    <>
      <label className="m-colpop-year"><span>Year</span>
        <select aria-label="Year" value={year} onChange={(e) => { setYear(Number(e.target.value)); setMonth(0); }}>
          {years.map((y) => <option key={y} value={y}>{y}</option>)}
        </select>
      </label>
      <div className="m-colpop-months">
        <button type="button" className={value === String(year) ? "is-on" : ""} onClick={() => { setMonth(0); set(String(year)); onDone(); }}>All of {year}</button>
        {MONTHS.map((name, i) => (
          <button type="button" key={name} className={month === i + 1 && value && value !== "none" ? "is-on" : ""} aria-pressed={month === i + 1 && value.length === 7}
            onClick={() => pickMonth(i + 1)}>{name}</button>
        ))}
      </div>
      {weeks.length > 0 && (
        <div className="m-colpop-weeks" role="group" aria-label={`Weeks of ${MONTHS[month - 1]} ${year}`}>
          <button type="button" className={value === ym(month) ? "is-on" : ""} onClick={() => { set(ym(month)); onDone(); }}><b>All weeks</b><span>whole month</span></button>
          {weeks.map(({ y, w }) => {
            const v = `${y}-W${w}`;
            return (
              <button type="button" key={v} className={value === v ? "is-on" : ""} aria-pressed={value === v} onClick={() => { set(v); onDone(); }}>
                <b>W{w}</b><span>{weekRange(y, w)}</span>
              </button>
            );
          })}
        </div>
      )}
      <div className="m-colpop-foot">
        {c.blank ? <button type="button" className={`m-colpop-blank${value === "none" ? " is-on" : ""}`} aria-pressed={value === "none"} onClick={() => { set("none"); onDone(); }}>{c.blank}</button> : <span />}
        <button type="button" className="m-link" onClick={() => { setMonth(0); set(""); onDone(); }}>Clear filter</button>
      </div>
    </>
  );
}

function ColumnFilter({ column, t }) {
  const [open, setOpen] = useState(false);
  const anchor = useRef(null);
  const on = t.isFiltered(column.id);
  const name = typeof column.label === "string" ? column.label : column.id;
  return (
    <span className="m-colfilter" ref={anchor}>
      <button type="button" className={`m-colfilter-btn${on ? " is-on" : ""}`} aria-label={`Filter ${name}${on ? " (filtered)" : ""}`}
        aria-expanded={open} aria-haspopup="dialog" onClick={() => setOpen((o) => !o)}>
        <Icon name={column.calendar ? "calendar-days" : "funnel"} size={11} />
      </button>
      {open && (
        <FilterPopover anchor={anchor} onClose={() => setOpen(false)} className="m-colpop" label={`Filter ${name}`}>
          {column.calendar
            ? <CalendarFilter column={column} t={t} onDone={() => setOpen(false)} />
            : <SetFilter column={column} t={t} onDone={() => setOpen(false)} />}
        </FilterPopover>
      )}
    </span>
  );
}

/** Drag (or ←/→) the right edge of a heading to change the column's width. */
export function ResizeHandle({ column, t, base }) {
  const start = useRef(null);
  // `base`: the column's current width when the table knows it (employee grid), else measured from the heading
  const widthOf = (el) => t.widths[column.id] ?? base ?? el.closest("th").getBoundingClientRect().width;
  const onPointerDown = (e) => {
    e.preventDefault();
    const el = e.currentTarget;
    start.current = { x: e.clientX, w: widthOf(el) };
    el.setPointerCapture?.(e.pointerId);
  };
  const onPointerMove = (e) => { if (start.current) t.setWidth(column.id, start.current.w + e.clientX - start.current.x); };
  const onPointerUp = () => { start.current = null; };
  const onKeyDown = (e) => {
    if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
    e.preventDefault();
    t.setWidth(column.id, widthOf(e.currentTarget) + (e.key === "ArrowRight" ? 16 : -16));
  };
  return (
    <span role="separator" aria-orientation="vertical" aria-label={`Resize ${typeof column.label === "string" ? column.label : column.id}`} tabIndex={0}
      aria-valuenow={t.widths[column.id] ? Math.round(t.widths[column.id]) : undefined} className="m-col-resize"
      onPointerDown={onPointerDown} onPointerMove={onPointerMove} onPointerUp={onPointerUp} onPointerCancel={onPointerUp}
      onKeyDown={onKeyDown} onClick={(e) => e.stopPropagation()} />
  );
}

/** Widths set by the user: fixed for the heading and every body cell of that column (cells cut long text with …). */
function widthRules(scope, columns, widths) {
  return columns.map((c, i) => {
    const w = widths?.[c.id];
    if (!w) return "";
    const nth = `:nth-child(${i + 1})`;
    return `thead[data-mt="${scope}"] > tr > th${nth}, table:has(> thead[data-mt="${scope}"]) > tbody > tr > *${nth}`
      + ` { width: ${w}px; min-width: ${w}px; max-width: ${w}px; overflow: hidden; text-overflow: ellipsis; }`;
  }).join("\n");
}

/** A heading's sort button and filter funnel; used by FilterHead and by the employee grid. */
export function HeadControls({ t, column: c, sortClass = "m-sort" }) {
  const dir = t.sort.column === c.id ? (t.sort.dir === "asc" ? "ascending" : "descending") : "none";
  return (
    <span className="m-th">
      {c.sort !== false
        ? (
          <button type="button" className={sortClass} onClick={() => t.sortBy(c.id)} title="Click to sort; click again to reverse">
            <span className="m-sort-label" title={typeof c.label === "string" ? c.label : undefined}>{c.label}</span>
            <Icon name={dir === "ascending" ? "arrow-up" : dir === "descending" ? "arrow-down" : "chevrons-up-down"} size={12} />
          </button>
        )
        : <span className="m-sort-label">{c.label}</span>}
      {filterable(c) && <ColumnFilter column={c} t={t} />}
    </span>
  );
}
export const ariaSort = (t, c) => (c.sort === false ? undefined
  : t.sort.column === c.id ? (t.sort.dir === "asc" ? "ascending" : "descending") : "none");

/** The heading row: every column sorts and filters; every column can be resized; hidden columns are not drawn. */
export function FilterHead({ t }) {
  const scope = useId().replace(/:/g, "");
  const columns = t.visibleColumns;
  const css = widthRules(scope, columns, t.widths);
  return (
    <thead data-mt={scope}>
      <tr>
        {columns.map((c, i) => (
          <th key={c.id} scope="col" className={`${c.num ? "num" : ""}${t.isFiltered(c.id) ? " is-filtered" : ""}`} aria-sort={ariaSort(t, c)}>
            {i === 0 && css && <style>{css}</style>}
            <HeadControls t={t} column={c} />
            {t.setWidth && <ResizeHandle column={c} t={t} />}
          </th>
        ))}
      </tr>
    </thead>
  );
}

/** One cell of a row, as its column draws it. */
export function Cell({ column: c, row }) {
  const body = c.cell ? c.cell(row) : textOf(c, row);
  const cls = [c.num ? "num" : "", typeof c.className === "function" ? c.className(row) : c.className ?? ""].filter(Boolean).join(" ") || undefined;
  return c.rowHeader ? <th scope="row" className={cls}>{body}</th> : <td className={cls}>{body}</td>;
}

/** The body: the rows in view (`limit` draws the first n), only the visible columns, and a line when nothing matches. */
export function FilterBody({ t, rowKey, rowClass, empty, limit, children }) {
  const cols = t.visibleColumns;
  const rows = limit ? t.rows.slice(0, limit) : t.rows;
  return (
    <tbody>
      {rows.map((r) => (
        <tr key={rowKey(r)} className={rowClass?.(r) || undefined}>
          {cols.map((c) => <Cell key={c.id} column={c} row={r} />)}
        </tr>
      ))}
      {!t.rows.length && empty && <tr><td colSpan={cols.length} className="m-empty">{t.activeCount ? "No rows match the filters." : empty}</td></tr>}
      {children}
    </tbody>
  );
}

/** A totals row: `label` spans the visible columns up to the first that has a value in `values` ({ columnId: node }). */
export function FilterFoot({ t, label = "Total", values = {}, className }) {
  const cols = t.visibleColumns;
  let first = cols.findIndex((c) => values[c.id] !== undefined);
  if (first < 1) first = Math.min(1, cols.length);
  return (
    <tfoot>
      <tr className={className}>
        <th scope="row" colSpan={first}>{label}</th>
        {cols.slice(first).map((c) => <td key={c.id} className={c.num ? "num" : undefined}>{values[c.id] ?? ""}</td>)}
      </tr>
    </tfoot>
  );
}

/** "Columns": show or hide each column; Reset brings back every column and its default width. */
export function ColumnsMenu({ t }) {
  const [open, setOpen] = useState(false);
  const anchor = useRef(null);
  if (!t.toggleHidden) return null;
  const n = t.hidden.size;
  return (
    <span className="m-colmenu" ref={anchor}>
      <button type="button" className="m-colmenu-btn" aria-haspopup="dialog" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
        <Icon name="columns" size={14} /> Columns{n ? ` (${n} hidden)` : ""}
      </button>
      {open && (
        <FilterPopover anchor={anchor} onClose={() => setOpen(false)} className="m-colpop" label="Show or hide columns">
          <ul className="m-colpop-list" role="group" aria-label="Columns">
            {t.columns.map((c) => (
              <li key={c.id}><label><input type="checkbox" checked={!t.hidden.has(c.id)} onChange={() => t.toggleHidden(c.id)}
                disabled={!t.hidden.has(c.id) && t.columns.length - n <= 1} /><span>{typeof c.label === "string" ? c.label : c.id}</span></label></li>
            ))}
          </ul>
          <div className="m-colpop-foot">
            <button type="button" className="m-link" onClick={t.resetLayout}>Reset</button>
            <button type="button" className="m-colpop-done" onClick={() => setOpen(false)}>Done</button>
          </div>
        </FilterPopover>
      )}
    </span>
  );
}

/** "42 of 368 lines" while a filter is on, and "Clear all filters" (always there, greyed out when nothing is filtered). */
export function FilterStatus({ t, noun = "lines" }) {
  return (
    <span className="m-filter-status">
      {t.activeCount > 0 && <span role="status">{t.rows.length} of {t.total} {noun}</span>}
      <button type="button" className="m-link m-clear-filters" onClick={t.clear} disabled={!t.activeCount}>
        <Icon name="funnel" size={12} /> Clear all filters{t.activeCount ? ` (${t.activeCount})` : ""}
      </button>
    </span>
  );
}

/** "Excel" for one table: the rows and columns as shown (client, 3 Dec 2026: every management table has its own). */
export function TableExport({ t, title }) {
  const [busy, setBusy] = useState(false);
  const run = async () => { setBusy(true); try { await exportShown(title, t); } finally { setBusy(false); } };
  return (
    <button type="button" className="m-refresh-btn is-export" onClick={run} disabled={busy || !t.rows.length} aria-label={`Export ${title} to Excel`}>
      <Icon name="download" size={15} /><span>{busy ? "Exporting…" : "Excel"}</span>
    </button>
  );
}

/** The same tools above every table: the filter count with Clear all filters, then Columns. */
export function TableTools({ t, noun }) {
  return <Fragment><FilterStatus t={t} noun={noun} /><ColumnsMenu t={t} /></Fragment>;
}

/** Excel of the table exactly as shown (filters, order and visible columns), built by the server from these rows. */
export async function exportShown(title, t) {
  const cols = t.visibleColumns.filter((c) => c.export !== false);
  const cell = (c, r) => { const v = c.exportGet ? c.exportGet(r) : valueOf(c, r); return v == null ? "" : typeof v === "object" ? textOf(c, r) : v; };
  const file = await api("/api/planning/table-xlsx", {
    method: "POST", as: "blob",
    body: { title, columns: cols.map((c) => (typeof c.label === "string" ? c.label : c.id)), rows: t.rows.map((r) => cols.map((c) => cell(c, r))) },
  });
  downloadBlob(file, `${title.replace(/[^\w -]/g, "").trim().replace(/\s+/g, "-").toLowerCase() || "table"}.xlsx`);
}
