// @vitest-environment jsdom
import { screen, waitFor, within, act } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { setAuthMode, setUnauthorizedHandler } from "../api/client.js";
import { admin, context, customerDelays, delays, head, line, lines, mmpBackend, overview, planner, planningBackend, reports } from "../test/planningFixtures.js";
import { renderApp } from "../test/render.jsx";

const where = () => screen.getByTestId("location").textContent;
const calls = (server, prefix) => server.calls.filter((c) => c.path.startsWith(prefix));
const last = (server, prefix) => calls(server, prefix).at(-1);
beforeEach(() => { setAuthMode("demo"); setUnauthorizedHandler(null); globalThis.fetch = undefined; window.print = vi.fn(); });

// ------------------------------------------------------------------------------------------ Sales Overview
const patchRoute = (id, body) => ({ [`PATCH /api/planning/lines/${id}`]: body });

describe("Sales Plan", () => {
  it("renders the lines table, the summary line and the footer note", async () => {
    planningBackend(planner());
    renderApp("/planning/sales-plan");
    expect(await screen.findByRole("heading", { name: /^Planning Week update/ })).toBeTruthy();
    expect(screen.getByText("Every open and completed line from SAP sales orders available for planning.")).toBeTruthy();
    const table = await screen.findByRole("table", { name: "Sales plan lines" });
    expect(within(table).getAllByRole("columnheader").map((h) => h.textContent)).toEqual(
      ["#", "CUSTOMER", "SO NO.", "LINE", "DESIGN NO.", "REPEAT", "PRODUCT", "QTY", "UNIT", "PLANNED", "STATUS", "VALUE", "REMARKS"]);
    const row = within(table).getAllByRole("row")[1];
    expect(within(row).getByText("MPP Industries")).toBeTruthy();
    expect(within(row).getByText("45000982")).toBeTruthy();
    expect(within(row).getByText("DSN-2490-A")).toBeTruthy();
    expect(within(row).getByText("1,200")).toBeTruthy();
    expect(within(row).getByText("₹22.5 L")).toBeTruthy();
    expect(screen.getByText("3 lines, ₹55.2 L")).toBeTruthy();
    expect(screen.getByText("1 overdue")).toBeTruthy();
    expect(screen.getByText("0 complete (SL10)")).toBeTruthy();
    expect(screen.getByText(/Dispatched plans are subject to final logistics availability/)).toBeTruthy();
    expect(screen.getByText("Showing 1-3 of 3")).toBeTruthy();
    expect(screen.getByRole("button", { name: /Print or save as PDF/ })).toBeTruthy();
  });

  it("asks for the as-of month by default", async () => {
    const server = planningBackend(planner());
    renderApp("/planning/sales-plan");
    await screen.findByRole("table", { name: "Sales plan lines" });
    expect(last(server, "/api/planning/lines").path).toContain("month=2026-09");
    expect(screen.getByLabelText("MONTH").value).toBe("2026-09");
  });

  it("filters apply at once, update the data and live in the URL", async () => {
    const server = planningBackend(planner());
    renderApp("/planning/sales-plan");
    const user = userEvent.setup();
    await screen.findByRole("table", { name: "Sales plan lines" });
    await user.selectOptions(screen.getByLabelText("CUSTOMER"), "C-1001");
    await waitFor(() => expect(last(server, "/api/planning/lines").path).toContain("customer=C-1001"));
    await user.selectOptions(screen.getByLabelText("MONTH"), "2026-10");
    await waitFor(() => expect(last(server, "/api/planning/lines").path).toContain("month=2026-10"));
    await user.type(screen.getByLabelText("SEARCH"), "DSN-2490");
    await waitFor(() => expect(last(server, "/api/planning/lines").path).toContain("q=DSN-2490"), { timeout: 2000 });
    expect(where()).toContain("customer=C-1001");
    expect(where()).toContain("month=2026-10");
    expect(where()).toContain("q=DSN-2490");
  });

  it("Overdue only and CLEAR FILTERS", async () => {
    const server = planningBackend(planner());
    renderApp("/planning/sales-plan?customer=C-1001&month=2026-10&q=abc");
    const user = userEvent.setup();
    await screen.findByRole("table", { name: "Sales plan lines" });
    await user.click(screen.getByLabelText("Overdue only"));
    await waitFor(() => expect(last(server, "/api/planning/lines").path).toContain("overdue=true"));
    expect(where()).toContain("overdue=1");
    await user.click(screen.getByRole("button", { name: "CLEAR FILTERS" }));
    await waitFor(() => expect(where()).toBe("/planning/sales-plan"));
    const request = last(server, "/api/planning/lines").path;
    expect(request).not.toContain("customer="); expect(request).not.toContain("q="); expect(request).not.toContain("overdue");
    expect(screen.getByLabelText("CUSTOMER").value).toBe("");
    expect(screen.getByLabelText("Overdue only").checked).toBe(false);
  });

  it("paging: rows per page and the page size in the URL", async () => {
    const server = planningBackend(planner());
    renderApp("/planning/sales-plan");
    await screen.findByRole("table", { name: "Sales plan lines" });
    await userEvent.setup().selectOptions(screen.getByLabelText("Rows per page"), "50");
    await waitFor(() => expect(last(server, "/api/planning/lines").path).toContain("pageSize=50"));
    expect(where()).toContain("pageSize=50");
  });

  it("empty and error states", async () => {
    planningBackend(planner(), { "GET /api/planning/lines": { ...lines(), items: [], total: 0, summary: { lines: 0, value: 0, overdue: 0, complete: 0 } } });
    renderApp("/planning/sales-plan");
    expect(await screen.findByText("No lines match these filters.")).toBeTruthy();
    globalThis.fetch = undefined;
    planningBackend(planner(), { "GET /api/planning/lines": { status: 502, body: { detail: "Could not reach the SAP sandbox (ConnectionError)." } } });
    renderApp("/planning/sales-plan");
    expect((await screen.findAllByText("Could not reach the SAP sandbox (ConnectionError).")).length).toBeGreaterThan(0);
    expect(screen.getAllByRole("button", { name: "Try again" }).length).toBeGreaterThan(0);
  });

  it("a field the source lacks shows a dash with the Not in SAP yet tooltip", async () => {
    const sap = lines();
    sap.unavailableFields = ["designNo", "repeat", "dispatchDate"];
    sap.items = sap.items.map((i) => ({ ...i, designNo: null, repeat: null, unavailableFields: ["designNo", "repeat", "dispatchDate"] }));
    planningBackend(planner(), { "GET /api/planning/lines": sap });
    renderApp("/planning/sales-plan");
    await screen.findByRole("table", { name: "Sales plan lines" });
    const missing = screen.getAllByLabelText("Not in SAP yet");
    expect(missing.length).toBe(6); // design no. and repeat on 3 rows
    expect(missing[0].textContent).toBe("—");
    expect(missing[0].getAttribute("title")).toBe("Not in SAP yet");
  });

  it("a planner can re-plan: the week saves at once, shows Saved and the row keeps the server's version", async () => {
    const server = planningBackend(planner(), patchRoute("45000982/010/1", { source: "simulated", asOf: "2026-09-24", line: line({ plannedWeek: 30, plannedWeekLabel: "W30", version: 1, updatedBy: "Anita Desai" }) }));
    renderApp("/planning/sales-plan");
    const user = userEvent.setup();
    const select = await screen.findByLabelText("Planned week for 45000982 line 010");
    expect(select.value).toBe("2026-28");
    await user.selectOptions(select, "2026-30");
    await waitFor(() => expect(server.callsTo("PATCH /api/planning/lines/45000982/010/1")).toHaveLength(1));
    expect(server.callsTo("PATCH /api/planning/lines/45000982/010/1")[0].body).toEqual({ expectedVersion: 0, plannedFy: 2026, plannedWeek: 30 });
    expect(server.callsTo("PATCH /api/planning/lines/45000982/010/1")[0].headers["x-requested-with"]).toBe("fetch");
    expect((await screen.findAllByText("Saved"))[0]).toBeTruthy();
    expect(screen.getByLabelText("Planned week for 45000982 line 010").value).toBe("2026-30");
    await waitFor(() => expect(calls(server, "/api/planning/lines?").length).toBeGreaterThan(1), { timeout: 2000 }); // the list is refreshed
  });

  it("a rejected edit puts the old value back and shows the message next to the cell", async () => {
    planningBackend(planner(), patchRoute("45000982/010/1", { status: 422, body: { detail: "Planned week must be this week or later" } }));
    renderApp("/planning/sales-plan");
    const user = userEvent.setup();
    const select = await screen.findByLabelText("Planned week for 45000982 line 010");
    await user.selectOptions(select, "2026-30");
    expect((await screen.findByRole("alert")).textContent).toBe("Planned week must be this week or later");
    expect(screen.getByLabelText("Planned week for 45000982 line 010").value).toBe("2026-28");
  });

  it("a conflict reloads the row with the colleague's version and explains it", async () => {
    const current = line({ remarks: "Colleague note", version: 2, updatedBy: "Raj" });
    planningBackend(planner(), patchRoute("45000982/010/1", { status: 409, body: { detail: { code: "version_conflict", message: "Changed by Raj at 10:15. Review and try again.", current } } }));
    renderApp("/planning/sales-plan");
    const user = userEvent.setup();
    const remark = await screen.findByLabelText("Remark for 45000982 line 010");
    await user.clear(remark);
    await user.type(remark, "My note{Enter}");
    expect((await screen.findByRole("alert")).textContent).toBe("Changed by Raj at 10:15. Review and try again.");
    expect(screen.getByLabelText("Remark for 45000982 line 010").value).toBe("Colleague note");
  });

  it("remarks save on Enter, and Escape cancels without saving", async () => {
    const server = planningBackend(planner(), patchRoute("45000982/010/1", { line: line({ remarks: "New remark", version: 1 }) }));
    renderApp("/planning/sales-plan");
    const user = userEvent.setup();
    const remark = await screen.findByLabelText("Remark for 45000982 line 010");
    await user.clear(remark);
    await user.type(remark, "Typed then cancelled{Escape}");
    expect(screen.getByLabelText("Remark for 45000982 line 010").value).toBe("Critical batch");
    expect(server.callsTo("PATCH /api/planning/lines/45000982/010/1")).toHaveLength(0);
    await user.clear(screen.getByLabelText("Remark for 45000982 line 010"));
    await user.type(screen.getByLabelText("Remark for 45000982 line 010"), "New remark{Enter}");
    await waitFor(() => expect(server.callsTo("PATCH /api/planning/lines/45000982/010/1")).toHaveLength(1));
    expect(server.callsTo("PATCH /api/planning/lines/45000982/010/1")[0].body).toEqual({ expectedVersion: 0, remarks: "New remark" });
    expect(document.activeElement).toBe(screen.getByLabelText("Remark for 45000982 line 010")); // focus stays on the cell
  });

  it("a locked line shows a lock and has no week or status editor", async () => {
    planningBackend(planner());
    renderApp("/planning/sales-plan");
    const table = await screen.findByRole("table", { name: "Sales plan lines" });
    const locked = within(table).getAllByRole("row")[3];
    expect(within(locked).getByText("W24")).toBeTruthy();
    expect(within(locked).getByText("(locked)")).toBeTruthy();
    expect(within(locked).queryByLabelText(/Planned week for/)).toBeNull();
    expect(within(locked).queryByLabelText(/Status for/)).toBeNull();
    expect(within(locked).getByText("IN PRODUCTION")).toBeTruthy();
    expect(within(locked).getByLabelText("Remark for 45000100 line 010")).toBeTruthy(); // remarks stay editable
  });

  it("a read-only persona sees plain values", async () => {
    planningBackend(head());
    renderApp("/planning/sales-plan");
    const table = await screen.findByRole("table", { name: "Sales plan lines" });
    expect(within(table).queryAllByRole("combobox")).toHaveLength(0);
    expect(within(table).queryAllByRole("textbox")).toHaveLength(0);
    expect(within(table).getByText("Critical batch")).toBeTruthy();
    expect(within(table).getByText("W28")).toBeTruthy();
  });

  it("Print or save as PDF loads all rows first, then opens the print dialog", async () => {
    const server = planningBackend(planner());
    renderApp("/planning/sales-plan");
    await screen.findByRole("table", { name: "Sales plan lines" });
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: /Print or save as PDF/ }));
    await waitFor(() => expect(window.print).toHaveBeenCalledTimes(1));
    const printRequests = calls(server, "/api/planning/lines").filter((c) => c.path.includes("pageSize=100"));
    expect(printRequests.length).toBe(1);
    expect(printRequests[0].path).toContain("page=1");
    act(() => { window.dispatchEvent(new Event("afterprint")); });
    expect(screen.getByRole("button", { name: /Print or save as PDF/ }).disabled).toBe(false);
    expect(document.querySelector(".print-header").textContent).toContain("Planning Week update");
  });
});

