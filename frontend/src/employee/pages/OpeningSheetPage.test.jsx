// @vitest-environment jsdom
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";
import { setAuthMode, setUnauthorizedHandler } from "../../api/client.js";
import { employeePlanner, planningBackend } from "../../test/planningFixtures.js";
import { renderApp } from "../../test/render.jsx";
import { designOpening } from "../fixtures.js";

const where = () => screen.getByTestId("location").textContent;
beforeEach(() => { setAuthMode("demo"); setUnauthorizedHandler(null); globalThis.fetch = undefined; });
const open = (extra = {}, over = {}) => {
  const server = planningBackend(employeePlanner(), { "GET /api/planning/opening": { ...designOpening(), ...over }, ...extra });
  renderApp("/planning/sales-summary");
  return server;
};
const card = (name) => screen.getByRole("region", { name });

describe("Employee Opening Sheet", () => {
  it("shows the heading with the department and the description", async () => {
    open();
    expect(await screen.findByRole("heading", { name: "Opening Sheet – MMP" })).toBeTruthy();
    expect(screen.getByText("Sales overview, monthly & quarterly sales, targets and pending sales.")).toBeTruthy();
  });

  it("shows the five cards in the client's order", async () => {
    open();
    await screen.findByRole("region", { name: "Total Sales" });
    const names = [...document.querySelectorAll(".e-cards > section")].map((n) => n.getAttribute("aria-label"));
    expect(names).toEqual(["Total Sales", "Quarterly Sales", "Frozen Targets", "Current Monthly Sales", "Pending Monthly Sales"]);
  });

  it("shows the five metric cards with ₹ Indian grouping, periods and change lines", async () => {
    open();
    await screen.findByRole("heading", { name: "Opening Sheet – MMP" });
    const total = await screen.findByRole("region", { name: "Total Sales" });
    expect(within(total).getByText("₹10,00,000")).toBeTruthy();
    expect(total.textContent).toContain("(Apr'26 -Nov'26)");
    expect(total.textContent).toContain("12.5%"); expect(total.textContent).toContain("vs last year");
    expect(within(card("Current Monthly Sales")).getByText("₹18,00,000")).toBeTruthy();
    expect(card("Current Monthly Sales").textContent).toContain("( Nov'26)");
    expect(card("Current Monthly Sales").textContent).toContain("vs last month");
    expect(within(card("Pending Monthly Sales")).getByText("₹12,51,258")).toBeTruthy();
    expect(card("Pending Monthly Sales").textContent).toContain("7%"); expect(card("Pending Monthly Sales").textContent).toContain("vs target");
    expect(within(card("Quarterly Sales")).getByText("₹14,42,100")).toBeTruthy();
    expect(card("Quarterly Sales").textContent).toContain("( Q3’26)"); expect(card("Quarterly Sales").textContent).toContain("vs Q2 2026");
    expect(within(card("Frozen Targets")).getByText("₹30,00,000")).toBeTruthy();
    expect(card("Frozen Targets").textContent).toContain("Frozen Targets (Nov) Month");
  });

  it("colours the arrow by the sign of the change", async () => {
    open();
    await screen.findByRole("region", { name: "Total Sales" });
    expect(card("Total Sales").querySelector(".e-change").className).toContain("is-up");
    expect(card("Pending Monthly Sales").querySelector(".e-change").className).toContain("is-down");
  });

  it("shows a dash when a change cannot be worked out", async () => {
    open({}, { cards: { ...designOpening().cards, totalSales: { ...designOpening().cards.totalSales, changePercent: null } } });
    const total = await screen.findByRole("region", { name: "Total Sales" });
    expect(total.querySelector(".e-change")).toBeNull();
    expect(total.textContent).toContain("—");
  });

  it("View Details opens the read-only tooltip and Escape closes it", async () => {
    open();
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: /View Details/ }));
    const tip = screen.getByRole("tooltip");
    expect(tip.textContent).toContain("Read Only");
    expect(tip.textContent).toContain("Target Amount"); expect(tip.textContent).toContain("₹30,00,000");
    expect(tip.textContent).toContain("Achieving Amount"); expect(tip.textContent).toContain("₹18,00,000");
    expect(tip.textContent).toContain("Remaining"); expect(tip.textContent).toContain("₹12,00,000");
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("tooltip")).toBeNull();
  });

  it("shows ₹0 and disables View Details when the month has no frozen target", async () => {
    open({}, { cards: { ...designOpening().cards, frozenTarget: { month: "2026-11", frozen: false, target: null, achieved: 0, remaining: null } } });
    const card = (await screen.findByText(/Frozen Targets/)).closest("section");
    expect(card.querySelector(".e-mvalue b").textContent).toBe("₹0");
    expect(within(card).queryByText("Not frozen yet")).toBeNull();
    expect(screen.queryByRole("button", { name: /View Details/ })).toBeNull();
  });

  it("shows the efficiency ring with the target and actual", async () => {
    open();
    const eff = await screen.findByRole("region", { name: "Current Monthly Efficiency" });
    expect(eff.querySelector(".e-ring-center b").textContent).toBe("60%");
    expect(eff.textContent).toContain("Efficiency");
    expect(eff.textContent).toContain("Target"); expect(eff.textContent).toContain("100%");
    expect(within(eff).getByAltText("below target")).toBeTruthy();
  });

  it("draws the two charts with their text alternatives", async () => {
    open();
    const monthly = await screen.findByRole("region", { name: "Monthly Sales Summary" });
    expect(monthly.querySelectorAll("svg rect").length).toBe(24);
    const table = within(monthly).getByRole("table", { name: "Monthly Sales Summary", hidden: true });
    expect(within(table).getAllByRole("row", { hidden: true })).toHaveLength(13);
    const quarterly = screen.getByRole("region", { name: "Quarterly Sales Summary" });
    expect(within(quarterly).getAllByRole("row", { hidden: true })).toHaveLength(5);
  });

  it("lists the invoiced sales of the last 6 months, ending with the current one", async () => {
    open();
    const months = await screen.findByRole("region", { name: "Monthly Sales, Last 6 Months" });
    expect(months.textContent).toContain("₹ Amount (Rs)");
    const rows = [...months.querySelectorAll(".e-hbar")].map((r) => r.textContent);
    expect(rows).toHaveLength(6);
    expect(rows[0]).toContain("Jun"); expect(rows[0]).toContain("₹ 3,000"); expect(rows[5]).toContain("Nov"); expect(rows[5]).toContain("₹ 1,500");
  });

  it("shows the delay orders and View All opens the Delay Report", async () => {
    open();
    const delay = await screen.findByRole("region", { name: "Delay Orders" });
    expect(delay.querySelector(".e-delay-n").textContent).toBe("5");
    await userEvent.setup().click(within(delay).getByRole("link", { name: "View All →" }));
    await waitFor(() => expect(where()).toBe("/planning/delays"));
  });

  it("shows a retry when the page cannot load and recovers", async () => {
    let fail = true;
    open({ "GET /api/planning/opening": () => (fail ? { status: 500, body: { detail: "boom" } } : designOpening()) });
    const retry = await screen.findByRole("button", { name: "Try again" });
    fail = false;
    await userEvent.setup().click(retry);
    expect(await screen.findByText("₹10,00,000")).toBeTruthy();
  });

  it("shows a loading state first", async () => {
    open();
    expect(screen.getByText(/Loading the opening sheet|Loading/)).toBeTruthy();
    await screen.findByText("₹10,00,000");
  });

  it("with the new efficiency on, shows it by value and by quantity", async () => {
    open({}, { cards: { ...designOpening().cards, efficiency: { month: "2026-12", value: 10, target: 100, mode: "v2",
      efficiencyValue: 35.3, efficiencyQty: 23.5 } } });
    const eff = await screen.findByRole("region", { name: "Current Monthly Efficiency" });
    expect(eff.querySelector(".e-ring-center b").textContent).toBe("35%");
    expect(eff.textContent).toContain("By value"); expect(eff.textContent).toContain("By quantity");
    expect(eff.textContent).toContain("24%");
    expect(eff.textContent).not.toContain("Target");
  });

  it("an efficiency of nothing says Not frozen yet", async () => {
    open({}, { cards: { ...designOpening().cards, efficiency: { month: "2026-11", value: null, target: 100 } } });
    const eff = await screen.findByRole("region", { name: "Current Monthly Efficiency" });
    expect(eff.textContent).toContain("Not frozen yet");
  });
});

