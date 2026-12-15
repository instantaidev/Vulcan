// @vitest-environment jsdom
// Management portal on a phone (change mobile-friendly-dashboards): top bar, drawer, filters sheet; tables stay tables and scroll both ways.
import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { setAuthMode, setUnauthorizedHandler } from "../api/client.js";
import { LOCAL_CONFIG, fakeServer } from "../test/fakeServer.js";
import { resetPhone, setPhone } from "../test/phone.js";
import F from "../test/managementFixtures.json";
import { renderApp } from "../test/render.jsx";

const SALES_VS_PLAN = {
  fy: 2026, fyLabel: "FY 26-27", planFrom: "2026-11",
  months: ["Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec", "Jan", "Feb", "Mar"].map((label, i) => ({
    month: `${i < 9 ? 2026 : 2027}-${String(((i + 3) % 12) + 1).padStart(2, "0")}`, label,
    invoiced: i <= 8 ? (i + 1) * 1e7 : null, planned: i >= 7 ? (i + 2) * 1e7 : null })),
};

function backend(extra = {}) {
  return fakeServer({
    "GET /api/auth/config": { ...LOCAL_CONFIG, audiences: ["employee", "management"],
      dataSources: [{ id: "simulated", label: "Simulated data", enabled: true }], defaultDataSource: "simulated" },
    "GET /api/auth/session": F.session, "GET /api/health": { ok: true, mode: "simulated" }, "GET /api/live/status": { enabled: false },
    "GET /api/planning/context": F.context, "GET /api/planning/overview": F.overview, "GET /api/planning/frozen-plan": F.frozen_plan,
    "GET /api/planning/sales-planning": F.sales_planning, "GET /api/planning/rolling": F.rolling, "GET /api/planning/sales-vs-plan": SALES_VS_PLAN, "GET /api/planning/delays/by-customer": F.delays,
    "GET /api/planning/delays/lines": (req) => {
      const offset = Number(new URL(req.path, "http://x").searchParams.get("offset") || 0);
      return { ...F.lines, offset, rows: F.lines.rows.map((r, i) => ({ ...r, lineId: `${r.lineId}#${offset + i}` })), total: 120 };
    },
    "GET /api/management/members": F.members, "GET /api/planning/search": F.search,
    "GET /api/planning/delays": { items: [], total: 0, page: 1, pageSize: 50 },
    "GET /api/me/preferences": { emailNotifications: true, dashboardAlerts: true, marketingUpdates: true },
    ...extra,
  });
}
const params = (server, endpoint) => server.calls.filter((c) => c.path.startsWith(`/api/planning/${endpoint}`)).map((c) => new URL(c.path, "http://x").searchParams);
const last = (server, endpoint) => params(server, endpoint).at(-1);

beforeEach(() => { setAuthMode("local"); setUnauthorizedHandler(null); setPhone(true); });
afterEach(resetPhone);

describe("Management top bar and menu on a phone", () => {
  it("search is an icon; tapping it expands the field, closing it brings the icons back", async () => {
    backend();
    renderApp("/planning/customer-delays");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Search orders and customers" }));
    const box = screen.getByRole("combobox", { name: "Search orders and customers" });
    expect(box.closest(".m-search").classList.contains("is-phone-open")).toBe(true);
    await user.click(screen.getByRole("button", { name: "Close search" }));
    expect(screen.queryByRole("combobox", { name: "Search orders and customers" })).toBeNull();
    expect(screen.getByRole("button", { name: "Search orders and customers" })).toBeTruthy();
  });

  it("the drawer opens with the menu button, moves focus into it, and Escape closes it", async () => {
    backend();
    renderApp("/planning/customer-delays");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Open the menu" }));
    const drawer = screen.getByRole("dialog", { name: "Menu" });
    expect(drawer.contains(document.activeElement)).toBe(true);
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog", { name: "Menu" })).toBeNull();
  });

  it("choosing a page closes the drawer", async () => {
    backend();
    renderApp("/planning/customer-delays");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Open the menu" }));
    await user.click(within(screen.getByRole("dialog", { name: "Menu" })).getByRole("link", { name: "Settings" }));
    expect(screen.queryByRole("dialog", { name: "Menu" })).toBeNull();
  });

  it("the data pill keeps an accessible text next to its dot", async () => {
    backend();
    renderApp("/planning/customer-delays");
    expect((await screen.findByText("Simulated data")).className).toContain("emp-sync-text");
  });
});

