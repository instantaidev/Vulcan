import { Cell, HeadControls, ResizeHandle, ariaSort } from "../../management/tableFilters.jsx";
export { FilterPopover } from "./FilterPopover.jsx";

// The Employee tables (Planning Week Update, Delay Order Details): a card-like grid with a heading row, scrolling rows and
// a totals row. Sorting, the Excel-like filters, Clear all filters and the Columns menu are the same as on every management
// table (management/tableFilters.jsx; client, 3 Dec 2026). Column widths are the design's (relative, so the grid scales).

/**
 * `t` is a useTableFilters state whose columns also carry { w (relative width), align, tint, first }. `totals` maps a
 * column id to its totals cell; "Total" spans the columns before the first one with a value. `limit` draws the first n
 * rows; onNearEnd() is called when the scroll nears the end (to draw more).
 */
export default function EmpGrid({ caption, t, rowKey, totals, onNearEnd, busy, empty, height, limit }) {
  // Client, 3 Dec 2026: every column has a width in pixels (the design's, made roomier) that the user can drag; the table
  // is as wide as its columns and scrolls sideways inside the card. Widths are kept per table in this browser.
  const columns = t.visibleColumns;
  const widthOf = (c) => t.widths?.[c.id] ?? Math.max(96, Math.round((c.w ?? 80) * 1.45));
  const total = columns.reduce((s, c) => s + widthOf(c), 0);
  const rows = limit ? t.rows.slice(0, limit) : t.rows;
  const onScroll = (e) => {
    const el = e.currentTarget;
    if (el.scrollTop + el.clientHeight >= el.scrollHeight - 80) onNearEnd?.();
  };
  const cls = (c) => [c.align === "right" ? "is-right" : "", c.align === "center" ? "is-center" : "", c.tint ? `is-${c.tint}` : "", c.first ? "is-first" : ""].filter(Boolean).join(" ");
  let span = totals ? columns.findIndex((c) => totals[c.id] !== undefined) : -1;
  if (span < 1) span = 1;
  return (
    <div className="e-grid-scroll" onScroll={onScroll} style={height ? { maxHeight: height } : undefined} aria-busy={busy || undefined}>
      <table className="e-grid e-grid--sized" style={{ width: total, minWidth: total }}>
        <caption className="sr-only">{caption}</caption>
        <colgroup>{columns.map((c) => <col key={c.id} style={{ width: widthOf(c) }} />)}</colgroup>
        <thead>
          <tr className="e-grid-heads">
            {columns.map((c) => (
              <th key={c.id} scope="col" className={[c.tint ? `is-${c.tint}` : "", t.isFiltered(c.id) ? "is-filtered" : ""].filter(Boolean).join(" ") || undefined}
                aria-sort={ariaSort(t, c)}>
                <HeadControls t={t} column={c} sortClass="m-sort e-sort-btn" />
                {t.setWidth && <ResizeHandle column={c} t={t} base={widthOf(c)} />}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={rowKey(r)} className="e-grid-row">
              {columns.map((c) => <Cell key={c.id} column={{ ...c, className: cls(c) || undefined }} row={r} />)}
            </tr>
          ))}
          {t.rows.length === 0 && !busy && (
            <tr><td className="e-grid-empty" colSpan={columns.length}>{t.activeCount ? "No rows match the filters." : empty ?? "No rows to show."}</td></tr>
          )}
          {busy && <tr><td className="e-grid-empty" colSpan={columns.length} aria-live="polite">Loading…</td></tr>}
        </tbody>
        {totals && (
          <tfoot>
            <tr className="e-grid-totals">
              <th scope="row" colSpan={span}>Total</th>
              {columns.slice(span).map((c) => <td key={c.id} className={c.align === "right" ? "is-right" : undefined}>{totals[c.id] ?? ""}</td>)}
            </tr>
          </tfoot>
        )}
      </table>
    </div>
  );
}
