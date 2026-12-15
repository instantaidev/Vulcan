// @vitest-environment jsdom
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { setAuthMode, setUnauthorizedHandler } from "../../api/client.js";
import { employeePlanner, planningBackend } from "../../test/planningFixtures.js";
import { renderApp } from "../../test/render.jsx";
import { designContext, designDelays, designOpening } from "../fixtures.js";

beforeEach(() => { setAuthMode("demo"); setUnauthorizedHandler(null); globalThis.fetch = undefined; });

function open(extra = {}, ctx = {}, path = "/planning/delays") {
  const server = planningBackend(employeePlanner(), {
    "GET /api/planning/opening": designOpening(), "GET /api/planning/context": designContext(ctx), "GET /api/planning/delays": designDelays(), ...extra,
  });
  renderApp(path);
  return server;
}
const card = (name) => screen.findByRole("region", { name });
const last = (server) => server.calls.filter((c) => c.path.startsWith("/api/planning/delays")).at(-1);
const detail = async () => within(await screen.findByRole("table", { name: "Delay Order Details", hidden: true }));

describe("Employee Delay Report", () => {
  it("shows the heading and description", async () => {
    open();
    expect(await screen.findByRole("heading", { name: "Delay Report" })).toBeTruthy();
    expect(screen.getByText("Track delayed orders, customer details and reasons for delay.")).toBeTruthy();
  });

  it("shows the three KPI cards with the server's figures and no Affected Customers", async () => {
    open();
    const total = await card("Total Delayed Orders");
    expect(within(total).getByText("12")).toBeTruthy(); expect(total.textContent).toContain("out of 48 total orders");
    const avg = await card("Avg. Delay (Days)");
    expect(within(avg).getByText("3.8")).toBeTruthy(); expect(avg.textContent).toContain("vs 2.1 previous week");
    const ontime = await card("On-Time Deliveries");
    expect(within(ontime).getByText("36")).toBeTruthy(); expect(ontime.textContent).toContain("75% of total orders");
    expect(screen.queryByRole("region", { name: "Affected Customers" })).toBeNull();
    expect(document.querySelectorAll(".e-kpis .e-kpi").length).toBe(3);
  });

  it("sizes each progress bar by its share", async () => {
    open();
    const bar = (await card("On-Time Deliveries")).querySelector(".e-kpi-bar i");
    expect(bar.style.width).toBe("75%");
    expect((await card("Total Delayed Orders")).querySelector(".e-kpi-bar i").style.width).toBe("25%");
  });

  it("shows no average when there are no delays", async () => {
    open({ "GET /api/planning/delays": { ...designDelays(), employee: { ...designDelays().employee, avgDelayDays: null, avgDelayDaysPrevWeek: null } } });
    const avg = await card("Avg. Delay (Days)");
    expect(avg.querySelector("b").textContent).toBe("—"); expect(avg.textContent).toContain("no delays last week");
  });

  it("shows the Delay Overview donut and the category list with counts and shares", async () => {
    open();
    const overview = await card("Delay Overview");
    expect(overview.querySelector(".e-ring-center b").textContent).toBe("12");
    expect(overview.textContent).toContain("Delayed Orders");
    const rows = [...overview.querySelectorAll(".e-legend-list li")].map((li) => li.textContent);
    expect(rows).toEqual(["Design216.7%", "Process216.7%", "RM325%", "Production433.3%", "Customer Clearance18.3%"]);
    expect(overview.querySelectorAll("svg circle").length).toBe(6);
  });

  it("a line with several reasons is split evenly: the legend shows 4.5 (in 6 lines) and the centre is still the line count", async () => {
    const d = designDelays();
    d.distribution = [{ category: "production", label: "Production", count: 4.5, lines: 6, share: 37.5 }, { category: "rm", label: "RM", count: 7.5, lines: 9, share: 62.5 }];
    open({ "GET /api/planning/delays": d });
    const overview = await card("Delay Overview");
    expect(overview.querySelector(".e-ring-center b").textContent).toBe("12");
    const rows = [...overview.querySelectorAll(".e-legend-list li")].map((li) => li.textContent);
    expect(rows).toEqual(["Production (in 6 lines)4.537.5%", "RM (in 9 lines)7.562.5%"]);
  });

  it("shows Delay by Customer with bars and shares, ending with Others", async () => {
    open();
    const bc = await card("Delay by Customer");
    expect(bc.textContent).toContain("Customer Name"); expect(bc.textContent).toContain("Delayed Orders"); expect(bc.textContent).toContain("% of Total");
    const rows = [...bc.querySelectorAll(".e-bc-row")];
    expect(rows.map((r) => r.querySelector(".e-bc-name").textContent)).toEqual(["ABC Industries", "Global Tech", "Vertex Solutions", "Delta Corp", "Others"]);
    expect(rows[0].textContent).toContain("3"); expect(rows[0].textContent).toContain("25%");
    expect(rows[0].querySelector(".e-bc-track i").style.width).toBe("25%");
  });

  it("lists the delayed lines with the design's 12 columns and totals", async () => {
    open();
    const t = await detail();
    await t.findByText("SO-000123");
    expect(t.getAllByRole("columnheader").map((h) => h.textContent)).toEqual([
      "SO Number", "Line Item", "Sch Line", "Customer", "Material Code", "Description", "Open Qty", "Total Price (₹)", "Customer Delivery Week", "Planned Week", "Delay by Week", "Reason for Delay"]);
    const first = t.getByText("SO-000123").closest("tr");
    for (const text of ["10", "0010", "ABC Industries", "MAT-1001", "Hydraulic Cylinder", "1,000", "₹2,50,000", "W42", "W45"]) expect(first.textContent).toContain(text);
    expect(first.querySelector(".e-chip--red").textContent).toBe("3");
    expect(document.querySelectorAll(".e-grid-row").length).toBe(8);
    const foot = t.getByText("Total").closest("tr");
    expect(foot.textContent).toContain("11,900"); expect(foot.textContent).toContain("45,15,000");  // the lines in view
    expect(foot.textContent.match(/—/g)).toHaveLength(4);
  });

  it("does not show communication or delay remarks", async () => {
    open();
    await (await detail()).findByText("SO-000123");
    expect(screen.queryByText(/Communication/i)).toBeNull();
  });

  it("Customer and Planned Week are read-only", async () => {
    open();
    const first = (await (await detail()).findByText("SO-000123")).closest("tr");
    expect(within(first).getByText("ABC Industries").closest("td").querySelector("input,select,button")).toBeNull();
    expect(within(first).getByText("W45").closest("td").querySelector("input,select,button")).toBeNull();
  });

  it("ticks several reasons, saves them together with the line's version and refreshes the cards (client, 3 Dec 2026)", async () => {
    let saved = false;
    const server = open({
      "GET /api/planning/delays": () => {
        if (!saved) return designDelays();
        const d = designDelays();
        d.items[0] = { ...d.items[0], version: 1, delayReason: "machine", delayReasons: ["machine", "rm-shortage"],
          delayReasonLabel: "Machine breakdown, RM shortage", delayReasonLabels: ["Machine breakdown", "RM shortage"] };
        return { ...d, employee: { ...d.employee, delayedOrders: 11 } };
      },
      "PATCH /api/planning/lines/SO-000123/10/0010": (call) => {
        saved = true;
        return { line: { ...designDelays().items[0], version: 1, delayReason: call.body.delayReasons[0], delayReasons: call.body.delayReasons,
          delayReasonLabel: "Machine breakdown, RM shortage", delayReasonLabels: ["Machine breakdown", "RM shortage"] } };
      },
    });
    const user = userEvent.setup();
    const first = (await (await detail()).findByText("SO-000123")).closest("tr");
    await user.click(within(first).getByRole("button", { name: /Reason for delay of SO-000123/ }));
    const pop = screen.getByRole("dialog", { name: /Reason for delay of SO-000123/ });
    await user.click(within(pop).getByRole("checkbox", { name: "Machine breakdown" }));
    await user.click(within(pop).getByRole("checkbox", { name: "RM shortage" }));
    expect(server.calls.some((c) => c.method === "PATCH")).toBe(false);  // nothing is saved until Save
    await user.click(within(pop).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(server.calls.find((c) => c.method === "PATCH")?.body).toMatchObject({ expectedVersion: 0, delayReasons: ["machine", "rm-shortage"] }));
    expect(await within(await card("Total Delayed Orders")).findByText("11")).toBeTruthy();
    await waitFor(() => expect(screen.getByRole("button", { name: /Reason for delay of SO-000123/ }).textContent).toContain("Machine breakdown, RM shortage"));
    // the Reason column's filter lists each reason once, and a line with two matches either
    await user.click(screen.getByRole("button", { name: "Filter Reason for Delay" }));
    const f = screen.getByRole("dialog", { name: "Filter Reason for Delay" });
    expect(within(f).getByRole("checkbox", { name: /^Machine breakdown/ })).toBeTruthy();
    expect(within(f).getByRole("checkbox", { name: /^RM shortage/ })).toBeTruthy();
  });

  it("without delay-edit the reason is plain text", async () => {
    const rows = designDelays();
    rows.items[0] = { ...rows.items[0], delayReason: "machine", delayReasonLabel: "Machine breakdown" };
    open({ "GET /api/planning/delays": rows }, { capabilities: ["email-reports"] });
    const first = (await (await detail()).findByText("SO-000123")).closest("tr");
    expect(within(first).queryByRole("combobox")).toBeNull();
    expect(first.textContent).toContain("Machine breakdown");
  });

  it("filters the table in the browser and keeps the totals row in step", async () => {
    const server = open();
    await (await detail()).findByText("SO-000123");
    const calls = server.calls.length;
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Filter Customer" }));
    await user.type(within(screen.getByRole("dialog", { name: "Filter Customer" })).getByRole("searchbox"), "ABC");
    expect(document.querySelectorAll(".e-grid-row").length).toBe(1);
    expect((await detail()).getByText("Total").closest("tr").textContent).toContain("2,50,000");
    expect(server.calls.length).toBe(calls);  // no new request
    await user.click(screen.getByRole("button", { name: "Filter Reason for Delay" }));
    expect(within(screen.getByRole("dialog", { name: "Filter Reason for Delay" })).getByRole("checkbox", { name: /No reason/ })).toBeTruthy();
  });

  it("opened from the bell, lists only the delays that need a reason until Show all delays", async () => {
    const one = { ...designDelays(), total: 1, items: designDelays().items.slice(0, 1) };
    const server = open({ "GET /api/planning/delays": (call) => (call.path.includes("needsReason=true") ? one : designDelays()) }, {}, "/planning/delays?needsReason=1");
    expect(await screen.findByText(/Showing 1 open delay that needs a reason/)).toBeTruthy();
    expect(last(server).path).toContain("needsReason=true");
    await userEvent.setup().click(screen.getByRole("button", { name: "Show all delays" }));
    await waitFor(() => expect(last(server).path).not.toContain("needsReason"));
    expect(screen.queryByText(/need a reason/)).toBeNull();
  });

  it("View All clears the customer filter", async () => {
    open();
    await (await detail()).findByText("SO-000123");
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Filter Customer" }));
    await user.type(within(screen.getByRole("dialog", { name: "Filter Customer" })).getByRole("searchbox"), "ABC");
    await user.click(screen.getByRole("button", { name: "Done" }));
    expect(document.querySelectorAll(".e-grid-row").length).toBe(1);
    await user.click(screen.getByRole("button", { name: "View All ›" }));
    expect(document.querySelectorAll(".e-grid-row").length).toBe(8);
    expect(screen.getByRole("button", { name: "Filter Customer" })).toBeTruthy();  // not "(filtered)" any more
  });

  it("Export to Excel asks for the same filters as a workbook", async () => {
    const server = open({ "GET /api/planning/delays": (call) => (call.path.includes("format=xlsx") ? { blobBody: "x", headers: { "Content-Disposition": 'attachment; filename="delay-order-details-to-date.xlsx"' } } : designDelays()) });
    globalThis.URL.createObjectURL = vi.fn(() => "blob:x"); globalThis.URL.revokeObjectURL = vi.fn();
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    await (await detail()).findByText("SO-000123");
    await userEvent.setup().click(screen.getByRole("button", { name: /Export to Excel/ }));
    await waitFor(() => expect(click).toHaveBeenCalled());
    expect(server.calls.some((c) => c.path.includes("format=xlsx"))).toBe(true);
    click.mockRestore();
  });

  it("shows empty states when nothing is delayed", async () => {
    open({ "GET /api/planning/delays": { ...designDelays(), total: 0, items: [], distribution: [], totals: { orderQty: 0, openQty: 0, totalPrice: 0 },
      employee: { ...designDelays().employee, delayedOrders: 0, byCustomer: [] } } });
    expect(await screen.findByText("No delays to show.")).toBeTruthy();
    expect(screen.getByText("No delayed customers.")).toBeTruthy();
    expect(screen.getByText("No rows to show.")).toBeTruthy();
  });

  it("shows a retry when the report cannot load", async () => {
    let fail = true;
    open({ "GET /api/planning/delays": () => (fail ? { status: 500, body: { detail: "boom" } } : designDelays()) });
    const retry = await screen.findByRole("button", { name: "Try again" });
    fail = false;
    await userEvent.setup().click(retry);
    expect(await screen.findByText("SO-000123")).toBeTruthy();
  });

  it("sorts every column in the browser: longest delay first to begin with, then Total Price highest first, then lowest first", async () => {
    const rows = designDelays();
    rows.items = rows.items.map((l, i) => ({ ...l, lateByWeeks: i + 1 }));
    const server = open({ "GET /api/planning/delays": rows });
    const user = userEvent.setup();
    const t = await detail();
    await t.findByText("SO-000123");
    const firstSo = () => document.querySelector(".e-grid-row td").textContent;
    const delay = t.getByRole("columnheader", { name: /^Delay by Week/ });
    expect(delay.getAttribute("aria-sort")).toBe("descending");
    expect(firstSo()).toBe("SO-000130");  // 8 weeks late
    const price = t.getByRole("columnheader", { name: /^Total Price/ });
    await user.click(within(price).getByRole("button", { name: /^Total Price/ }));
    expect(price.getAttribute("aria-sort")).toBe("descending");
    expect(firstSo()).toBe("SO-000124");
    await user.click(within(price).getByRole("button", { name: /^Total Price/ }));
    expect(firstSo()).toBe("SO-000123");
    expect(delay.getAttribute("aria-sort")).toBe("none");
    expect(server.calls.filter((c) => c.path.startsWith("/api/planning/delays")).every((c) => !c.path.includes("sort="))).toBe(true);
  });
});
