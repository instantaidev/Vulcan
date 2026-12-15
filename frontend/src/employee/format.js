// Number and date formats of the Employee pages (the design's: ₹10,00,000, Nov'26, W45, 4-Jan-2027).
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** ₹ with Indian digit grouping: 1000000 -> "₹10,00,000". */
export function rupees(value, { sign = true } = {}) {
  const v = Number(value);
  if (!Number.isFinite(v)) return "—";
  return `${v < 0 ? "-" : ""}${sign ? "₹" : ""}${Math.abs(Math.round(v)).toLocaleString("en-IN")}`;
}

/** A rupee total that must fit a narrow column: grouped digits up to 10 digits, else crores ("₹133.75 Cr"). */
export function rupeesFit(value, opts = {}) {
  const full = rupees(value, opts);
  const v = Number(value);
  if (!Number.isFinite(v) || full.replace(/\D/g, "").length <= 9) return full;
  return `${v < 0 ? "-" : ""}${opts.sign === false ? "" : "₹"}${(Math.abs(v) / 1e7).toFixed(2)} Cr`;
}

export const number = (v) => (Number.isFinite(Number(v)) ? Number(v).toLocaleString("en-IN", { maximumFractionDigits: 3 }) : "—");

/** "2026-11" -> "Nov'26". */
export function monthShort(ym) {
  if (!ym) return "";
  const [y, m] = ym.split("-").map(Number);
  return `${MONTHS[m - 1]}'${String(y % 100).padStart(2, "0")}`;
}

/** "2026-11" -> "Nov 2026" (the Planned Month cell). */
export function monthYear(ym) {
  if (!ym) return "";
  const [y, m] = ym.split("-").map(Number);
  return `${MONTHS[m - 1]} ${y}`;
}

/** "2027-01-04" -> "4-Jan-2027". */
export function dayMonthYear(iso) {
  if (!iso) return "";
  const [y, m, d] = iso.slice(0, 10).split("-").map(Number);
  return `${d}-${MONTHS[m - 1]}-${y}`;
}

/** "Jan 2025" from an ISO date (Member since). */
export function monthYearOf(iso) {
  return iso ? monthYear(iso.slice(0, 7)) : "";
}

/** "W42" for an ISO date: fiscal weeks start on 1 April (week n starts 1 April + 7(n-1) days; W53 holds the leftover days). */
export function fiscalWeekLabel(iso) {
  if (!iso) return "";
  const [y, m, d] = iso.slice(0, 10).split("-").map(Number);
  const fy = m >= 4 ? y : y - 1;
  const days = Math.round((Date.UTC(y, m - 1, d) - Date.UTC(fy, 3, 1)) / 86_400_000);
  return `W${Math.min(Math.floor(days / 7) + 1, 53)}`;
}

/** 3.8 -> "3.8", 4 -> "4". */
export const oneDecimal = (v) => (Number.isFinite(Number(v)) ? String(Number(Number(v).toFixed(1))) : "—");
