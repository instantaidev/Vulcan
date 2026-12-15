// A `returnTo` path is honoured only when it is an internal path (never another site) and not an auth screen.
// Settings is never a landing page (client, 1 Dec 2026): signing out there and back in opens the dashboard instead.
const AUTH_PATHS = ["/login", "/forgot-password", "/reset-password", "/password-updated", "/settings"];

export function safeReturnTo(raw) {
  if (typeof raw !== "string" || raw.length === 0 || raw.length > 500) return null;
  if (!raw.startsWith("/") || raw.startsWith("//") || raw.includes("\\")) return null;
  if (/[\u0000-\u001f]/.test(raw)) return null;
  try {
    const url = new URL(raw, "http://internal.invalid");
    if (url.origin !== "http://internal.invalid") return null;
    if (AUTH_PATHS.some((p) => url.pathname === p || url.pathname.startsWith(`${p}/`))) return null;
    return url.pathname + url.search + url.hash;
  } catch {
    return null;
  }
}
