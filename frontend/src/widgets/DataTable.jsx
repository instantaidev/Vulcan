import { useMemo, useState } from "react";
import { useAgentWidget } from "../agent/AgentRegistry.jsx";
import { MAX_ROWS, ROW_OPTIONS } from "../hooks/useViewParams.js";

const compare = (a, b) => (a == null ? 1 : b == null ? -1 : a < b ? -1 : a > b ? 1 : 0);

/**
 * mode "server": `rows` are already sorted/limited by the backend; `total` is the match count.
 * mode "local":  `rows` is the full set; the table sorts and slices it itself.
 */
export default function DataTable({ id, title, columns, rows, rowKey, mode = "local", total, poolLimited,
                                    loading = false, error = "", rowLimit, onRowsChange, sort, onSort, onOpen }) {
  const [highlighted, setHighlighted] = useState(null);

  const visible = useMemo(() => {
    if (mode === "server") return rows;
    const sorted = sort ? [...rows].sort((a, b) => compare(a[sort.column], b[sort.column]) * (sort.direction === "desc" ? -1 : 1)) : rows;
    return sorted.slice(0, rowLimit);
  }, [mode, rows, sort, rowLimit]);

  const totalRows = total ?? rows.length;
  const colKeys = columns.map((c) => c.key);
  const rowOptions = ROW_OPTIONS.includes(rowLimit) ? ROW_OPTIONS : [...ROW_OPTIONS, rowLimit].sort((a, b) => a - b);

  const rowTarget = (a) => `tr[data-row-key="${CSS.escape(String(a.key))}"]`;
  const hasRow = (key) => visible.some((r) => String(r[rowKey]) === String(key));

  const actions = {
    setRows: {
      description: "Change how many rows the table shows",
      validate: (a) => (Number.isInteger(a.rows) && a.rows >= 1 && a.rows <= MAX_ROWS ? null : `rows must be a whole number from 1 to ${MAX_ROWS}`),
      target: () => 'select[data-role="rows"]',
      run: (a) => onRowsChange(a.rows),
    },
    sort: {
      description: "Sort the table by a column",
      validate: (a) => (!colKeys.includes(a.column) ? `Unknown column '${a.column}'. Columns: ${colKeys.join(", ")}`
        : !["asc", "desc"].includes(a.direction) ? "direction must be 'asc' or 'desc'" : null),
      target: (a) => `th[data-col="${a.column}"]`,
      run: (a) => onSort(a.column, a.direction),
    },
    highlightRow: {
      description: "Highlight one visible row by its key",
      validate: (a) => (hasRow(a.key) ? null : `Row '${a.key}' is not visible. Visible keys: ${visible.slice(0, 10).map((r) => r[rowKey]).join(", ")}`),
      target: rowTarget,
      run: (a) => setHighlighted(String(a.key)),
    },
  };
  if (onOpen) {
    actions.openRecord = {
      description: "Open the detail drawer for a visible row",
      validate: (a) => (hasRow(a.key) ? null : `Row '${a.key}' is not visible. Visible keys: ${visible.slice(0, 10).map((r) => r[rowKey]).join(", ")}`),
      target: rowTarget,
      run: (a) => onOpen(String(a.key)),
    };
  }

  const agent = useAgentWidget({
    id, kind: "table", description: `Table: ${title}`, actions,
    getState: () => ({
      title, columns: colKeys, rowLimit, visibleRows: visible.length, totalRows, sort, loading, error: error || undefined,
      highlighted, firstRows: visible.slice(0, 5),
    }),
  });

  const nextDirection = (col) => (sort?.column === col && sort.direction === "asc" ? "desc" : "asc");

  return (
    <section className="card" {...agent}>
      <div className="card-head">
        <h2>{title}</h2>
        <label className="rows-select">
          Rows
          <select data-role="rows" value={rowLimit} onChange={(e) => onRowsChange(Number(e.target.value))}>
            {rowOptions.map((n) => <option key={n} value={n}>{n}</option>)}
          </select>
        </label>
      </div>
      {error && <div className="error">{error}</div>}
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              {columns.map((c) => (
                <th key={c.key} data-col={c.key} className={`sortable ${c.num ? "num" : ""}`} onClick={() => onSort(c.key, nextDirection(c.key))}>
                  {c.label}{sort?.column === c.key ? (sort.direction === "asc" ? " ▲" : " ▼") : ""}
                </th>
              ))}
            </tr>
          </thead>
          <tbody className={loading ? "loading" : ""}>
            {visible.map((r) => (
              <tr key={r[rowKey]} data-row-key={r[rowKey]} className={`${highlighted === String(r[rowKey]) ? "row-hl" : ""} ${onOpen ? "clickable" : ""}`}
                  onClick={onOpen ? () => onOpen(String(r[rowKey])) : undefined}>
                {columns.map((c) => <td key={c.key} className={c.num ? "num" : ""}>{c.render ? c.render(r) : r[c.key]}</td>)}
              </tr>
            ))}
            {!visible.length && !loading && <tr><td colSpan={columns.length} className="empty">No rows</td></tr>}
          </tbody>
        </table>
      </div>
      <div className="table-foot">
        {loading ? "Loading…" : `Showing ${visible.length} of ${totalRows}${poolLimited ? "+" : ""}`}
      </div>
    </section>
  );
}
