// One fetch wrapper for the whole app: the session cookie (AUTH_MODE=local) or the simulated login
// (AUTH_MODE=demo, X-Persona), the CSRF header on state-changing calls, and readable, structured errors.
const KEY = "sap-dashboard.persona";
const SOURCE_KEY = "sap-dashboard.data-source";
const STATE_CHANGING = new Set(["POST", "PUT", "PATCH", "DELETE"]);

let onUnauthorized = null;
let authMode = "demo"; // set from GET /api/auth/config; until then keep the old behaviour

export const getPersonaId = () => {
  try { return sessionStorage.getItem(KEY); } catch { return null; }
};
export const setPersonaId = (id) => {
  try { id ? sessionStorage.setItem(KEY, id) : sessionStorage.removeItem(KEY); } catch { /* storage blocked */ }
};
// Demo mode (AUTH_MODE=demo) has no server session: the browser keeps the chosen data source and sends it as a header.
export const getDataSource = () => {
  try { return sessionStorage.getItem(SOURCE_KEY); } catch { return null; }
};
export const setDataSource = (source) => {
  try { source ? sessionStorage.setItem(SOURCE_KEY, source) : sessionStorage.removeItem(SOURCE_KEY); } catch { /* storage blocked */ }
};
export const setUnauthorizedHandler = (fn) => { onUnauthorized = fn; };
export const setAuthMode = (mode) => { authMode = mode; };

export class ApiError extends Error {
  constructor(message, status, extra = {}) {
    super(message);
    this.status = status;
    this.code = extra.code || null; // machine-readable, for example invalid_credentials or otp_invalid
    this.retryAfter = extra.retryAfter ?? null; // seconds, from the Retry-After header
    this.data = extra.data || null; // the whole error body (for example attemptsLeft)
  }
}

function messageFrom(data, status) {
  if (typeof data?.message === "string") return data.message; // auth errors: {code, message}
  const detail = data?.detail;
  if (typeof detail?.message === "string") return detail.message; // planning errors with a body (409 conflict)
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) return detail.map((d) => d.msg).join("; ");
  if (Array.isArray(detail?.errors)) return detail.errors.join("; "); // admin API validation errors
  return `HTTP ${status}`;
}

/**
 * `auth: true` marks calls where a 401 is an answer, not an expired session (login, session probe, reset).
 */
export async function api(path, { method = "GET", body, signal, auth = false, as = "json" } = {}) {
  const headers = {};
  const persona = authMode === "demo" ? getPersonaId() : null; // local mode never sends X-Persona
  if (persona) headers["X-Persona"] = persona;
  const source = authMode === "demo" ? getDataSource() : null;
  if (source) headers["X-Data-Source"] = source;
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (STATE_CHANGING.has(method)) headers["X-Requested-With"] = "fetch";

  const send = () => fetch(path, {
    method, headers, signal, credentials: "same-origin",
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });

  let res;
  try {
    res = await send();
    // The SAP sandbox occasionally fails once; a single retry of a read hides that blip.
    if (res.status === 502 && method === "GET") {
      await new Promise((r) => setTimeout(r, 600));
      res = await send();
    }
  } catch (e) {
    if (e.name === "AbortError") throw e;
    throw new ApiError("Could not reach the backend. Is it running on port 8000?", 0, { code: "network" });
  }

  if (as === "text" && res.ok) {
    return { text: await res.text(), filename: /filename="?([^";]+)/.exec(res.headers?.get?.("Content-Disposition") || "")?.[1] || null };
  }
  if (as === "blob" && res.ok) {
    return { blob: await res.blob(), filename: /filename="?([^";]+)/.exec(res.headers?.get?.("Content-Disposition") || "")?.[1] || null };
  }
  let data = null;
  try { data = await res.json(); } catch { /* empty or non-JSON body */ }

  if (!res.ok) {
    const retry = Number.parseInt(res.headers?.get?.("Retry-After") ?? "", 10);
    const err = new ApiError(messageFrom(data, res.status), res.status, {
      code: data?.code ?? data?.detail?.code, retryAfter: Number.isFinite(retry) ? retry : null, data,
    });
    const signedIn = authMode === "local" || Boolean(persona);
    // 401: the session ended. network_not_allowed: an employee left the office network (management works anywhere).
    if ((res.status === 401 || err.code === "network_not_allowed") && signedIn && !auth) onUnauthorized?.(err);
    throw err;
  }
  return data;
}
