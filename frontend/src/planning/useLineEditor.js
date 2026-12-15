import { useCallback, useEffect, useRef, useState } from "react";
import { conflictLine, planningApi } from "./planningApi.js";

/**
 * Saves edits of one line at a time and tracks their feedback per line.
 * `replace(line)` puts the server's version of the line into the page's rows (also after a 409).
 * status[lineId] = { state: "saving" | "saved" | "error", field, message }
 */
export default function useLineEditor(replace, onSaved) {
  const [status, setStatus] = useState({});
  const timers = useRef({});
  useEffect(() => () => Object.values(timers.current).forEach(clearTimeout), []);

  const set = useCallback((lineId, value) => setStatus((s) => (value ? { ...s, [lineId]: value } : (({ [lineId]: _, ...rest }) => rest)(s))), []);

  const save = useCallback(async (line, changes) => {
    const field = "plannedWeek" in changes ? "plannedWeek" : Object.keys(changes)[0];
    clearTimeout(timers.current[line.lineId]);
    set(line.lineId, { state: "saving", field });
    try {
      const res = await planningApi.patchLine(line.lineId, line.version, changes);
      replace(res.line);
      set(line.lineId, { state: "saved", field });
      timers.current[line.lineId] = setTimeout(() => set(line.lineId, null), 1800);
      onSaved?.(res.line, changes);
      return { ok: true, line: res.line };
    } catch (err) {
      const current = conflictLine(err);
      if (current) replace(current); // the row shows the colleague's version
      set(line.lineId, { state: "error", field, message: err.message, changes, conflict: Boolean(current) });
      timers.current[line.lineId] = setTimeout(() => set(line.lineId, null), 8000);
      return { ok: false, error: err.message, conflict: Boolean(current) };
    }
  }, [replace, onSaved, set]);

  return { status, save, clear: (id) => set(id, null) };
}
