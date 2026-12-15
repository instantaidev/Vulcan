// Calls to /api/planning. Errors are ApiError (status, code, message, data).
import { api } from "../api/client.js";

export const qs = (params = {}) => {
  const usp = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v === undefined || v === null || v === "" || v === false) continue;
    usp.set(k, String(v));
  }
  const s = usp.toString();
  return s ? `?${s}` : "";
};

export const path = (endpoint, params) => `/api/planning/${endpoint}${qs(params)}`;

export const planningApi = {
  context: () => api(path("context")),
  overview: (p) => api(path("overview", p)),
  opening: (p) => api(path("opening", p)),
  lines: (p) => api(path("lines", p)),
  delays: (p) => api(path("delays", p)),
  customerDelays: (p) => api(path("delays/by-customer", p)),
  reports: (p) => api(path("reports", p)),
  /** Save planning fields of one line. `expectedVersion` makes a stale save a 409 (error.data.detail.current). */
  patchLine: (lineId, expectedVersion, changes) =>
    api(`/api/planning/lines/${lineId}`, { method: "PATCH", body: { expectedVersion, ...changes } }),
  emailSummary: ({ screen, kind, filters = {} }) => api("/api/planning/email-summary", { method: "POST", body: { screen, ...(kind ? { kind } : {}), filters } }),
  freeze: (month) => api("/api/planning/freeze", { method: "POST", body: month ? { month } : {} }),
  /** The Employee tables' Excel export: { blob, filename } of the same rows and filters as the screen. */
  xlsx: (endpoint, params) => api(path(endpoint, { ...params, format: "xlsx" }), { as: "blob" }),
  csv: (endpoint, params) => api(path(endpoint, { ...params, format: "csv" }), { as: "text" }),
};

/** The server's current version of a line after a 409, or null. */
export const conflictLine = (err) => (err?.status === 409 ? err.data?.detail?.current ?? null : null);

export function downloadBlob({ blob, filename }, fallbackName = "export.xlsx") {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename || fallbackName;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function downloadText({ text, filename }, fallbackName = "export.csv") {
  const url = URL.createObjectURL(new Blob([text], { type: "text/csv;charset=utf-8" }));
  const a = document.createElement("a");
  a.href = url;
  a.download = filename || fallbackName;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