describe("Management filters on a phone", () => {
  it("one Filters button; the sheet applies Division on Apply, shows a chip, and the chip removes it", async () => {
    const server = backend();
    renderApp("/planning/sales-overview");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Filters" }));
    const sheet = within(screen.getByRole("dialog", { name: "Filters" }));
    const division = F.context.divisions[0];
    await user.click(sheet.getByRole("checkbox", { name: division.label }));
    expect(last(server, "overview").get("division")).toBeNull();                 // nothing sent before Apply
    await user.click(sheet.getByRole("button", { name: "Apply" }));
    await waitFor(() => expect(last(server, "overview").get("division")).toBe(division.id));
    expect(screen.getByRole("button", { name: "Filters (1)" })).toBeTruthy();
    await user.click(screen.getByRole("button", { name: new RegExp(`Remove filter ${division.label}`) }));
    await waitFor(() => expect(last(server, "overview").get("division")).toBeNull());
  });

  it("the page filter bar has no Export to Excel any more (client, 3 Dec 2026: each table has its own)", async () => {
    backend();
    renderApp("/planning/sales-overview");
    await screen.findByRole("button", { name: /^Filters/ });
    expect(screen.queryByRole("button", { name: /Export to Excel/ })).toBeNull();
  });

  it("Clear all removes every filter", async () => {
    const server = backend();
    renderApp("/planning/sales-overview?division=" + F.context.divisions[0].id);
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Filters (1)" }));
    await user.click(screen.getByRole("button", { name: "Clear all" }));
    await waitFor(() => expect(last(server, "overview").get("division")).toBeNull());
  });
});

describe("Management tables on a phone stay tables (client, 28 Nov 2026)", () => {
  it("Sales Planning is the full table in a scroll region, with every column and the totals row", async () => {
    backend();
    renderApp("/planning/sales-overview");
    const region = await screen.findByRole("region", { name: "Sales planning, scrollable" });
    const t = within(region);
    expect(t.getAllByRole("columnheader").map((h) => h.textContent.trim())).toEqual([
      "SO Number", "Line Item", "Sch Line", "Customer", "Division", "Material Code", "Description", "Customer PO Number",
      "SO Release Status", "Order Qty", "Open Qty", "Total Price (₹)", "Customer Delivery Date", "Planned Week", "Remarks"]);
    expect(t.getAllByRole("row").length).toBe(F.sales_planning.rows.length + 2);
    expect(screen.queryByRole("region", { name: "Sales planning cards" })).toBeNull();
  });

  it("Delayed lines and Users are tables too", async () => {
    backend();
    const { unmount } = renderApp("/planning/customer-delays");
    expect(await screen.findAllByRole("table")).toBeTruthy();
    expect(screen.queryByRole("region", { name: "Delayed lines cards" })).toBeNull();
    unmount();
    backend();
    renderApp("/settings/users");
    expect((await screen.findByRole("region", { name: "Users, scrollable" })).querySelector("table")).toBeTruthy();
    expect(screen.queryByRole("region", { name: "Users cards" })).toBeNull();
  });

  it("summary tables stay tables inside a scroll region (first column sticky by CSS)", async () => {
    backend();
    renderApp("/planning/sales-overview");
    const region = await screen.findByRole("region", { name: "Rolling 3-month sales plan, scrollable" });
    expect(region.querySelector("table")).toBeTruthy();
    expect(region.classList.contains("st-box")).toBe(true);
  });
});

describe("ScrollTable hint", () => {
  it("shows 'Scroll for more' while a table is wider than its box, and hides it once scrolled", async () => {
    const sizes = { scrollWidth: 800, clientWidth: 300 };
    const sw = Object.getOwnPropertyDescriptor(Element.prototype, "scrollWidth");
    const cw = Object.getOwnPropertyDescriptor(Element.prototype, "clientWidth");
    Object.defineProperty(Element.prototype, "scrollWidth", { configurable: true, get: () => sizes.scrollWidth });
    Object.defineProperty(Element.prototype, "clientWidth", { configurable: true, get: () => sizes.clientWidth });
    try {
      const { default: ScrollTable } = await import("../shell/ScrollTable.jsx");
      const { render, fireEvent } = await import("@testing-library/react");
      const { container } = render(<ScrollTable label="T"><table><tbody><tr><td>x</td></tr></tbody></table></ScrollTable>);
      expect(container.querySelector(".st-hint")).toBeTruthy();
      const box = container.querySelector(".st-box");
      box.scrollLeft = 40;
      await act(async () => { fireEvent.scroll(box); });
      expect(container.querySelector(".st-hint")).toBeNull();
    } finally {
      Object.defineProperty(Element.prototype, "scrollWidth", sw);
      Object.defineProperty(Element.prototype, "clientWidth", cw);
    }
  });
});

describe("Charts on a phone", () => {
  it("a tap on a bar group shows its tooltip", async () => {
    backend();
    renderApp("/planning/sales-overview");
    const bar = (await screen.findAllByRole("button", { name: /Sales \(Invoiced\)/ }))[0];
    await userEvent.setup().click(bar);
    expect(document.querySelector(".m-tooltip")).toBeTruthy();
  });

  it("labelEvery skips labels only when they would overlap", async () => {
    const { labelEvery } = await import("../shell/useChartWidth.js");
    expect(labelEvery(60)).toBe(1);
    expect(labelEvery(36)).toBe(1);
    expect(labelEvery(18)).toBe(2);
    expect(labelEvery(12)).toBe(3);
  });
});
