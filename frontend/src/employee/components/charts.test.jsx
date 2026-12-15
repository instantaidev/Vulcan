// @vitest-environment jsdom
import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { BarPairs, DonutRing, HBarList, niceScale, shortInr } from "./charts.jsx";

describe("chart helpers", () => {
  it("shortens rupees the Indian way", () => {
    expect(shortInr(12_500_000)).toBe("1.25 Cr");
    expect(shortInr(800_000)).toBe("8 L");
    expect(shortInr(5000)).toBe("5,000");
    expect(shortInr(undefined)).toBe("0");
  });
  it("picks a nice axis", () => {
    expect(niceScale(18)).toEqual({ max: 20, step: 5 });
    expect(niceScale(0)).toMatchObject({ max: 1 });
    const s = niceScale(1_442_100);
    expect(s.max).toBeGreaterThanOrEqual(1_442_100);
    expect(s.max / s.step).toBe(4);
  });
});

describe("DonutRing", () => {
  it("draws a single value out of a total, with centre content", () => {
    const { container } = render(<DonutRing segments={[{ value: 60, color: "#22c55e", label: "Actual" }]} total={100} label="Efficiency"><b>60%</b></DonutRing>);
    const arcs = container.querySelectorAll("circle");
    expect(arcs).toHaveLength(2); // track + arc
    const [filled, rest] = arcs[1].getAttribute("stroke-dasharray").split(" ").map(Number);
    expect(filled / (filled + rest)).toBeCloseTo(0.6, 2);
    expect(screen.getByText("60%")).toBeTruthy();
    expect(screen.getByRole("img", { name: "Efficiency" })).toBeTruthy();
  });
  it("shares the circle between segments and skips empty ones", () => {
    const { container } = render(<DonutRing label="Delays" segments={[{ value: 2, color: "a", label: "Design" }, { value: 0, color: "b", label: "RM" }, { value: 2, color: "c", label: "Process" }]} />);
    expect(container.querySelectorAll("circle")).toHaveLength(3);
    const table = screen.getByRole("table", { hidden: true });
    expect(within(table).getAllByRole("row", { hidden: true })).toHaveLength(4);
  });
  it("draws nothing for an empty total without crashing", () => {
    const { container } = render(<DonutRing label="x" segments={[]} total={0} />);
    expect(container.querySelectorAll("circle")).toHaveLength(1);
  });
});

describe("BarPairs", () => {
  const data = ["Apr", "May", "Jun"].map((label, i) => ({ label, sales: (i + 1) * 1e6, target: (i + 2) * 1e6 }));
  it("draws two bars per period, month labels and a trend line with dots", () => {
    const { container } = render(<BarPairs data={data} caption="Monthly" />);
    expect(container.querySelectorAll("rect")).toHaveLength(6);
    expect(container.querySelectorAll("polyline")).toHaveLength(1);
    expect(container.querySelectorAll("circle")).toHaveLength(3);
    expect(container.textContent).toContain("Apr");
  });
  it("draws an arrow line instead of dots, or no line", () => {
    const arrow = render(<BarPairs data={data} line="arrow" caption="Q" />);
    expect(arrow.container.querySelector("polyline").getAttribute("marker-end")).toMatch(/url\(#/);
    expect(arrow.container.querySelectorAll("circle")).toHaveLength(0);
    const none = render(<BarPairs data={data} line="none" caption="N" />);
    expect(none.container.querySelectorAll("polyline")).toHaveLength(0);
  });
  it("has a hidden table with the same numbers", () => {
    render(<BarPairs data={data} caption="Monthly Sales Summary" />);
    const table = screen.getByRole("table", { name: "Monthly Sales Summary", hidden: true });
    expect(within(table).getByText("Apr", { selector: "th" })).toBeTruthy();
    expect(within(table).getAllByRole("row", { hidden: true })).toHaveLength(4);
  });
  it("copes with no data and all-zero data", () => {
    expect(() => render(<BarPairs data={[]} caption="empty" />)).not.toThrow();
    const { container } = render(<BarPairs data={[{ label: "Mar", sales: 0, target: 0 }]} caption="zero" />);
    expect(container.querySelectorAll("rect")).toHaveLength(2);
  });
});

describe("HBarList", () => {
  it("scales bars to the largest value and shows labels and amounts", () => {
    const { container } = render(<HBarList caption="Months" rows={[{ label: "Sep", value: 2000, display: "₹ 2,000" }, { label: "Oct", value: 5000, display: "₹ 5,000" }, { label: "Nov", value: 0, display: "₹ 0" }]} />);
    const widths = [...container.querySelectorAll(".e-hbar-svg")].map((s) => [...s.querySelectorAll("rect")].map((r) => Number(r.getAttribute("width"))));
    expect(widths[1]).toEqual([100, 100]);
    expect(widths[0][1]).toBeCloseTo(40);
    expect(widths[2]).toEqual([100]); // no fill for zero
    expect(screen.getByText("₹ 5,000", { selector: ".e-hbar-value" })).toBeTruthy();
  });
});
