// @vitest-environment jsdom
// Column filters and sorting on every table (client, 3 Dec 2026: the same Excel-like filter on every column).
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { fakeServer } from "../test/fakeServer.js";
import { resetPhone, setPhone } from "../test/phone.js";
import { FrozenOrders } from "./plans.jsx";

const line = (n, customer, value, date, status = "Open") => ({
  lineId: `L${n}`, salesOrder: `130${n}`, item: "10", scheduleLine: 1, customerName: customer, divisionLabel: n % 2 ? "MPD" : "UNC",
  material: `M${n}`, product: `Product ${n}`, customerPo: "", statusPill: { tone: "blue", label: status }, status, qty: n, openQty: n,
  frozenValue: value, customerDeliveryDate: date, plannedFy: 2026, plannedWeek: 46 + n, plannedWeekDisplay: `W${46 + n} 2026`,
  plannedMonth: n <= 2 ? "2026-11" : "2026-12", remarks: "",
});
const ORDERS = {
  label: "Dec 26", month: "2026-12", months: [{ month: "2026-12", label: "Dec 26" }], frozen: true, count: 4, missing: 0,
  total: { orderQty: 10, openQty: 10, value: 1000 },
  rows: [line(1, "Metso India Private Limited", 100, "2026-12-05"), line(2, "Tata Steel", 400, "2026-12-20", "Ready"),
    line(3, "Metso India Private Limited", 300, "2027-01-04"), line(4, "Larsen & Toubro", 200, "2026-12-11")],
};
const view = (onExport = vi.fn()) => render(<FrozenOrders orders={ORDERS} month="" onMonth={() => {}} onExport={onExport} exporting={false} />);
const bodyRows = () => within(screen.getByRole("region", { name: "Frozen orders, scrollable" })).getAllByRole("row").slice(1, -1);
const customers = () => bodyRows().map((r) => r.querySelectorAll("td")[3].textContent);

afterEach(() => { resetPhone(); try { window.localStorage.clear(); } catch { /* none */ } });

