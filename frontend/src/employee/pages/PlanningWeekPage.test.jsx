// @vitest-environment jsdom
import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { setAuthMode, setUnauthorizedHandler } from "../../api/client.js";
import { context, employeePlanner, planningBackend } from "../../test/planningFixtures.js";
import { renderApp } from "../../test/render.jsx";
import { designContext, designOpening, designPlanning } from "../fixtures.js";

beforeEach(() => { setAuthMode("demo"); setUnauthorizedHandler(null); globalThis.fetch = undefined; });

function open(extra = {}, ctx = {}) {
  const server = planningBackend(employeePlanner(), {
    "GET /api/planning/opening": designOpening(), "GET /api/planning/context": designContext(ctx), "GET /api/planning/lines": designPlanning(), ...extra,
  });
  renderApp("/planning/sales-plan");
  return server;
}
const table = async () => within(await screen.findByRole("table", { name: "Sales Order Details", hidden: true }));
const last = (server) => server.calls.filter((c) => c.path.startsWith("/api/planning/lines")).at(-1);

describe("Employee Planning Week Update", () => {
  it("shows the heading, the card title and the 15 columns in the design's order", async () => {
    open();
    expect(await screen.findByRole("heading", { name: "Planning Week Update" })).toBeTruthy();
    expect(screen.getByText("View and manage sales orders, planning weeks and workflow status.")).toBeTruthy();
    const t = await table();
    await t.findByText("SO-000123");
    expect(t.getAllByRole("columnheader").map((h) => h.textContent)).toEqual([
      "SO Number", "Line Item", "Sch Line", "Customer", "Material Code", "Description", "Customer PO Number", "SO Release Status", "Order Qty",
      "Open Qty", "Total Price (₹)", "Customer Delivery Date", "Planned Week", "Planned Month", "Remarks"]);
    expect(screen.getByRole("button", { name: /Export to Excel/ })).toBeTruthy();
  });

  it("sorts by Customer Delivery Date in the browser, oldest first, then newest first", async () => {
    open();
    const user = userEvent.setup();
    const t = await table();
    await t.findByText("SO-000123");
    const head = t.getByRole("columnheader", { name: /Customer Delivery Date/ });
    expect(head.getAttribute("aria-sort")).toBe("none");
    await user.click(within(head).getByRole("button", { name: /^Customer Delivery Date/ }));
    expect(head.getAttribute("aria-sort")).toBe("ascending");
    await user.click(within(head).getByRole("button", { name: /^Customer Delivery Date/ }));
    expect(head.getAttribute("aria-sort")).toBe("descending");
  });

  it("shows each line's values and the totals of the lines in view", async () => {
    open();
    const t = await table();
    const first = (await t.findByText("SO-000123")).closest("tr");
    for (const text of ["10", "0010", "ABC Industries", "MAT-1001", "Hydraulic Cylinder", "PO-45872", "1,000", "200", "₹2,50,000", "4-Jan-2027", "Jan 2027"]) {
      expect(first.textContent).toContain(text);
    }
    expect(first.querySelector(".e-pill").value).toBe("released"); // the status is a select for a planner
    const foot = t.getByText("Total").closest("tr");
    expect(foot.textContent).toContain("9,400"); expect(foot.textContent).toContain("2,800"); expect(foot.textContent).toContain("₹34,45,000");
  });

  it("colours the release status pills", async () => {
    open();
    const t = await table();
    await t.findByText("SO-000123");
    const pills = [...document.querySelectorAll(".e-grid-row .e-pill, .e-grid-row select.e-pill")];
    expect(pills.map((p) => p.className.match(/is-(\w+)/)[1])).toEqual(["green", "blue", "amber", "green", "blue", "green"]);
  });

  it("every column sorts and has the same Excel-like filter, with Clear all filters and Columns", async () => {
    open();
    const t = await table();
    await t.findByText("SO-000123");
    const heads = t.getAllByRole("columnheader");
    expect(heads).toHaveLength(15);
    for (const th of heads) {
      expect(th.getAttribute("aria-sort")).toBeTruthy();
      expect(within(th).getByRole("button", { name: /^Filter / })).toBeTruthy();
    }
    expect(document.querySelector(".e-grid-filters")).toBeNull();  // no more filter boxes under the headings
    expect(screen.getByRole("button", { name: /Clear all filters/ }).disabled).toBe(true);
    expect(screen.getByRole("button", { name: /^Columns/ })).toBeTruthy();
  });

  it("filters Customer and release status in the browser; the totals follow and Clear all filters brings every line back", async () => {
    const server = open();
    const user = userEvent.setup();
    const t = await table();
    await t.findByText("SO-000123");
    const before = server.calls.filter((c) => c.path.startsWith("/api/planning/lines")).length;
    await user.click(screen.getByRole("button", { name: "Filter Customer" }));
    await user.type(within(screen.getByRole("dialog", { name: "Filter Customer" })).getByRole("searchbox"), "ABC");
    expect(document.querySelectorAll(".e-grid-row")).toHaveLength(1);
    expect(t.getByText("Total").closest("tr").textContent).toContain("₹2,50,000");
    await user.click(screen.getByRole("button", { name: "Done" }));
    await user.click(screen.getByRole("button", { name: "Clear all filters (1)" }));
    expect(document.querySelectorAll(".e-grid-row")).toHaveLength(6);
    await user.click(screen.getByRole("button", { name: "Filter SO Release Status" }));
    const pop = screen.getByRole("dialog", { name: "Filter SO Release Status" });
    expect(within(pop).getAllByRole("checkbox").map((b) => b.closest("label").querySelector("span").textContent))
      .toEqual(["(Select all)", "Hold", "In Process", "Released"]);  // every value in the column
    await user.click(within(pop).getByRole("checkbox", { name: /Released/ }));  // untick, as in Excel
    expect(document.querySelectorAll(".e-grid-row")).toHaveLength(3);
    expect(server.calls.filter((c) => c.path.startsWith("/api/planning/lines")).length).toBe(before);  // no new request
    expect(new URLSearchParams(last(server).path.split("?")[1]).get("month")).toBe("all");
  });

  it("Planned Week and Customer Delivery Date use the checkbox list; Planned Month keeps the calendar (client, 3 Dec 2026)", async () => {
    open();
    const user = userEvent.setup();
    await (await table()).findByText("SO-000123");
    await user.click(screen.getByRole("button", { name: "Filter Planned Week" }));
    let pop = screen.getByRole("dialog", { name: "Filter Planned Week" });
    expect(within(pop).getByRole("checkbox", { name: /W40 2026/ })).toBeTruthy();
    await user.click(within(pop).getByRole("button", { name: "Done" }));
    await user.click(screen.getByRole("button", { name: "Filter Customer Delivery Date" }));
    pop = screen.getByRole("dialog", { name: "Filter Customer Delivery Date" });
    await user.click(within(pop).getByRole("checkbox", { name: /4-Jan-2027/ }));  // untick the only date
    expect(document.querySelectorAll(".e-grid-row")).toHaveLength(0);
    await user.click(within(pop).getByRole("button", { name: "Done" }));
    await user.click(screen.getByRole("button", { name: /Clear all filters/ }));
    await user.click(screen.getByRole("button", { name: "Filter Planned Month" }));
    pop = screen.getByRole("dialog", { name: "Filter Planned Month" });
    expect(within(pop).queryByRole("checkbox")).toBeNull();
    await user.selectOptions(within(pop).getByRole("combobox", { name: "Year" }), "2027");
    await user.click(within(pop).getByRole("button", { name: "Jan" }));
    expect(document.querySelectorAll(".e-grid-row")).toHaveLength(6);
  });


  it("every column can be dragged wider or narrower and the table scrolls sideways (client, 3 Dec 2026)", async () => {
    open();
    const user = userEvent.setup();
    const t = await table();
    await t.findByText("SO-000123");
    expect(t.getAllByRole("separator")).toHaveLength(15);
    const handle = t.getByRole("separator", { name: "Resize Customer" });
    const before = Number(document.querySelectorAll("col")[3].style.width.replace("px", ""));
    handle.focus();
    await user.keyboard("{ArrowRight}");
    expect(Number(document.querySelectorAll("col")[3].style.width.replace("px", ""))).toBe(before + 16);
    const grid = document.querySelector(".e-grid");
    expect(grid.style.width).toBe(grid.style.minWidth);  // as wide as its columns: wider than the card scrolls inside it
  });

  it("loads every line 100 at a time, then draws 100 more rows as the scroll nears the end", async () => {
    const many = (page) => ({ ...designPlanning(), total: 220, page, items: Array.from({ length: page === 3 ? 20 : 100 }, (_, i) => ({ ...designPlanning().items[0], lineId: `X${page}-${i}`, salesOrder: `SO-${page}-${String(i).padStart(3, "0")}` })) });
    const server = open({ "GET /api/planning/lines": (call) => many(Number(new URL(call.path, "http://x").searchParams.get("page"))) });
    await screen.findByText("SO-1-000");
    await waitFor(() => expect(server.calls.filter((c) => c.path.startsWith("/api/planning/lines")).length).toBe(3));
    expect(new URL(last(server).path, "http://x").searchParams.get("pageSize")).toBe("100");
    expect(document.querySelectorAll(".e-grid-row").length).toBe(100);
    const scroller = document.querySelector(".e-grid-scroll");
    Object.defineProperty(scroller, "scrollHeight", { configurable: true, value: 1000 });
    Object.defineProperty(scroller, "clientHeight", { configurable: true, value: 500 });
    scroller.scrollTop = 450;
    await act(async () => { scroller.dispatchEvent(new Event("scroll", { bubbles: true })); });
    expect(document.querySelectorAll(".e-grid-row").length).toBe(200);
    await act(async () => { scroller.dispatchEvent(new Event("scroll", { bubbles: true })); });
    expect(document.querySelectorAll(".e-grid-row").length).toBe(220);
    expect(screen.getByText("Total").closest("tr").textContent).toContain("2,20,000");  // order qty of all 220 lines
  });

  it("Customer and Planned Month are read-only; Planned Week, status and remarks are editable", async () => {
    open();
    const t = await table();
    const first = (await t.findByText("SO-000123")).closest("tr");
    expect(within(first).queryAllByRole("combobox").map((c) => c.getAttribute("aria-label"))).toEqual([
      "Status of SO-000123 line 10", "Planned week of SO-000123 line 10", "Remarks of SO-000123 line 10"]);
    expect(within(first).getByRole("combobox", { name: /Remarks of SO-000123/ })).toBeTruthy();
    expect(within(first).getByText("ABC Industries").closest("td").querySelector("input,select,button")).toBeNull();
    expect(first.querySelector(".e-month").closest("td").querySelector("input,select,button")).toBeNull();
  });

  it("saves a new planned week and shows the saved line", async () => {
    const server = open({ "PATCH /api/planning/lines/SO-000123/10/0010": (call) => ({ line: { ...designPlanning().items[0], version: 1, plannedWeek: call.body.plannedWeek, plannedWeekLabel: `W${call.body.plannedWeek}` } }) });
    const first = (await (await table()).findByText("SO-000123")).closest("tr");
    await userEvent.setup().selectOptions(within(first).getByLabelText(/Planned week of/), "2026-45");
    await waitFor(() => expect(server.calls.some((c) => c.method === "PATCH")).toBe(true));
    const patch = server.calls.find((c) => c.method === "PATCH");
    expect(patch.body).toMatchObject({ expectedVersion: 0, plannedFy: 2026, plannedWeek: 45 });
    expect(await within(first).findByText("Saved")).toBeTruthy();
  });

  it("Remarks is a dropdown of the nine options in order; picking one saves it, and the empty choice clears it", async () => {
    const server = open({ "PATCH /api/planning/lines/SO-000124/20/0010": (call) => ({ line: { ...designPlanning().items[1], version: 1, remarks: call.body.remarks } }) });
    const second = (await (await table()).findByText("SO-000124")).closest("tr");
    const box = within(second).getByRole("combobox", { name: /Remarks of/ });
    expect([...box.options].map((o) => o.textContent)).toEqual(["Select remark", "Design Release Pending", "Process Release Pending", "RM Pending", "In Process",
      "Under Assembly", "Under Painting", "Ready", "Hold", "Under Final Inspection"]);
    const user = userEvent.setup();
    await user.selectOptions(box, "Under Assembly");
    await waitFor(() => expect(server.calls.find((c) => c.method === "PATCH")?.body).toMatchObject({ remarks: "Under Assembly" }));
    expect(await within(second).findByText("Saved")).toBeTruthy();
    await user.selectOptions(box, "");
    await waitFor(() => expect(server.calls.filter((c) => c.method === "PATCH").at(-1).body).toMatchObject({ remarks: "" }));
  });

  it("an old free-text remark stays visible as '<text> (old)' until a new value is picked", async () => {
    const rows = designPlanning();
    rows.items[1] = { ...rows.items[1], remarks: "awaiting drawing" };
    open({ "GET /api/planning/lines": rows });
    const second = (await (await table()).findByText("SO-000124")).closest("tr");
    const box = within(second).getByRole("combobox", { name: /Remarks of/ });
    expect(box.value).toBe("awaiting drawing");
    expect(within(box).getByRole("option", { name: "awaiting drawing (old)" })).toBeTruthy();
  });

  it("sorts by Total Price from its heading, highest first then lowest first", async () => {
    open();
    const user = userEvent.setup();
    const t = await table();
    await t.findByText("SO-000123");
    const head = t.getByRole("columnheader", { name: /Total Price/ });
    const firstSo = () => document.querySelector(".e-grid-row td").textContent;
    await user.click(within(head).getByRole("button", { name: /^Total Price/ }));
    expect(firstSo()).toBe("SO-000124");  // ₹8,75,000
    expect(head.getAttribute("aria-sort")).toBe("descending");
    await user.click(within(head).getByRole("button", { name: /^Total Price/ }));
    expect(firstSo()).toBe("SO-000123");  // ₹2,50,000
  });

  it("shows the server's message when a save fails (conflict) and puts the colleague's line back", async () => {
    const current = { ...designPlanning().items[0], version: 3, plannedWeek: 41, plannedWeekLabel: "W41" };
    open({ "PATCH /api/planning/lines/SO-000123/10/0010": { status: 409, body: { detail: { message: "Changed by Gus.", current } } } });
    const first = (await (await table()).findByText("SO-000123")).closest("tr");
    await userEvent.setup().selectOptions(within(first).getByLabelText(/Planned week of/), "2026-45");
    expect(await within(first).findByRole("alert")).toBeTruthy();
    expect(within(first).getByLabelText(/Planned week of/).value).toBe("2026-41");
  });

  it("locks a frozen week and does not let it change", async () => {
    const rows = designPlanning();
    rows.items[0] = { ...rows.items[0], locked: true };
    open({ "GET /api/planning/lines": rows });
    const first = (await (await table()).findByText("SO-000123")).closest("tr");
    expect(within(first).queryByLabelText(/Planned week of/)).toBeNull();
    expect(first.textContent).toContain("(locked)");
  });

  it("without plan-edit the table is read-only", async () => {
    open({}, { capabilities: ["email-reports"] });
    const first = (await (await table()).findByText("SO-000123")).closest("tr");
    expect(within(first).queryAllByRole("combobox")).toHaveLength(0);
    expect(within(first).queryByRole("textbox")).toBeNull();
  });

  it("says Not in SAP yet for a missing customer PO", async () => {
    const rows = designPlanning();
    rows.items[0] = { ...rows.items[0], customerPo: null, unavailableFields: ["customerPo"] };
    open({ "GET /api/planning/lines": rows });
    const first = (await (await table()).findByText("SO-000123")).closest("tr");
    expect(first.textContent).toContain("Not in SAP yet");
  });

  it("Export to Excel downloads the whole sheet, or exactly the rows shown while a filter is on", async () => {
    const server = open({
      "GET /api/planning/lines": (call) => (call.path.includes("format=xlsx") ? { blobBody: "xlsx", headers: { "Content-Disposition": 'attachment; filename="planning-week-update-all.xlsx"' } } : designPlanning()),
      "POST /api/planning/table-xlsx": { blobBody: "xlsx", blobType: "application/vnd.ms-excel" },
    });
    globalThis.URL.createObjectURL = vi.fn(() => "blob:x"); globalThis.URL.revokeObjectURL = vi.fn();
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    const user = userEvent.setup();
    await (await table()).findByText("SO-000123");
    await user.click(screen.getByRole("button", { name: /Export to Excel/ }));
    await waitFor(() => expect(server.calls.find((c) => c.path.includes("format=xlsx"))?.path).toContain("month=all"));
    await user.click(screen.getByRole("button", { name: "Filter Customer" }));
    await user.type(within(screen.getByRole("dialog", { name: "Filter Customer" })).getByRole("searchbox"), "ABC");
    await user.click(screen.getByRole("button", { name: "Done" }));
    await user.click(screen.getByRole("button", { name: /Export to Excel/ }));
    await waitFor(() => expect(server.calls.filter((c) => c.path === "/api/planning/table-xlsx")).toHaveLength(1));
    const body = server.calls.find((c) => c.path === "/api/planning/table-xlsx").body;
    expect(body.rows.map((r) => r[0])).toEqual(["SO-000123"]);
    expect(body.columns).toContain("Total Price (₹)");
    click.mockRestore();
  });

  it("shows an empty message and a retry on failure", async () => {
    open({ "GET /api/planning/lines": { ...designPlanning(), total: 0, items: [], totals: { orderQty: 0, openQty: 0, totalPrice: 0 } } });
    expect(await screen.findByText("No rows to show.")).toBeTruthy();
  });

  it("shows a retry when the table cannot load", async () => {
    let fail = true;
    open({ "GET /api/planning/lines": () => (fail ? { status: 500, body: { detail: "boom" } } : designPlanning()) });
    const retry = await screen.findByRole("button", { name: "Try again" });
    fail = false;
    await userEvent.setup().click(retry);
    expect(await screen.findByText("SO-000123")).toBeTruthy();
  });
});
