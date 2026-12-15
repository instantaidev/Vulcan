import { createContext, useContext, useEffect, useRef, useState } from "react";

// On phones the order-line tables become a list of cards (change mobile-friendly-dashboards, D2). The page keeps one
// column definition for the table and the cards: `columns: [{ key, label, cell(row, index) }]`.

/** True inside a card: the editable cells draw their full-width, labelled phone variant. */
export const CardCtx = createContext(false);
export const useCardVariant = () => useContext(CardCtx);

function Card({ row, index, columns, titleKeys, keyKeys, title, rowKey }) {
  const [open, setOpen] = useState(false);
  const byKey = Object.fromEntries(columns.map((c) => [c.key, c]));
  const keys = keyKeys.map((k) => byKey[k]).filter(Boolean);
  const more = columns.filter((c) => !titleKeys.includes(c.key) && !keyKeys.includes(c.key));
  const id = `cl-more-${String(rowKey(row)).replace(/[^\w-]/g, "")}`;
  const t = title(row);
  return (
    <article className="cl-card" aria-label={t.aria ?? String(t.main)}>
      <div className="cl-title">
        <b>{t.main}</b>
        {t.sub && <span>{t.sub}</span>}
      </div>
      <dl className="cl-keys">
        {keys.map((c) => (
          <div key={c.key} className={`cl-field cl-field--${c.key}`}>
            <dt>{c.label}</dt>
            <dd>{c.cell(row, index)}</dd>
          </div>
        ))}
      </dl>
      {more.length > 0 && (
        <>
          <button type="button" className="cl-toggle" aria-expanded={open} aria-controls={id} onClick={() => setOpen((o) => !o)}>
            {open ? "Less" : "More"}
          </button>
          {open && (
            <dl className="cl-more" id={id}>
              {more.map((c) => (
                <div key={c.key} className={`cl-field cl-field--${c.key}`}>
                  <dt>{c.label}</dt>
                  <dd>{c.cell(row, index)}</dd>
                </div>
              ))}
            </dl>
          )}
        </>
      )}
    </article>
  );
}

/**
 * Props: `columns`, `rows`, `rowKey`; `title(row)` -> { main, sub }; `titleKeys` (columns shown in the title, left out of
 * More); `keyKeys` (always visible, in order); `totals`: { heading, items: [{ label, value }] } for the summary card above
 * the list; `sort`: { options: [{ value, label }], value, onChange }; `onNearEnd` (the next page) with `hasMore`; `auto` false loads it only from the "Load more" button (for a list that other blocks follow, so scrolling past it does not keep loading); `busy`; `empty`.
 */
export default function CardList({ label, columns, rows, rowKey, title, titleKeys = [], keyKeys = [], totals, sort, onNearEnd, hasMore = false, auto = true, busy = false, empty = "No rows match these filters." }) {
  const end = useRef(null);
  const latest = useRef(onNearEnd);
  latest.current = onNearEnd;
  useEffect(() => {
    if (!auto || !hasMore || typeof IntersectionObserver === "undefined" || !end.current) return undefined;
    const io = new IntersectionObserver((entries) => { if (entries.some((e) => e.isIntersecting)) latest.current?.(); }, { rootMargin: "400px" });
    io.observe(end.current);
    return () => io.disconnect();
  }, [auto, hasMore, rows.length]);
  return (
    <CardCtx.Provider value>
      <div className="cl" role="region" aria-label={`${label} cards`} aria-busy={busy || undefined}>
        {totals && (
          <div className="cl-totals" aria-label={`${label} totals`}>
            <b>{totals.heading}</b>
            <dl>{totals.items.map((i) => <div key={i.label}><dt>{i.label}</dt><dd>{i.value}</dd></div>)}</dl>
          </div>
        )}
        {sort && (
          <label className="cl-sort">
            <span>Sort</span>
            <select aria-label="Sort" value={sort.value} onChange={(e) => sort.onChange(e.target.value)}>
              {sort.options.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
            </select>
          </label>
        )}
        {rows.map((r, i) => <Card key={rowKey(r)} row={r} index={i} columns={columns} titleKeys={titleKeys} keyKeys={keyKeys} title={title} rowKey={rowKey} />)}
        {rows.length === 0 && !busy && <p className="cl-empty">{empty}</p>}
        <div ref={end} className="cl-end" aria-hidden="true" />
        {hasMore && <button type="button" className="cl-more-btn" onClick={() => onNearEnd?.()} disabled={busy}>{busy ? "Loading…" : "Load more"}</button>}
      </div>
    </CardCtx.Provider>
  );
}
