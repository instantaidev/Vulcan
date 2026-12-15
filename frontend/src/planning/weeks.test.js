import { describe, expect, it } from "vitest";
import { allowedWeeks, weekRange, weeksInYear } from "./weeks.js";

describe("ISO calendar weeks", () => {
  it("weeks run Monday to Sunday: W39 2026 is 21 Sep to 27 Sep", () => {
    expect(weekRange(2026, 39)).toBe("21 Sep — 27 Sep");
    expect(weekRange(2026, 1)).toBe("29 Dec — 4 Jan"); // W1 2026 starts on Monday 29 Dec 2025
    expect(weekRange(2026, 49)).toBe("30 Nov — 6 Dec");
  });
  it("2026 has 53 weeks, 2027 has 52", () => {
    expect(weeksInYear(2026)).toBe(53);
    expect(weeksInYear(2027)).toBe(52);
    expect(weekRange(2026, 53)).toBe("28 Dec — 3 Jan");
  });
  it("lists the current week through the end of the next calendar year", () => {
    const weeks = allowedWeeks({ fy: 2026, year: 2026, week: 48 });
    expect(weeks[0]).toMatchObject({ year: 2026, week: 48, label: "W48", value: "2026-48" });
    expect(weeks[0].text).toBe("W48 · 23 Nov — 29 Nov");
    expect(weeks.at(-1)).toMatchObject({ year: 2027, week: 52 });
    expect(weeks).toHaveLength(6 + 52);
    expect(weeks.some((w) => w.year === 2026 && w.week === 47)).toBe(false);
  });
});
