import Icon from "../../shell/icons.jsx";

export const PAGE_SIZES = [25, 50, 100];

export default function Pager({ page, pageSize, total, onPage, onPageSize, label = "Rows per page" }) {
  const pages = Math.max(1, Math.ceil(total / pageSize));
  const from = total === 0 ? 0 : (page - 1) * pageSize + 1;
  const to = Math.min(total, page * pageSize);
  const shown = [];
  for (let p = Math.max(1, page - 2); p <= Math.min(pages, page + 2); p += 1) shown.push(p);
  return (
    <nav className="ppager" aria-label="Pagination">
      <label className="ppager-size">{label}
        <select value={pageSize} onChange={(e) => onPageSize(Number(e.target.value))}>
          {PAGE_SIZES.map((n) => <option key={n} value={n}>{n}</option>)}
        </select>
      </label>
      <span className="ppager-range" aria-live="polite">Showing {from}-{to} of {total}</span>
      <div className="ppager-pages">
        <button type="button" className="ppager-btn" onClick={() => onPage(page - 1)} disabled={page <= 1} aria-label="Previous page"><Icon name="chevron-left" size={16} /></button>
        {shown.map((p) => (
          <button key={p} type="button" className={`ppager-btn${p === page ? " is-current" : ""}`} aria-current={p === page ? "page" : undefined}
            onClick={() => onPage(p)}>{p}</button>
        ))}
        <button type="button" className="ppager-btn" onClick={() => onPage(page + 1)} disabled={page >= pages} aria-label="Next page"><Icon name="chevron-right" size={16} /></button>
      </div>
    </nav>
  );
}
