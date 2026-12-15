import Icon from "../../shell/icons.jsx";

export function SkeletonCard({ rows = 3, label = "Loading" }) {
  return (
    <div className="pstate pstate--loading" role="status" aria-label={label} aria-busy="true">
      {Array.from({ length: rows }, (_, i) => <span key={i} className="pskel" style={{ width: `${90 - i * 18}%` }} />)}
    </div>
  );
}

export function EmptyState({ title, children }) {
  return (
    <div className="pstate pstate--empty">
      <Icon name="info" size={22} />
      <p className="pstate-title">{title}</p>
      {children && <p className="pstate-text">{children}</p>}
    </div>
  );
}

/** The server's message and a retry, inside the card that failed; the rest of the page keeps working. */
export function ErrorState({ error, onRetry }) {
  return (
    <div className="pstate pstate--error" role="alert">
      <Icon name="alert" size={22} />
      <p className="pstate-title">{error?.message || "Something went wrong."}</p>
      {onRetry && <button type="button" className="pbtn pbtn--ghost" onClick={onRetry}>Try again</button>}
    </div>
  );
}

/** "—" with the "Not in SAP yet" tooltip for a field the source cannot supply. */
export function Unavailable({ children, missing }) {
  if (children !== null && children !== undefined && children !== "" && !missing) return <>{children}</>;
  return <span className="punavail" title="Not in SAP yet" aria-label="Not in SAP yet">—</span>;
}
