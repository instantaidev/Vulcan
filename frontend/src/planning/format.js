// Number, week and date formatting for the planning pages (design D15).
const CR = 10_000_000;
const L = 100_000;
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

const fixed = (n, d) => n.toLocaleString("en-IN", { minimumFractionDigits: d, maximumFractionDigits: d });

/**
 * Rupees in the way the designs show them: ₹15.16 Cr from 1 Cr, ₹22.5 L from 1 L, otherwise ₹ with Indian grouping.
 * opts.unit forces "Cr" or "L" (the designs write small deadline values as ₹0.45 Cr); opts.decimals overrides the default
 * (2 for Cr, 1 for L, 0 for rupees); opts.sign: false omits the ₹.
 */
export function formatInr(value, opts = {}) {
  const v = Number(value);
  if (!Number.isFinite(v)) return "—";
  const sign = opts.sign === false ? "" : "₹";
  const abs = Math.abs(v);
  const unit = opts.unit || (abs >= CR ? "Cr" : abs >= L ? "L" : "");
  const neg = v < 0 ? "-" : "";
  if (unit === "Cr") return `${neg}${sign}${fixed(abs / CR, opts.decimals ?? 2)} Cr`;
  if (unit === "L") return `${neg}${sign}${fixed(abs / L, opts.decimals ?? 1)} L`;
  return `${neg}${sign}${fixed(abs, opts.decimals ?? 0)}`;
}

/** A plain number in crores, two decimals ("5.84"), for table cells under a "₹ Crores" heading. */
export const formatCrores = (value, decimals = 2) => fixed(Number(value) / CR, decimals);

/** Any currency: INR as above, others with compact notation (USD 1.2M). */
export function formatMoney(value, currency = "INR", opts = {}) {
  if (!currency || currency === "INR") return formatInr(value, opts);
  try {
    return new Intl.NumberFormat("en", { style: "currency", currency, notation: "compact", maximumFractionDigits: 2 }).format(value);
  } catch {
    return `${currency} ${fixed(Number(value), 0)}`;
  }
}

export const formatWeek = (week) => `W${week}`;
export const fyLabel = (fy) => `FY ${String(fy % 100).padStart(2, "0")}-${String((fy + 1) % 100).padStart(2, "0")}`;

/** "04 Sep 26" (register), "4 Sep" (short), "24 Sep 2026" (long). Dates are ISO strings, read as plain dates (no timezone). */
export function formatDate(iso, style = "register") {
  if (!iso) return "";
  const [y, m, d] = iso.slice(0, 10).split("-").map(Number);
  const mon = MONTHS[m - 1];
  if (style === "short") return `${d} ${mon}`;
  if (style === "long") return `${d} ${mon} ${y}`;
  return `${String(d).padStart(2, "0")} ${mon} ${String(y % 100).padStart(2, "0")}`;
}

/** 'YYYY-MM' -> "Sep 26". */
export function formatMonth(ym) {
  if (!ym) return "";
  const [y, m] = ym.split("-").map(Number);
  return `${MONTHS[m - 1]} ${String(y % 100).padStart(2, "0")}`;
}

export const formatPercent = (v, d = 0) => `${Number(v).toFixed(d)}%`;

/** "1 Dec, 6:23 AM" (India time): when the SAP data in the warehouse was last updated (client, 1 Dec 2026). */
export function updatedAt(iso) {
  if (!iso) return null;
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return null;
  const parts = Object.fromEntries(new Intl.DateTimeFormat("en-IN", { day: "numeric", month: "short", hour: "numeric", minute: "2-digit",
    hour12: true, timeZone: "Asia/Kolkata" }).formatToParts(d).map((x) => [x.type, x.value]));
  return `${parts.day} ${parts.month}, ${parts.hour}:${parts.minute} ${String(parts.dayPeriod).toUpperCase()}`;
}

export function minutesAgo(iso, now = Date.now()) {
  if (!iso) return null;
  return Math.max(0, Math.round((now - new Date(iso).getTime()) / 60000));
}
