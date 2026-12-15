// @vitest-environment jsdom
// The management efficiency table with the value / quantity rule (openspec efficiency-by-value-and-qty, task 6.2).
import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { Efficiency } from "./plans.jsx";

const row = (id, label, pv, av, pq, aq) => ({ divisionId: id, label, plannedValue: pv, actualValue: av, efficiencyValue: +(av / pv * 100).toFixed(1),
  plannedQty: pq, actualQty: aq, efficiencyQty: +(aq / pq * 100).toFixed(1), planned: 1, actual: 0 });

describe("Efficiency report", () => {
  it("shows value and quantity columns under the new rule", () => {
    const report = { mode: "department", rule: "v2", heading: "Total Efficiency Report", basis: "ZFD left out.",
      rows: [row("MMP", "MMP", 1700000, 600000, 17, 4)], total: { label: "Total", ...row("T", "Total", 1700000, 600000, 17, 4) } };
    render(<Efficiency report={report} />);
    const table = screen.getByRole("table");
    expect(within(table).getByText("By Value")).toBeTruthy();
    expect(within(table).getByText("By Quantity")).toBeTruthy();
    expect(table.textContent).toContain("35.3%");
    expect(table.textContent).toContain("23.5%");
  });

  it("shows quantity only when management is set to quantity", () => {
    const report = { mode: "department", rule: "v2", show: "qty", heading: "Total Efficiency Report",
      rows: [row("MMP", "MMP", 1700000, 600000, 17, 4)], total: { label: "Total", ...row("T", "Total", 1700000, 600000, 17, 4) } };
    render(<Efficiency report={report} />);
    const heads = screen.getAllByRole("columnheader").map((h) => h.textContent.trim());
    expect(heads).toEqual(["Division", "Target Qty", "Achieved Qty", "By Quantity"]);
    expect(screen.getByRole("table").textContent).toContain("23.5%");
    expect(screen.getByRole("table").textContent).not.toContain("35.3%");
  });

  it("keeps the old columns otherwise", () => {
    const report = { mode: "department", rule: "status", heading: "Total Efficiency Report",
      rows: [{ divisionId: "MMP", label: "MMP", plannedValue: 100, actualValue: 50, efficiencyValue: 50 }],
      total: { plannedValue: 100, actualValue: 50, efficiencyValue: 50 } };
    render(<Efficiency report={report} />);
    expect(screen.queryByText("By Quantity")).toBeNull();
    expect(screen.getByText("Actual Lines – Ready (₹)")).toBeTruthy();
  });
});
