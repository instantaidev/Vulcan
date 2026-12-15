import { vi } from "vitest";

/**
 * Replaces global fetch with a tiny fake backend.
 *   const server = fakeServer({ "GET /api/auth/config": config, "POST /api/auth/login": (req) => ({ status: 401, body: {...} }) })
 * A route value is a body (200), or { status, body, headers }, or a function (req) => either of those.
 * `server.calls` records { method, path, headers, body } for assertions.
 */
export function fakeServer(routes = {}) {
  const calls = [];
  const table = { ...routes };
  const fetchMock = vi.fn(async (path, init = {}) => {
    const method = (init.method || "GET").toUpperCase();
    const headers = Object.fromEntries(Object.entries(init.headers || {}).map(([k, v]) => [k.toLowerCase(), v]));
    const body = init.body ? JSON.parse(init.body) : undefined;
    const call = { method, path, headers, body, credentials: init.credentials };
    calls.push(call);
    let handler = table[`${method} ${path}`] ?? table[`${method} ${path.split("?")[0]}`];
    if (handler === undefined) handler = { status: 404, body: { detail: `no fake route for ${method} ${path}` } };
    let out = typeof handler === "function" ? await handler(call) : handler;
    if (!out || typeof out !== "object" || !("status" in out || "body" in out || "headers" in out)) out = { body: out };
    const status = out.status ?? 200;
    const responseHeaders = new Map(Object.entries(out.headers || {}).map(([k, v]) => [k.toLowerCase(), String(v)]));
    return {
      ok: status >= 200 && status < 300, status,
      headers: { get: (k) => responseHeaders.get(k.toLowerCase()) ?? null },
      json: async () => { if (out.body === undefined) throw new Error("no body"); return out.body; },
      text: async () => String(out.text ?? ""),
      blob: async () => new Blob([out.blobBody ?? ""], { type: out.blobType ?? "application/octet-stream" }),
    };
  });
  globalThis.fetch = fetchMock;
  return {
    calls, fetchMock,
    set(key, value) { table[key] = value; },
    callsTo(key) { const [m, p] = key.split(" "); return calls.filter((c) => c.method === m && c.path === p); },
  };
}

export const LOCAL_CONFIG = {
  authMode: "local", audiences: ["management"], adminContact: "admin@example.com", otpChannel: "email",
  otpDelivery: "sent to your email address", otpLength: 6, resendSeconds: 30, passwordMinLength: 12, rememberMeEnabled: true,
};

export const PROFILE = {
  id: "finance-controller", name: "Daniel Ortiz", role: "Finance Controller", initials: "DO", description: "Billing",
  home: "/finance/revenue", scopeLabel: "All data", entities: ["billing"], tools: [],
  views: [
    { id: "revenue-overview", label: "Revenue Overview", path: "/finance/revenue", entity: "billing", kind: "dashboard" },
    { id: "billing-documents", label: "Billing Documents", path: "/finance/billing", entity: "billing", kind: "table" },
  ],
};
