import { useState } from "react";
import { useAgentWidget } from "../../agent/AgentRegistry.jsx";
import Icon from "../../shell/icons.jsx";

/**
 * The planning tables (design styling). columns: [{ key, label, render(row, index), align, sortable, className, width }].
 * Sorting is controlled by the page (`sort` = {key, dir}, `onSort`); selection is optional (`selectedKey`, `onSelect`).
 * Registers with the agent registry so the phase 2 assistant can sort and highlight rows.
 */
export default function PlanTable({ id, title, columns, rows, rowKey, sort, onSort, selectedKey, onSelect, rowClass, empty, caption, stickyHeader = true, dense = false }) {
  const [highlighted, setHighlighted] = useState(null);
  const keys = columns.map((c) => c.key);
  const key = (r) => String(typeof rowKey === "function" ? rowKey(r) : r[rowKey]);
  const hasRow = (k) => rows.some((r) => key(r) === String(k));

  const agent = useAgentWidget({
    id, kind: "table", description: `Table: ${title}`,
    getState: () => ({ title, columns: keys, visibleRows: rows.length, sort, highlighted, selected: selectedKey, firstRows: rows.slice(0, 5).map(key) }),
    actions: {
      ...(onSort ? { sort: {
        description: "Sort the table by a column",
        validate: (a) => (!columns.some((c) => c.key === a.column && c.sortable) ? `Cannot sort by '${a.column}'. Sortable: ${columns.filter((c) => c.sortable).map((c) => c.key).join(", ")}`
          : !["asc", "desc"].includes(a.direction) ? "direction must be 'asc' or 'desc'" : null),
        target: (a) => `th[data-col="${a.column}"] button`,
        run: (a) => onSort(a.column, a.direction),
      } } : {}),
      highlightRow: {
        description: "Highlight one visible row by its key",
        validate: (a) => (hasRow(a.key) ? null : `Row '${a.key}' is not visible.`),
        target: (a) => `tr[data-row-key="${CSS.escape(String(a.key))}"]`,
        run: (a) => setHighlighted(String(a.key)),
      },
    },
  });

  const onRowKey = (e, r) => {
    if (onSelect && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); onSelect(key(r)); }
  };

  return (
    <div className="ptable-wrap" {...agent}>
      <table className={`ptable${stickyHeader ? " is-sticky" : ""}${dense ? " ptable--dense" : ""}`} aria-label={title}>
        {caption && <caption className="sr-only">{caption}</caption>}
        <thead>
          <tr>
            {columns.map((c) => {
              const active = sort?.key === c.key;
              return (
                <th key={c.key} data-col={c.key} scope="col" className={`${c.align ? `pa-${c.align}` : ""} ${c.className || ""}`.trim()}
                  style={c.width ? { width: c.width } : undefined} aria-sort={active ? (sort.dir === "asc" ? "ascending" : "descending") : undefined}>
                  {c.sortable && onSort ? (
                    <button type="button" className="ptable-sort" onClick={() => onSort(c.key, active && sort.dir === "asc" ? "desc" : "asc")}>
                      {c.label}{active && <Icon name={sort.dir === "asc" ? "chevron-up" : "chevron-down"} size={12} />}
                    </button>
                  ) : c.label}
                </th>
              );
            })}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => {
            const k = key(r);
            const selected = selectedKey != null && String(selectedKey) === k;
            return (
              <tr key={k} data-row-key={k} className={`${rowClass?.(r) || ""}${selected ? " is-selected" : ""}${highlighted === k ? " is-highlighted" : ""}`.trim()}
                aria-selected={onSelect ? selected : undefined} tabIndex={onSelect ? 0 : undefined}
                onClick={onSelect ? () => onSelect(k) : undefined} onKeyDown={onSelect ? (e) => onRowKey(e, r) : undefined}>
                {columns.map((c) => (
                  <td key={c.key} className={`${c.align ? `pa-${c.align}` : ""} ${c.className || ""}`.trim()}>{c.render ? c.render(r, i) : r[c.key]}</td>
                ))}
              </tr>
            );
          })}
          {rows.length === 0 && <tr><td colSpan={columns.length} className="ptable-empty">{empty || "Nothing to show."}</td></tr>}
        </tbody>
      </table>
    </div>
  );
}