describe("Opening Sheet chart tooltips", () => {
  it("hovering a month of the Monthly Sales Summary shows its sales and target", async () => {
    open();
    const panel = await screen.findByRole("img", { name: "Monthly Sales Summary" });
    const hits = panel.closest(".e-bars").querySelectorAll(".e-bars-hit");
    expect(hits.length).toBe(designOpening().monthlySummary.length);
    fireEvent.mouseEnter(hits[0]);
    const tip = await screen.findByRole("tooltip");
    const m = designOpening().monthlySummary[0];
    expect(tip.textContent).toContain(m.label);
    expect(tip.textContent).toContain(`₹${Math.round(m.sales).toLocaleString("en-IN")}`);
    expect(tip.textContent).toContain(`₹${Math.round(m.target).toLocaleString("en-IN")}`);
    fireEvent.mouseLeave(panel.closest(".e-bars"));
    expect(screen.queryByRole("tooltip")).toBeNull();
  });

  it("keyboard focus on a quarter shows its tooltip too", async () => {
    open();
    const panel = await screen.findByRole("img", { name: "Quarterly Sales Summary" });
    fireEvent.focus(panel.closest(".e-bars").querySelectorAll(".e-bars-hit")[1]);
    expect((await screen.findByRole("tooltip")).textContent).toContain(designOpening().quarterlySummary[1].label);
  });

  it("the summaries are Sales (Invoiced) vs Target (Frozen): no target bar for a month or quarter that is not frozen", async () => {
    const o = designOpening();
    const monthly = o.monthlySummary.map((m, i) => ({ ...m, target: i === 7 ? m.target : null, frozen: i === 7 }));
    const quarterly = o.quarterlySummary.map((q) => (q.quarter === 3 ? { ...q, note: "Target: Nov only; Oct, Dec not frozen" } : { ...q, target: null }));
    open({}, { monthlySummary: monthly, quarterlySummary: quarterly });
    const panel = (await screen.findByRole("heading", { name: "Monthly Sales Summary" })).closest("section");
    expect(within(panel).getAllByText("Target (Frozen)").length).toBeGreaterThan(0);
    expect(within(panel).getAllByText("Not frozen yet")).toHaveLength(11);  // the chart's data table
    const q = screen.getByRole("heading", { name: "Quarterly Sales Summary" }).closest("section");
    expect(within(q).getAllByText("Not frozen yet")).toHaveLength(3);
    const q3 = within(q).getByLabelText(/^Q3:/);
    expect(q3.getAttribute("aria-label")).toContain("Target: Nov only; Oct, Dec not frozen");
  });
});