describe("management table filters", () => {
  it("sorts by value, highest first then lowest first", () => {
    view();
    const price = screen.getByRole("button", { name: "Total Price (₹)" });
    fireEvent.click(price);
    expect(bodyRows().map((r) => r.querySelectorAll("td")[11].textContent)).toEqual(["₹400", "₹300", "₹200", "₹100"].map((v) => expect.stringContaining(v.slice(1))));
    expect(price.closest("th").getAttribute("aria-sort")).toBe("descending");
    fireEvent.click(price);
    expect(price.closest("th").getAttribute("aria-sort")).toBe("ascending");
    expect(bodyRows()[0].querySelectorAll("td")[11].textContent).toContain("100");
  });

  it("searches the customer list and shows only the chosen customer, with the totals of those lines", async () => {
    const user = userEvent.setup();
    view();
    await user.click(screen.getByRole("button", { name: "Filter Customer" }));
    const pop = screen.getByRole("dialog", { name: "Filter Customer" });
    await user.type(within(pop).getByRole("searchbox"), "metso");
    // Like Excel (client, 1 Dec 2026): the search ticks exactly the matching values; a "Select all" box comes first
    const boxes = within(pop).getAllByRole("checkbox");
    expect(boxes).toHaveLength(2);
    expect(within(pop).getByRole("checkbox", { name: "(Select all search results)" }).checked).toBe(true);
    const metso = within(pop).getByRole("checkbox", { name: /Metso India/ });
    expect(metso.checked).toBe(true);
    expect(pop.textContent).toContain("2");  // its line count
    await user.click(within(pop).getByRole("button", { name: "Done" }));
    expect(customers()).toEqual(["Metso India Private Limited", "Metso India Private Limited"]);
    expect(screen.getByRole("status").textContent).toContain("2 of 4 lines");
    expect(screen.getByRole("button", { name: "Filter Customer (filtered)" })).toBeTruthy();
    expect(screen.getByText("Total (2 lines)")).toBeTruthy();
  });

  it("starts with every value ticked, unticking hides those rows, and Clear all filters brings every line back", async () => {
    const user = userEvent.setup();
    view();
    expect(screen.getByRole("button", { name: /Clear all filters/ }).disabled).toBe(true);
    await user.click(screen.getByRole("button", { name: "Filter Customer" }));
    const pop = screen.getByRole("dialog", { name: "Filter Customer" });
    const boxes = within(pop).getAllByRole("checkbox");
    expect(boxes.every((b) => b.checked)).toBe(true);  // (Select all) and every customer
    await user.click(within(pop).getByRole("checkbox", { name: /Tata Steel/ }));
    expect(within(pop).getByRole("checkbox", { name: "(Select all)" }).checked).toBe(false);
    expect(customers()).not.toContain("Tata Steel");
    await user.click(within(pop).getByRole("button", { name: "Done" }));
    // the next column's list offers only the values the other filters leave (as in Excel)
    await user.click(screen.getByRole("button", { name: "Filter SO Release Status" }));
    const status = screen.getByRole("dialog", { name: "Filter SO Release Status" });
    expect(within(status).queryByRole("checkbox", { name: /Ready/ })).toBeNull();
    await user.click(within(status).getByRole("checkbox", { name: "(Select all)" }));
    expect(screen.getByText("No rows match the filters.")).toBeTruthy();  // nothing ticked: no line
    await user.click(within(status).getByRole("button", { name: "Done" }));
    await user.click(screen.getByRole("button", { name: "Clear all filters (2)" }));
    expect(bodyRows()).toHaveLength(4);
    expect(screen.getByRole("button", { name: /Clear all filters/ }).disabled).toBe(true);
  });

  it("every column sorts and filters, and a blank value is listed as (Blanks)", async () => {
    const user = userEvent.setup();
    view();
    const heads = screen.getAllByRole("columnheader");
    expect(heads).toHaveLength(16);
    for (const th of heads) {
      expect(th.getAttribute("aria-sort")).toBeTruthy();
      expect(within(th).getByRole("button", { name: /^Filter / })).toBeTruthy();
    }
    await user.click(screen.getByRole("button", { name: "Filter Customer PO Number" }));
    expect(within(screen.getByRole("dialog", { name: "Filter Customer PO Number" })).getByRole("checkbox", { name: /\(Blanks\)/ })).toBeTruthy();
  });

  it("exports exactly the rows shown while filtered, and the full page export otherwise", async () => {
    const user = userEvent.setup();
    const server = fakeServer({ "POST /api/planning/table-xlsx": { blobBody: "xlsx", blobType: "application/vnd.ms-excel" } });
    URL.createObjectURL = vi.fn(() => "blob:x"); URL.revokeObjectURL = vi.fn();
    const onExport = vi.fn();
    view(onExport);
    await user.click(screen.getByRole("button", { name: "Excel" }));
    expect(onExport).toHaveBeenCalledTimes(1);
    await user.click(screen.getByRole("button", { name: "Filter Division" }));
    await user.click(within(screen.getByRole("dialog", { name: "Filter Division" })).getByRole("checkbox", { name: /UNC/ }));  // untick UNC
    await user.click(screen.getByRole("button", { name: "Done" }));
    await user.click(screen.getByRole("button", { name: "Excel" }));
    await waitFor(() => expect(server.callsTo("POST /api/planning/table-xlsx")).toHaveLength(1));
    const body = server.callsTo("POST /api/planning/table-xlsx")[0].body;
    expect(body.columns[0]).toBe("SO Number");
    expect(body.rows.map((r) => r[0])).toEqual(["1301", "1303"]);  // the MPD lines, in the order shown (delivery date)
    expect(onExport).toHaveBeenCalledTimes(1);
  });

  it("opens the filter as a bottom sheet on a phone", async () => {
    setPhone(true);
    const user = userEvent.setup();
    view();
    await user.click(screen.getByRole("button", { name: "Filter Customer" }));
    const sheet = screen.getByRole("dialog", { name: "Filter Customer" });
    expect(sheet.className).toContain("sheet");
  });

  it("clearing the search brings back the earlier ticks", async () => {
    const user = userEvent.setup();
    view();
    await user.click(screen.getByRole("button", { name: "Filter Customer" }));
    const pop = screen.getByRole("dialog", { name: "Filter Customer" });
    const box = within(pop).getByRole("searchbox");
    await user.type(box, "metso");
    expect(customers()).toEqual(["Metso India Private Limited", "Metso India Private Limited"]);
    await user.clear(box);
    expect(bodyRows()).toHaveLength(4);  // nothing was ticked before the search
  });

  it("resizes a column with the keyboard and keeps the width; hides a column from the table and the export", async () => {
    const user = userEvent.setup();
    const { unmount } = view();
    const handle = screen.getByRole("separator", { name: "Resize Customer" });
    handle.focus();
    await user.keyboard("{ArrowRight}");
    const w = Number(handle.getAttribute("aria-valuenow"));
    expect(w).toBeGreaterThan(0);
    unmount();
    view();
    expect(Number(screen.getByRole("separator", { name: "Resize Customer" }).getAttribute("aria-valuenow"))).toBe(w);
    await user.click(screen.getByRole("button", { name: /^Columns/ }));
    await user.click(within(screen.getByRole("dialog", { name: "Show or hide columns" })).getByRole("checkbox", { name: "Customer" }));
    expect(screen.getByRole("button", { name: /^Columns \(1 hidden\)/ })).toBeTruthy();
    // a hidden column is not drawn at all (works in every browser, Safari included)
    expect(screen.queryByRole("separator", { name: "Resize Customer" })).toBeNull();
    expect(customers()).not.toContain("Metso India Private Limited");
    await user.click(screen.getByRole("button", { name: "Reset" }));
    expect(screen.getByRole("separator", { name: "Resize Customer" })).toBeTruthy();
  });

  it("Customer Delivery Date and Planned Week use the checkbox list; Planned Month keeps the calendar (client, 3 Dec 2026)", async () => {
    const user = userEvent.setup();
    view();
    await user.click(screen.getByRole("button", { name: "Filter Customer Delivery Date" }));
    let pop = screen.getByRole("dialog", { name: "Filter Customer Delivery Date" });
    // every date, in date order, as in Excel
    expect(within(pop).getAllByRole("checkbox").map((b) => b.closest("label").querySelector("span").textContent))
      .toEqual(["(Select all)", "05 Dec 2026", "11 Dec 2026", "20 Dec 2026", "04 Jan 2027"]);
    await user.click(within(pop).getByRole("checkbox", { name: /04 Jan 2027/ }));
    expect(customers()).toEqual(["Metso India Private Limited", "Larsen & Toubro", "Tata Steel"]);
    await user.click(within(pop).getByRole("button", { name: "Done" }));
    await user.click(screen.getByRole("button", { name: /Clear all filters/ }));
    await user.click(screen.getByRole("button", { name: "Filter Planned Week" }));
    pop = screen.getByRole("dialog", { name: "Filter Planned Week" });
    expect(within(pop).getAllByRole("checkbox").map((b) => b.closest("label").querySelector("span").textContent))
      .toEqual(["(Select all)", "W47 2026", "W48 2026", "W49 2026", "W50 2026"]);
    // hovering a week shows the dates it covers (client, 3 Dec 2026)
    expect(within(pop).getByRole("checkbox", { name: /W50 2026/ }).closest("label").getAttribute("title")).toBe("W50 2026: 7 Dec — 13 Dec 2026");
    await user.click(within(pop).getByRole("button", { name: "Done" }));
    // Planned Month: year, then month; "Not planned" leaves nothing here
    await user.click(screen.getByRole("button", { name: "Filter Planned Month" }));
    pop = screen.getByRole("dialog", { name: "Filter Planned Month" });
    expect(within(pop).queryByRole("checkbox")).toBeNull();
    await user.selectOptions(within(pop).getByRole("combobox", { name: "Year" }), "2026");
    await user.click(within(pop).getByRole("button", { name: "Nov" }));
    expect(bodyRows()).toHaveLength(2);
    await user.click(screen.getByRole("button", { name: "Filter Planned Month (filtered)" }));
    await user.click(within(screen.getByRole("dialog", { name: "Filter Planned Month" })).getByRole("button", { name: "Not planned" }));
    expect(screen.getByText("No rows match the filters.")).toBeTruthy();
  });

});