// -------------------------------------------------------------------------------------------------- Delays
describe("Delays Management", () => {
  it("shows the logic banner, the KPI cards, the distribution chart and the register", async () => {
    planningBackend(planner());
    renderApp("/planning/delays");
    expect(await screen.findByRole("heading", { name: /^Delay/ })).toBeTruthy();
    expect(screen.getByRole("note").textContent).toContain("current reporting week (W26)");
    expect(screen.getByRole("note").textContent).toContain("up to 1 week");
    expect(await screen.findByText("Delay Reason Distribution (W1-W26)")).toBeTruthy();
    expect(within(screen.getByRole("region", { name: "Open Delays" })).getByText("04")).toBeTruthy();
    expect(within(screen.getByRole("region", { name: "Open Delays" })).getByText("CRITICAL ATTENTION REQUIRED")).toBeTruthy();
    expect(within(screen.getByRole("region", { name: "Dispatched Late" })).getByText("11")).toBeTruthy();
    expect(within(screen.getByRole("region", { name: "Average Delay" })).getByText("4.7")).toBeTruthy();
    expect(within(screen.getByRole("region", { name: "Top Reason" })).getByText("Design")).toBeTruthy();
    expect(within(screen.getByRole("region", { name: "Top Reason" })).getByText("INCREASING TREND")).toBeTruthy();
    const table = screen.getByRole("table", { name: "Detailed delay register" });
    expect(within(table).getAllByRole("columnheader").map((h) => h.textContent)).toEqual(
      ["#", "SO/LINE", "CUSTOMER", "DESIGN NO.", "PLANNED", "DISPATCHED", "LATE BY", "REASON CATEGORY", "SAP STATUS", "COMMUNICATION", "REMARKS"]);
    const rows = within(table).getAllByRole("row").slice(1);
    expect(within(rows[0]).getByText("01")).toBeTruthy();
    expect(within(rows[0]).getByText("SO-4812/10")).toBeTruthy();
    expect(within(rows[0]).getByText("Open")).toBeTruthy();
    expect(within(rows[0]).getByText("3 Weeks")).toBeTruthy();
    expect(within(rows[0]).getByText("Sent W25")).toBeTruthy();
    expect(within(rows[0]).getByText("Shopfloor")).toBeTruthy();
    expect(screen.getByText("Showing 1-3 of 3")).toBeTruthy();
  });

  it("lists lines within grace greyed with a Not counted note", async () => {
    planningBackend(planner());
    renderApp("/planning/delays");
    const table = await screen.findByRole("table", { name: "Detailed delay register" });
    const grey = within(table).getByRole("row", { name: /SO-5011/ });
    expect(grey.className).toContain("is-notcounted");
    expect(within(grey).getByText("Not counted (within 1 week)")).toBeTruthy();
    expect(within(grey).getByText("0.7 Weeks")).toBeTruthy();
    expect(within(grey).getByText("18 Sep 26")).toBeTruthy();
    expect(within(grey).getByText("Shipped")).toBeTruthy();
  });

  it("flags a line without a reason", async () => {
    planningBackend(planner());
    renderApp("/planning/delays");
    const table = await screen.findByRole("table", { name: "Detailed delay register" });
    const row = within(table).getByRole("row", { name: /SO-4905/ });
    const select = within(row).getByLabelText("Delay reason for SO-4905 line 01");
    expect(select.className).toContain("is-missing");
    expect(select.value).toBe("");
  });

  it("changing a filter waits for Apply Filters", async () => {
    const server = planningBackend(planner());
    renderApp("/planning/delays");
    const user = userEvent.setup();
    await screen.findByRole("table", { name: "Detailed delay register" });
    const before = calls(server, "/api/planning/delays?").length;
    await user.selectOptions(screen.getByLabelText("DELAY REASON"), "raw-material");
    await user.selectOptions(screen.getByLabelText("CURRENT STATUS"), "open");
    expect(calls(server, "/api/planning/delays?").length).toBe(before);
    expect(where()).not.toContain("reason=");
    await user.click(screen.getByRole("button", { name: "Apply Filters" }));
    await waitFor(() => expect(last(server, "/api/planning/delays?").path).toContain("reason=raw-material"));
    expect(last(server, "/api/planning/delays?").path).toContain("status=open");
    expect(where()).toContain("reason=raw-material");
  });

  it("the bell's link opens the page filtered to No reason", async () => {
    const server = planningBackend(planner());
    renderApp("/planning/delays?reason=none&status=open");
    await screen.findByRole("table", { name: "Detailed delay register" });
    expect(screen.getByLabelText("DELAY REASON").value).toBe("none");
    expect(screen.getByLabelText("CURRENT STATUS").value).toBe("open");
    expect(last(server, "/api/planning/delays?").path).toContain("reason=none");
  });

  it("assigning a reason saves it and refreshes the KPIs, chart and bell without a page reload", async () => {
    const server = planningBackend(planner(), patchRoute("SO-4905/01/1", { line: delays().items[2] && { ...delays().items[2], delayReason: "raw-material", delayReasonLabel: "Raw material", version: 1 } }));
    renderApp("/planning/delays");
    const user = userEvent.setup();
    const select = await screen.findByLabelText("Delay reason for SO-4905 line 01");
    const delayCalls = calls(server, "/api/planning/delays?").length;
    const contextCalls = calls(server, "/api/planning/context").length;
    await user.selectOptions(select, "raw-material");
    await waitFor(() => expect(server.callsTo("PATCH /api/planning/lines/SO-4905/01/1")).toHaveLength(1));
    expect(server.callsTo("PATCH /api/planning/lines/SO-4905/01/1")[0].body).toEqual({ expectedVersion: 0, delayReason: "raw-material" });
    await waitFor(() => expect(calls(server, "/api/planning/delays?").length).toBeGreaterThan(delayCalls));
    await waitFor(() => expect(calls(server, "/api/planning/context").length).toBeGreaterThan(contextCalls));
  });

  it("Mark as sent stores the current week", async () => {
    const saved = { ...delays().items[2], communicatedWeek: "W26", version: 1 };
    let done = false;
    const server = planningBackend(planner(), {
      ...patchRoute("SO-4905/01/1", () => { done = true; return { line: saved }; }),
      "GET /api/planning/delays": () => (done ? { ...delays(), items: [delays().items[0], delays().items[1], saved] } : delays()),
    });
    renderApp("/planning/delays");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Mark as sent for SO-4905 line 01" }));
    await waitFor(() => expect(server.callsTo("PATCH /api/planning/lines/SO-4905/01/1")).toHaveLength(1));
    expect(server.callsTo("PATCH /api/planning/lines/SO-4905/01/1")[0].body).toEqual({ expectedVersion: 0, communicated: true });
    expect(await screen.findByText("Sent W26")).toBeTruthy();
  });

  it("is read-only for a persona without delay-edit", async () => {
    planningBackend(head());
    renderApp("/planning/delays");
    const table = await screen.findByRole("table", { name: "Detailed delay register" });
    expect(within(table).queryAllByRole("combobox")).toHaveLength(0);
    expect(within(table).queryByRole("button", { name: /Mark as sent/ })).toBeNull();
    expect(within(table).getByText("Design hold")).toBeTruthy();
  });

  it("the chart is announced per category and can be shown as a table", async () => {
    planningBackend(planner());
    renderApp("/planning/delays");
    const user = userEvent.setup();
    const chart = await screen.findByRole("region", { name: /Delay Reason Distribution/ });
    expect(within(chart).getByLabelText("Design: 14 delays, 70%")).toBeTruthy();
    expect(within(chart).getByLabelText("Raw Material: 6 delays, 30%")).toBeTruthy();
    await user.click(within(chart).getByRole("button", { name: "Show as table" }));
    const table = within(chart).getByRole("table");
    expect(within(table).getByRole("row", { name: /Design 14 70%/ })).toBeTruthy();
    await user.click(within(chart).getByRole("button", { name: "Show as chart" }));
    expect(within(chart).queryByRole("table")).toBeNull();
  });

  it("empty and error states", async () => {
    planningBackend(planner(), { "GET /api/planning/delays": { ...delays(), items: [], total: 0 } });
    renderApp("/planning/delays");
    expect(await screen.findByText("No delays match these filters.")).toBeTruthy();
    globalThis.fetch = undefined;
    planningBackend(planner(), { "GET /api/planning/delays": { status: 502, body: { detail: "SAP error (500): boom" } } });
    renderApp("/planning/delays");
    expect((await screen.findAllByText("SAP error (500): boom")).length).toBeGreaterThan(0);
  });
});

