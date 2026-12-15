import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api/client.js";
import { updatedAt } from "../planning/format.js";
import { announceDataRefreshed } from "../shell/dataRefreshed.js";
import Icon from "./icons.jsx";

// "Refresh from SAP" (management only, 9 Dec 2026): the click asks the SAP VM for a refresh and starts the VM if it
// sleeps; the VM pulls SAP and rebuilds the dashboard (about 10-15 minutes, plus about a minute to wake up). The same
// VM runs the nightly 10 PM pull. The button shows only while the server says it is on; while a refresh runs (from a
// click or the nightly schedule) it shows its progress instead.
const URL = "/api/planning/data-refresh";

export default function RefreshFromSap() {
  const [st, setSt] = useState(null);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState("");
  const load = useCallback(() => api(URL).then(setSt).catch(() => setSt(null)), []);
  const active = st?.latest && ["queued", "running"].includes(st.latest.status);
  // A refresh this page watched has finished: reload the page's data (no browser refresh needed). Only the move from
  // queued/running to done counts, so opening a page after a refresh does not reload it again.
  const watched = useRef(null);
  useEffect(() => {
    const l = st?.latest;
    if (!l) return undefined;
    if (["queued", "running"].includes(l.status)) { watched.current = l.id; return undefined; }
    if (l.status === "done" && watched.current === l.id) {
      watched.current = null;
      const t = setTimeout(announceDataRefreshed, 3000);  // a moment for the server to pick up the new build
      return () => clearTimeout(t);
    }
    return undefined;
  }, [st]);
  useEffect(() => { load(); }, [load]);
  useEffect(() => {
    const t = setInterval(load, active ? 15000 : 300000);
    return () => clearInterval(t);
  }, [load, active]);
  if (!st || (!st.enabled && !active)) return null;

  const ask = async () => {
    setBusy(true); setNote("");
    try { setSt(await api(URL, { method: "POST" })); } catch (e) { setNote(e?.data?.detail || e?.message || "Could not start the refresh."); load(); } finally { setBusy(false); }
  };
  const l = st.latest;
  // No hover messages on this button (client, 9 Dec 2026): the text says what is happening.
  let text = "Refresh from SAP";
  if (l?.status === "queued") text = l.phase === "starting" ? "Starting SAP machine…" : "Waiting for the SAP machine…";
  else if (l?.status === "running") {
    const p = l.progress;
    if (p?.phase === "views") text = "Rebuilding dashboard…";
    else if (p) text = `Refreshing… ${p.tables}/${p.total} SAP tables`;
    else text = `Refreshing… started ${updatedAt(l.startedAt)?.split(", ")[1] ?? ""}`;
    if (l.slow) text += " (taking longer than usual)";
  }
  const failed = l?.status === "failed" || l?.status === "cancelled";
  return (
    <span className="m-sap-refresh">
      <button type="button" className={`m-sap-refresh-btn${active ? " is-busy" : ""}`} onClick={ask} disabled={busy || active || !st.canRequest}
        aria-describedby={failed || note ? "m-sap-refresh-note" : undefined}>
        <Icon name="refresh-cw" size={16} /> {busy ? "Starting…" : text}
      </button>
      {(failed || note) && <span id="m-sap-refresh-note" className="m-sap-refresh-note" role="status">{note || `Last refresh ${l.status === "cancelled" ? "was cancelled" : "failed"}: ${l.message ?? ""}`}</span>}
      {!failed && !note && l?.status === "done" && <span className="m-sr-only" role="status">Refresh finished</span>}
    </span>
  );
}
