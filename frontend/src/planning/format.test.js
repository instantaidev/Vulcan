import { describe, expect, it } from "vitest";
import { formatCrores, formatDate, formatInr, formatMoney, formatMonth, formatPercent, formatWeek, fyLabel, minutesAgo } from "./format.js";

describe("formatInr", () => {
  it("shows crores, lakhs and rupees like the designs", () => {
    expect(formatInr(151_600_000)).toBe("₹15.16 Cr");
    expect(formatInr(459_400_000)).toBe("₹45.94 Cr");
    expect(formatInr(2_250_000)).toBe("₹22.5 L");
    expect(formatInr(950_000)).toBe("₹9.5 L");
    expect(formatInr(0)).toBe("₹0");
    expect(formatInr(9_999)).toBe("₹9,999");
    expect(formatInr(1_00_00_000)).toBe("₹1.00 Cr");
  });
  it("forces a unit where the design does (small deadline values in Cr)", () => {
    expect(formatInr(4_500_000, { unit: "Cr" })).toBe("₹0.45 Cr");
    expect(formatInr(8_200_000, { unit: "Cr" })).toBe("₹0.82 Cr");
    expect(formatInr(47_900, { unit: "L" })).toBe("₹0.5 L");
    expect(formatInr(2_250_000, { unit: "L", decimals: 2 })).toBe("₹22.50 L");
  });
  it("handles negatives, no sign and bad input", () => {
    expect(formatInr(-2_250_000)).toBe("-₹22.5 L");
    expect(formatInr(4_500_000, { unit: "Cr", sign: false })).toBe("0.45 Cr");
    expect(formatInr(null)).toBe("₹0");
    expect(formatInr(undefined)).toBe("—");
    expect(formatInr("abc")).toBe("—");
  });
  it("groups rupees the Indian way", () => {
    expect(formatInr(99_999)).toBe("₹99,999");
    expect(formatInr(1_234, { decimals: 2 })).toBe("₹1,234.00");
  });
});

describe("other formatters", () => {
  it("crores without a symbol", () => {
    expect(formatCrores(58_400_000)).toBe("5.84");
    expect(formatCrores(0)).toBe("0.00");
  });
  it("other currencies use compact notation, INR uses the rupee format", () => {
    expect(formatMoney(1_250_000, "USD")).toMatch(/\$1\.25M/);
    expect(formatMoney(2_250_000, "INR")).toBe("₹22.5 L");
    expect(formatMoney(5, "")).toBe("₹5");
    expect(formatMoney(12, "XXX9")).toMatch(/12/);
  });
  it("weeks, years, dates, months", () => {
    expect(formatWeek(26)).toBe("W26");
    expect(fyLabel(2026)).toBe("FY 26-27");
    expect(fyLabel(2099)).toBe("FY 99-00");
    expect(formatDate("2026-09-04")).toBe("04 Sep 26");
    expect(formatDate("2026-09-04", "short")).toBe("4 Sep");
    expect(formatDate("2026-09-24", "long")).toBe("24 Sep 2026");
    expect(formatDate(null)).toBe("");
    expect(formatMonth("2026-09")).toBe("Sep 26");
    expect(formatPercent(72.2)).toBe("72%");
    expect(formatPercent(12.35, 1)).toBe("12.3%");
  });
  it("minutes ago", () => {
    const now = Date.parse("2026-09-24T10:00:00Z");
    expect(minutesAgo("2026-09-24T09:58:00Z", now)).toBe(2);
    expect(minutesAgo("2026-09-24T10:05:00Z", now)).toBe(0);
    expect(minutesAgo(null)).toBeNull();
  });
});