// ----------------------------------------------------------------------------------------- Delays by customer
describe("Email buttons on the department pages", () => {
  it("Planning Week update has the spreadsheet's month and quarter email buttons; they send for the department", async () => {
    const server = mmpBackend({ "POST /api/planning/email-summary": { message: "Summary sent to you@example.com", recipients: ["you@example.com"] } });
    renderApp("/planning/sales-plan");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: /Email plan for current month/ }));
    expect(await screen.findByText("Summary sent to you@example.com")).toBeTruthy();
    const month = last(server, "/api/planning/email-summary").body;
    expect(month).toEqual({ screen: "sales-plan", kind: "month", filters: { division: "MMP", customer: "", q: "", overdue: false, sort: "salesOrder:asc", month: "2026-09" } });
    await user.click(screen.getByRole("button", { name: /Email plan for quarter/ }));
    await waitFor(() => expect(calls(server, "/api/planning/email-summary")).toHaveLength(2));
    expect(last(server, "/api/planning/email-summary").body).toEqual({ screen: "sales-plan", kind: "quarter", filters: { division: "MMP", customer: "", q: "", overdue: false, sort: "salesOrder:asc" } });
  });

  it("Planning Week update sends its filters (search, overdue, sort, month) with the email", async () => {
    const server = mmpBackend({ "POST /api/planning/email-summary": { message: "Sent to you@example.com with the PDF attached", recipients: ["you@example.com"] } });
    renderApp("/planning/sales-plan?q=steel&overdue=1&sort=value:desc&month=all");
    await userEvent.setup().click(await screen.findByRole("button", { name: /Email plan for current month/ }));
    expect(await screen.findByText("Sent to you@example.com with the PDF attached")).toBeTruthy();
    expect(last(server, "/api/planning/email-summary").body).toEqual({ screen: "sales-plan", kind: "month", filters: { division: "MMP", customer: "", q: "steel", overdue: true, sort: "value:desc" } });
  });

  it("Delay has Email delay report, sending its screen and filters, and shows the confirmation", async () => {
    const server = mmpBackend({ "POST /api/planning/email-summary": { message: "Sent to you@example.com with the PDF attached", recipients: ["you@example.com"] } });
    renderApp("/planning/delays?customer=Acme&reason=none&status=open&q=SO");
    await userEvent.setup().click(await screen.findByRole("button", { name: /Email delay report/ }));
    expect(await screen.findByText("Sent to you@example.com with the PDF attached")).toBeTruthy();
    const body = last(server, "/api/planning/email-summary").body;
    expect(body).toMatchObject({ screen: "delays", kind: "month" });
    expect(body.filters).toMatchObject({ division: "MMP", customer: "Acme", reason: "none", status: "open", q: "SO" });
    expect(body.filters).toHaveProperty("fy");
  });

  it("a persona without email-reports sees no email buttons", async () => {
    planningBackend(planner({ capabilities: ["plan-edit"] }));
    renderApp("/planning/sales-plan");
    await screen.findByRole("heading", { name: /^Planning Week update/ });
    expect(screen.queryByRole("button", { name: /Email plan/ })).toBeNull();
  });

  it("Delay shows no email button without email-reports", async () => {
    planningBackend(planner({ capabilities: ["delay-edit"] }));
    renderApp("/planning/delays");
    await screen.findByRole("heading", { name: /^Delay/ });
    expect(screen.queryByRole("button", { name: /Email delay report/ })).toBeNull();
  });
});
