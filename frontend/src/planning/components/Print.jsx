import { useCallback, useEffect, useState } from "react";
import { formatDate } from "../format.js";
import Icon from "../../shell/icons.jsx";
import { planningApi } from "../planningApi.js";

/** "Print or save as PDF": first load ALL rows of the current filter, then open the print dialog. */
export function usePrint(loadAll) {
  const [state, setState] = useState({ busy: false, rows: null });
  const start = useCallback(async () => {
    setState({ busy: true, rows: null });
    try {
      const rows = loadAll ? await loadAll() : [];
      setState({ busy: false, rows });
    } catch {
      setState({ busy: false, rows: null });
    }
  }, [loadAll]);

  useEffect(() => {
    if (state.rows === null) return undefined;
    const done = () => setState({ busy: false, rows: null });
    window.addEventListener("afterprint", done, { once: true });
    const t = setTimeout(() => window.print(), 80); // let the full table render first
    return () => { clearTimeout(t); window.removeEventListener("afterprint", done); };
  }, [state.rows]);

  return { printing: state.rows !== null, printRows: state.rows, busy: state.busy, start };
}

export function PrintButton({ onPrint, busy, light = false }) {
  return (
    <button type="button" className={`pbtn ${light ? "pbtn--light" : "pbtn--dark"}`} onClick={onPrint} disabled={busy}>
      <Icon name="print" size={16} /> {busy ? "Preparing…" : "Print or save as PDF"}
    </button>
  );
}

/** Visible only when printing: page title, filters, as-of date, data source and print time. */
export function PrintHeader({ title, filters, data, context }) {
  const mode = data?.source ?? context?.source;
  const source = mode === "simulated" ? "Simulated data" : mode === "bigquery" ? "SAP data (BigQuery)" : "SAP connector";
  return (
    <div className="print-header">
      <h1>VULCAN · {title}</h1>
      {filters && <p>Filters: {filters}</p>}
      <p>As of {formatDate(data?.asOf ?? context?.asOf, "long")} · {source} · Printed {new Date().toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short" })}</p>
    </div>
  );
}

/** Loads every page of a paged list (100 per request) for printing. */
export async function loadEveryPage(fetchPage) {
  const first = await fetchPage(1);
  const out = [...first.items];
  for (let page = 2; out.length < first.total && page <= 200; page += 1) out.push(...(await fetchPage(page)).items);
  return out;
}

/**
 * Email button with its confirmation and error message. The server builds the PDF of `screen` from `filters`
 * (the page's own filters, without paging) and attaches it to the report email.
 */
export function EmailButton({ screen, kind, filters, children, className = "pbtn pbtn--outline" }) {
  const [state, setState] = useState({ busy: false, message: "", error: "" });
  const send = async () => {
    setState({ busy: true, message: "", error: "" });
    try {
      const r = await planningApi.emailSummary({ screen, kind, filters });
      setState({ busy: false, message: r.message, error: "" });
    } catch (e) {
      setState({ busy: false, message: "", error: e.message });
    }
  };
  return (
    <span className="pemail">
      <button type="button" className={className} onClick={send} disabled={state.busy}>
        <Icon name="mail" size={16} /> {state.busy ? "Sending…" : children}
      </button>
      {state.message && <span className="pemail-msg" role="status">{state.message}</span>}
      {state.error && <span className="pemail-msg is-error" role="alert">{state.error}</span>}
    </span>
  );
}
