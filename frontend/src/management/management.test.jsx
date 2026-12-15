// @vitest-environment jsdom
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { inr } from "./components.jsx";
import { beforeEach, describe, expect, it } from "vitest";
import { setAuthMode, setUnauthorizedHandler } from "../api/client.js";
import { LOCAL_CONFIG, fakeServer } from "../test/fakeServer.js";
import { admin, employeePlanner, planningBackend } from "../test/planningFixtures.js";
import F from "../test/managementFixtures.json";
import { renderApp } from "../test/render.jsx";
import { designOpening } from "../employee/fixtures.js";

// Payloads in managementFixtures.json come from the real backend (simulated data, as of 24 Sep 2026, persona management).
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
    "GET /api/auth/session": F.session,
    "GET /api/health": { ok: true, mode: "simulated" },
    "GET /api/live/status": { enabled: false },
    "GET /api/planning/context": F.context,
    "GET /api/planning/overview": F.overview,
    "GET /api/planning/frozen-plan": F.frozen_plan,
    "GET /api/planning/sales-planning": F.sales_planning,
    "GET /api/planning/rolling": F.rolling, "GET /api/planning/sales-vs-plan": SALES_VS_PLAN,
    "GET /api/planning/delays/by-customer": F.delays,
    "GET /api/planning/delays/lines": (req) => {
      const sp = new URL(req.path, "http://x").searchParams;
      const offset = Number(sp.get("offset") || 0), limit = Number(sp.get("limit") || 50), total = 120;
      const rows = Array.from({ length: Math.max(0, Math.min(limit, total - offset)) }, (_, i) => {
        const r = F.lines.rows[(offset + i) % F.lines.rows.length];
        return { ...r, lineId: `${r.lineId}#${offset + i}`, totalPrice: (offset + i + 1) * 1000 };
      });
      return { ...F.lines, offset, rows, total };
    },
    "GET /api/management/members": F.members,
    "GET /api/planning/search": F.search,
    "GET /api/planning/delays": { items: [], total: 0, page: 1, pageSize: 50 },
    "GET /api/me/preferences": { emailNotifications: true, dashboardAlerts: true, marketingUpdates: true },
    ...extra,
  });
}

const loc = () => screen.getByTestId("location").textContent;
const params = (server, endpoint) => server.calls.filter((c) => c.path.startsWith(`/api/planning/${endpoint}`)).map((c) => new URL(c.path, "http://x").searchParams);
const last = (server, endpoint) => params(server, endpoint).at(-1);

beforeEach(() => { setAuthMode("local"); setUnauthorizedHandler(null); });

describe("Management shell", () => {
  it("is chosen for the management persona: four items, Management role, Sales Overview home", async () => {
    backend();
    renderApp("/planning/sales-overview");
    const nav = await screen.findByRole("navigation", { name: "Main" });
    expect(within(nav).getAllByRole("link").map((a) => a.textContent.trim())).toEqual(["Sales Overview", "Frozen Plan & Efficiency", "Delays By Customer", "Settings"]);
    expect(within(nav).getByRole("link", { name: "Sales Overview" }).getAttribute("aria-current")).toBe("page");
    expect(screen.getByRole("button", { name: /Management\. Open Settings/ })).toBeTruthy();
    expect(await screen.findByRole("heading", { level: 1, name: "Sales Overview" })).toBeTruthy();
  });

  it("an old Reports link opens Sales Overview and keeps the query", async () => {
    backend();
    renderApp("/planning/reports?division=GEARS");
    await screen.findByRole("heading", { level: 1, name: "Sales Overview" });
    expect(loc()).toBe("/planning/sales-overview?division=GEARS");
  });

  it("is not used for the department admin or employee users", async () => {
    planningBackend(admin());
    const { unmount } = renderApp("/planning/sales-summary");
    await screen.findByText(/Meera/);
    expect(screen.queryByRole("link", { name: "Delays By Customer" })).toBeNull();
    unmount();
    planningBackend(employeePlanner(), { "GET /api/planning/opening": designOpening() });
    renderApp("/planning/sales-summary");
    await screen.findByText(/Mitul/);
    expect(screen.queryByRole("link", { name: "Delays By Customer" })).toBeNull();
  });

  it("carries division and customer to the other pages", async () => {
    backend();
    renderApp("/planning/sales-overview?division=GEARS,MMP");
    await screen.findByRole("heading", { level: 1, name: "Sales Overview" });
    await userEvent.setup().click(screen.getByRole("link", { name: "Delays By Customer" }));
    await waitFor(() => expect(loc()).toBe("/planning/customer-delays?division=GEARS%2CMMP"));
  });

  it("the bell counts open delays without a reason and opens Delays by Customer filtered to open", async () => {
    backend();
    renderApp("/planning/sales-overview");
    const n = F.context.notifications.openDelaysWithoutReason;
    const bell = await screen.findByRole("link", { name: n ? `${n} open delays have no reason` : "No open delay is missing a reason" });
    expect(bell.getAttribute("href")).toBe("/planning/customer-delays?status=open");
  });

  it("shows the data pill in the top bar on every page, with no quarter picker (client, 28 Nov 2026)", async () => {
    backend();
    const { unmount } = renderApp("/planning/sales-overview");
    expect(await screen.findByText("Simulated data")).toBeTruthy();
    expect(screen.queryByRole("combobox", { name: "Quarter" })).toBeNull();
    unmount();
    backend();
    renderApp("/planning/customer-delays");
    expect(await screen.findByText("Simulated data")).toBeTruthy();
    expect(screen.queryByRole("combobox", { name: "Quarter" })).toBeNull();
  });

  it("search lists customers and lines; a line opens the read-only drawer", async () => {
    const server = backend({ "GET /api/planning/lines": { items: [{ lineId: F.search.lines[0].lineId, salesOrder: "SO-2023-994", item: "10", scheduleLine: "1",
      customerName: "L&T", material: "M1", product: "Pump", qty: 1, openQty: 1, totalPrice: 100000, statusLabel: "HOLD" }], total: 1 } });
    renderApp("/planning/customer-delays");
    const user = userEvent.setup();
    const box = await screen.findByRole("combobox", { name: "Search orders and customers" });
    await user.type(box, "SO-2023");
    const list = await screen.findByRole("listbox");
    expect(last(server, "search").get("q")).toBe("SO-2023");
    expect(within(list).getAllByRole("option").length).toBe(F.search.customers.length + F.search.lines.length);
    await user.keyboard("{ArrowDown}{Enter}");
    const drawer = await screen.findByRole("dialog", { name: /Order line/ });
    expect(await within(drawer).findByText("Pump")).toBeTruthy();
    expect(within(drawer).getByText(/Read-only/)).toBeTruthy();
    expect(within(drawer).queryByRole("textbox")).toBeNull();
  });
});

const trigger = (name) => within(screen.getByRole("group", { name: "Filters" })).getByRole("button", { name });
const pick = async (user, name, ...labels) => {
  const group = screen.queryByRole("group", { name: "Filters" });
  const inFilters = group && within(group).queryByRole("button", { name });
  const dialog = screen.queryByRole("dialog");  // a form in a drawer: its field, not a table heading of the same name
  const inDialog = dialog && within(dialog).queryByRole("button", { name });
  await user.click(inFilters || inDialog || screen.getByRole("button", { name }));
  const list = await screen.findByRole("listbox");
  for (const l of labels) await user.click(within(list).getByRole("option", { name: l }));
  fireEvent.mouseDown(document.body); // click away: the list closes
};

describe("Multi-select filters", () => {
  it("Division takes several departments: the request and the URL carry them, and customers narrow to them", async () => {
    const server = backend();
    renderApp("/planning/sales-overview");
    const user = userEvent.setup();
    const [a, b] = [F.context.divisions[0], F.context.divisions[1]];
    await waitFor(() => trigger(/^Division/));
    await pick(user, /^Division/, a.label, b.label);
    await waitFor(() => expect(last(server, "overview").get("division")).toBe(`${a.id},${b.id}`));
    expect(loc()).toContain(`division=${encodeURIComponent(`${a.id},${b.id}`)}`);
    expect(trigger(/^Division/).textContent).toBe("2 divisions");
    await user.click(trigger(/^Customer/));
    const names = within(screen.getAllByRole("listbox").at(-1)).getAllByRole("option").slice(1).map((o) => o.textContent.trim());
    const expected = F.context.customers.filter((c) => [a.id, b.id].includes(c.division)).map((c) => c.name);
    expect(names).toEqual(expected);
  });

  it("the URL is read back into the selection, one name shows by itself, and unknown values drop out", async () => {
    const server = backend();
    renderApp("/planning/customer-delays?division=GEARS,NOPE&status=open,late,bogus");
    const division = await waitFor(() => trigger(/^Division/));
    expect(division.textContent).toBe(F.context.divisions.find((d) => d.id === "GEARS").label);
    await waitFor(() => expect(last(server, "delays/by-customer")).toBeTruthy());
    expect(last(server, "delays/by-customer").get("division")).toBe("GEARS");
    expect(last(server, "delays/by-customer").get("status")).toBeNull(); // not all of it is valid: the default (all)
  });

  it("choosing and unchoosing; 'All' clears; the customer list has a search box when long", async () => {
    const server = backend();
    renderApp("/planning/sales-overview?division=GEARS");
    const user = userEvent.setup();
    await waitFor(() => trigger(/^Division/));
    const order = (ids) => ids.sort((x, y) => F.context.divisions.findIndex((d) => d.id === x) - F.context.divisions.findIndex((d) => d.id === y)).join(",");
    await user.click(trigger(/^Division/));
    await user.click(within(screen.getByRole("listbox")).getByRole("option", { name: "MMP" }));
    await waitFor(() => expect(last(server, "overview").get("division")).toBe(order(["MMP", "GEARS"])));
    await user.click(within(screen.getByRole("listbox")).getByRole("option", { name: "All divisions" }));
    await waitFor(() => expect(last(server, "overview").get("division")).toBeNull());
    fireEvent.mouseDown(document.body);
    await user.click(trigger(/^Customer/));
    expect(screen.getByRole("searchbox", { name: "Search Customer" })).toBeTruthy();
    expect(screen.getByRole("listbox").getAttribute("aria-multiselectable")).toBe("true");
  });

  it("a customer with lines in several departments is listed under each, and stays when one of them is chosen (client, 5 Dec 2026)", async () => {
    const [a, b] = [F.context.divisions[0], F.context.divisions[1]];
    const multi = { id: "21155", name: "4M Solutions Inc", division: b.id, divisions: [b.id, a.id] };
    const context = { ...F.context, customers: [multi, ...F.context.customers] };
    backend({ "GET /api/planning/context": context });
    renderApp(`/planning/sales-overview?division=${a.id}&customer=21155`);
    const user = userEvent.setup();
    await waitFor(() => expect(trigger(/^Customer/).textContent).toBe("4M Solutions Inc"));  // kept: it has lines in a
    await user.click(trigger(/^Customer/));
    const names = within(screen.getAllByRole("listbox").at(-1)).getAllByRole("option").map((o) => o.textContent.trim());
    expect(names).toContain("4M Solutions Inc");
    fireEvent.mouseDown(document.body);
    await pick(user, /^Division/, b.label);  // a and b: still one of its departments
    expect(loc()).toContain("customer=21155");
  });

  it("search: a customer in several departments opens all of them; its departments are listed", async () => {
    const hit = { id: "21155", name: "4M Solutions Inc", division: "MMP", divisions: ["MMP", "GEARS"], divisionLabel: "MMP", divisionLabels: ["MMP", "Gears"] };
    backend({ "GET /api/planning/search": { q: "4M", customers: [hit], lines: [] } });
    renderApp("/planning/sales-overview?division=MMP");
    const user = userEvent.setup();
    await user.type(await screen.findByRole("combobox", { name: "Search orders and customers" }), "4M");
    const list = await screen.findByRole("listbox");
    expect(within(list).getByText("Customer · MMP, Gears")).toBeTruthy();
    await user.keyboard("{ArrowDown}{Enter}");
    await waitFor(() => expect(loc()).toContain("customer=21155"));
    expect(loc()).not.toContain("division=");
  });

  it("switching division drops a customer of another division", async () => {
    backend();
    const mmp = F.context.customers.find((c) => c.division === "MMP");
    renderApp(`/planning/customer-delays?division=MMP&customer=${encodeURIComponent(mmp.id)}`);
    const user = userEvent.setup();
    await waitFor(() => expect(trigger(/^Customer/).textContent).toBe(mmp.name));
    await pick(user, /^Division/, "MMP", F.context.divisions.find((d) => d.id === "GEARS").label);
    await waitFor(() => expect(loc()).not.toContain("customer="));
    expect(trigger(/^Customer/).textContent).toBe("All customers");
  });
});

describe("Sales Overview page", () => {
  it("shows four cards, the Sales Planning table, the trend (invoiced vs frozen) and the live rolling plan", async () => {
    const server = backend();
    renderApp("/planning/sales-overview");
    const sp = F.sales_planning;
    await screen.findByRole("heading", { name: "Sales Plan" });
    const labels = [...document.querySelectorAll(".m-kpi-label")].map((n) => n.textContent.trim());
    expect(labels).toEqual(["Annual Sales Plan", "Sales Till Date", "Sales Pending", "Carry Forward Plan"]);
    const c = F.overview.cards;
    expect(screen.getByText(inr(c.invoicePending.value))).toBeTruthy();
    expect(screen.queryByText("Annual plan minus sales till date")).toBeNull();
    expect(screen.getByText(inr(c.carryForward.value))).toBeTruthy();
    expect(screen.getByText(`${c.carryForward.label} · ${c.carryForward.count} open lines`)).toBeTruthy();
    expect(screen.queryByText(/% of .* invoice pending/)).toBeNull();
    for (const gone of [/^Frozen Orders/, "Total Efficiency Report"]) expect(screen.queryByRole("heading", { name: gone })).toBeNull();
    expect(screen.queryByText("Pending Sales Till Date")).toBeNull();

    const table = screen.getByRole("heading", { name: "Sales Plan" }).closest("section");
    expect(within(table).getAllByRole("columnheader").map((h) => h.textContent.trim())).toEqual([
      "SO Number", "Line Item", "Sch Line", "Customer", "Division", "Material Code", "Description", "Customer PO Number",
      "SO Release Status", "Order Qty", "Open Qty", "Total Price (₹)", "Customer Delivery Date", "Planned Week", "Remarks"]);
    expect(within(table).getAllByRole("row").length).toBe(sp.rows.length + 2);
    expect(within(table).getByText(`Total (${sp.count} lines)`)).toBeTruthy();
    expect(within(table).queryByText(/Live from the planning table/)).toBeNull();
    expect(within(table).queryByText(/Ready or dispatched/)).toBeNull();
    expect(within(table).getByText(`${sp.count} lines · Sold ${inr(sp.total.sold)} · Pending ${inr(sp.total.pending)}`)).toBeTruthy();
    const user = userEvent.setup();
    // The months are in the filter strip (client, 1 Dec 2026): default the current month, several can be ticked
    const strip = screen.getByRole("group", { name: "Filters" });
    const monthBtn = within(strip).getByRole("button", { name: /^Month/ });
    expect(monthBtn.textContent).toBe(sp.label);
    await user.click(monthBtn);
    const later = sp.monthOptions.filter((o) => o.month !== sp.month).slice(0, 2);
    await user.click(screen.getByRole("option", { name: later[0].label }));
    await waitFor(() => expect(last(server, "sales-planning").get("month")).toBe([sp.month, later[0].month].sort().join(",")));
    expect(loc()).toContain("sm=");
    await user.click(screen.getByRole("option", { name: "Select all" }));
    await waitFor(() => expect(last(server, "sales-planning").get("month")).toBe(sp.monthOptions.map((o) => o.month).join(",")));
    await user.keyboard("{Escape}");
    await user.click(within(table).getByRole("button", { name: "Refresh the sales planning table" }));
    await waitFor(() => expect(last(server, "sales-planning").get("refresh")).toBe("true"));
    expect(within(table).getByText(/Updated/)).toBeTruthy();

    // Sales Trend: invoiced vs the live plan (client, 3 Dec 2026); no plan before Nov 26; its own Refresh re-reads the planning table
    const trend = (await screen.findByRole("heading", { name: "Sales Trend" })).closest("section");
    await within(trend).findAllByText("Sales (Planned)");
    expect(within(trend).queryByText("Target (Frozen)")).toBeNull();
    expect(within(trend).queryAllByText("No plan").length).toBe(7);  // Apr to Oct, in the chart's data table
    await user.click(within(trend).getByRole("button", { name: "Refresh the sales plan from the planning table" }));
    await waitFor(() => expect(last(server, "sales-vs-plan").get("refresh")).toBe("true"));

    const rolling = screen.getByRole("heading", { name: "Rolling 3-month sales plan – open lines" }).closest("section");
    await within(rolling).findByText(`${F.rolling.divisionCount} Divisions`);
    for (const r of F.rolling.rows) expect(within(rolling).getByText(r.label)).toBeTruthy();
    expect(within(rolling).queryByText(/Live monthly plan/)).toBeNull(); // no caption (client, 2 Dec 2026)
    expect(within(rolling).getByRole("button", { name: "Export Rolling 3-month sales plan to Excel" })).toBeTruthy();  // every table has its own
    await user.click(within(rolling).getByRole("button", { name: "Refresh the rolling plan" }));
    await waitFor(() => expect(last(server, "rolling").get("refresh")).toBe("true"));
  });

  it("has no quarter picker and no Export in the filter bar; Clear all filters resets Division, Customer and Month", async () => {
    const server = backend();
    renderApp(`/planning/sales-overview?division=GEARS&sm=${F.sales_planning.monthOptions.at(-1).month}`);
    const user = userEvent.setup();
    await screen.findByRole("heading", { name: "Sales Trend" });
    expect(screen.queryByRole("combobox", { name: "Quarter" })).toBeNull();
    expect(last(server, "overview").get("quarter")).toBeNull();
    const strip = screen.getByRole("group", { name: "Filters" });
    expect(within(strip).queryByRole("button", { name: /Export to Excel/ })).toBeNull();
    await user.click(within(strip).getByRole("button", { name: "Clear all filters" }));
    await waitFor(() => expect(last(server, "overview").get("division")).toBeNull());
    expect(loc()).not.toContain("division=");
    expect(loc()).not.toContain("sm=");
  });
});

describe("Sales Plan: Not planned yet (client, 5 Dec 2026)", () => {
  it("the Month filter offers Not planned yet; choosing it asks for month=none and lists the unplanned lines", async () => {
    const sp = F.sales_planning;
    const options = [...sp.monthOptions, { month: "none", label: "Not planned yet" }];
    const unplanned = { ...sp.rows[0], lineId: "N/10/1", salesOrder: "0000014060", notPlanned: true, plannedWeekDisplay: "Not planned" };
    const server = backend({ "GET /api/planning/sales-planning": (req) => {
      const month = new URL(req.path, "http://x").searchParams.get("month");
      if (month !== "none") return { ...sp, monthOptions: options };
      return { ...sp, monthOptions: options, month: "none", months: ["none"], label: "Not planned yet", rows: [unplanned], count: 1,
               total: { ...sp.total, value: unplanned.value } };
    } });
    renderApp("/planning/sales-overview");
    const user = userEvent.setup();
    const strip = await screen.findByRole("group", { name: "Filters" });
    await waitFor(() => within(strip).getByRole("button", { name: /^Month/ }));
    await user.click(within(strip).getByRole("button", { name: /^Month/ }));
    await user.click(screen.getByRole("option", { name: "Not planned yet" }));
    await waitFor(() => expect(last(server, "sales-planning").get("month")).toBe(`${sp.month},none`));
    await user.click(screen.getByRole("option", { name: sp.monthOptions.find((o) => o.month === sp.month).label }));  // only Not planned yet
    await waitFor(() => expect(last(server, "sales-planning").get("month")).toBe("none"));
    await user.keyboard("{Escape}");
    const table = (await screen.findByRole("heading", { name: /^Sales Plan/ })).closest("section");
    expect(await within(table).findByText("0000014060")).toBeTruthy();
    expect(within(table).getByText("Not planned")).toBeTruthy();
  });
});

describe("Frozen Plan & Efficiency page", () => {
  it("shows the frozen target and pending cards, the frozen orders and the efficiency by SO release status", async () => {
    const server = backend();
    renderApp("/planning/sales-overview/frozen-plan?division=GEARS,MMP");
    const fp = F.frozen_plan;
    await screen.findByRole("heading", { level: 1, name: "Frozen Plan & Efficiency" });
    await screen.findByRole("heading", { name: `Frozen Orders – ${fp.frozenOrders.label}` });
    const nav = screen.getByRole("navigation", { name: "Main" });
    expect(within(nav).getByRole("link", { name: "Frozen Plan & Efficiency" }).getAttribute("aria-current")).toBe("page");
    expect([...document.querySelectorAll(".m-kpi-label")].map((n) => n.textContent.trim()))
      .toEqual([`Frozen Target (${fp.cards.frozenTarget.label})`, "Pending Sales Till Date"]);
    const fo = fp.frozenOrders;
    const frozen = screen.getByRole("heading", { name: `Frozen Orders – ${fo.label}` }).closest("section");
    expect(within(frozen).getAllByRole("row").length).toBe(fo.rows.length + 2);
    // no Customer filter on this page, and no Export in the filter bar (client, 3 Dec 2026)
    const strip = screen.getByRole("group", { name: "Filters" });
    expect(within(strip).queryByRole("button", { name: /^Customer/ })).toBeNull();
    expect(within(strip).queryByRole("button", { name: /Export to Excel/ })).toBeNull();
    expect(last(server, "frozen-plan").get("customer")).toBeNull();
    // the month is in the filter bar with Division (client, 3 Dec 2026), not on the table
    expect(within(frozen).queryByRole("combobox", { name: "Frozen month" })).toBeNull();
    expect(within(screen.getByRole("group", { name: "Filters" })).getByRole("combobox", { name: "Month" }).value).toBe(fo.month);
    const price = within(frozen).getByRole("button", { name: "Total Price (₹)" });
    fireEvent.click(price);
    expect(price.closest("th").getAttribute("aria-sort")).toBe("descending");
    const eff = screen.getByRole("heading", { name: "Total Efficiency Report" }).closest("section");
    expect(within(eff).getAllByRole("columnheader").map((h) => h.textContent.trim())).toEqual(["Division", "Planned Lines (₹)", "Actual Lines – Ready (₹)", "Efficiency"]);
    const first = fp.efficiency.rows[0];
    const cells = within(eff).getAllByRole("row")[1].querySelectorAll("td");
    expect(cells[0].textContent).toBe(inr(first.plannedValue));
    expect(cells[1].textContent).toBe(inr(first.actualValue));
    expect(within(eff).getByText(/SO Release Status is Ready/)).toBeTruthy();
    expect(last(server, "frozen-plan").get("division")).toBe("GEARS,MMP");  // the filters carry over
  });

  it("one division turns the efficiency month-wise; the month choice is sent", async () => {
    const server = backend({ "GET /api/planning/frozen-plan": (req) => {
      const d = new URL(req.path, "http://x").searchParams.get("division");
      return d === "GEARS" ? F.frozen_plan_one : F.frozen_plan;
    } });
    renderApp("/planning/sales-overview/frozen-plan");
    const user = userEvent.setup();
    await screen.findByRole("heading", { name: "Total Efficiency Report" });
    await pick(user, /^Division/, "Gears");
    const eff = await screen.findByRole("heading", { name: /Monthly efficiency/ });
    expect(within(eff.closest("section")).getAllByRole("row").length).toBe(12 + 2);
    const other = F.frozen_plan_one.frozenOrders.months.find((m) => m.month !== F.frozen_plan_one.frozenOrders.month);
    await user.selectOptions(within(screen.getByRole("group", { name: "Filters" })).getByRole("combobox", { name: "Month" }), other.month);
    await waitFor(() => expect(last(server, "frozen-plan").get("frozenMonth")).toBe(other.month));
    expect(last(server, "frozen-plan").get("division")).toBe("GEARS");  // one request carries every filter
  });
});

describe("Target vs achieved on Frozen Plan & Efficiency (client, 3 Dec 2026)", () => {
  it("shows the invoiced vs frozen target trend that used to be on Sales Overview", async () => {
    backend({ "GET /api/planning/frozen-plan": () => ({ ...F.frozen_plan, salesTrend: F.overview.salesTrend }) });
    renderApp("/planning/sales-overview/frozen-plan");
    const trend = (await screen.findByRole("heading", { name: "Sales Trend" })).closest("section");
    expect(within(trend).getAllByText("Target (Frozen)").length).toBeGreaterThan(0);
    expect(within(trend).queryAllByText("Not frozen yet").length).toBe(F.overview.salesTrend.filter((m) => !m.frozen).length);
  });
});

describe("Efficiency on invoice + ready (client, 2 Dec 2026)", () => {
  it("shows frozen target, achieved and efficiency only (client, 4 Dec 2026)", async () => {
    const row = { divisionId: "MMP", label: "MMP", frozenValue: 2.5e8, plannedValue: 2.5e8, invoiced: 1.5e8, readyEarlier: 2e7, readyNotInvoiced: 7e7,
      readyAdded: 5e7, actualValue: 2e8, efficiencyValue: 80, readyKnown: true };
    const efficiency = { rule: "invoice-ready", mode: "department", division: null, heading: "Total Efficiency Report", rows: [row], total: { label: "Total", ...row } };
    backend({ "GET /api/planning/frozen-plan": () => ({ ...F.frozen_plan, efficiency }) });
    renderApp("/planning/sales-overview/frozen-plan");
    const eff = (await screen.findByRole("heading", { name: "Total Efficiency Report" })).closest("section");
    expect(within(eff).getAllByRole("columnheader").map((h) => h.textContent.trim()))
      .toEqual(["Division", "Frozen Target (₹)", "Achieved (₹)", "Efficiency"]);
    const cells = within(eff).getAllByRole("row")[1].querySelectorAll("td");
    expect([...cells].map((c) => c.textContent)).toEqual([inr(2.5e8), inr(2e8), "80.0%"]);
    expect(within(eff).queryByText("(I − C + U) ÷ T")).toBeNull();
    expect(within(eff).getByRole("button", { name: "Export Total Efficiency Report to Excel" })).toBeTruthy();
  });

  it("says the chosen month is not frozen yet", async () => {
    const efficiency = { rule: "invoice-ready", mode: "department", month: "2026-12", frozen: false, heading: "Efficiency – Dec 26", rows: [], total: { label: "Total" } };
    backend({ "GET /api/planning/frozen-plan": () => ({ ...F.frozen_plan, efficiency }) });
    renderApp("/planning/sales-overview/frozen-plan");
    const eff = (await screen.findByRole("heading", { name: "Efficiency – Dec 26" })).closest("section");
    expect(within(eff).getByText("Dec 26 is not frozen yet.")).toBeTruthy();
    expect(within(eff).queryByText("Total")).toBeNull();
  });
});

describe("Collapsible menu", () => {
  it("collapses to icons and remembers it", async () => {
    try { localStorage.removeItem("m-nav-collapsed"); } catch { /* ignore */ }
    backend();
    const { unmount } = renderApp("/planning/sales-overview");
    const user = userEvent.setup();
    const toggle = await screen.findByRole("button", { name: "Collapse the menu" });
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    await user.click(toggle);
    expect(document.querySelector(".m-portal").classList.contains("m-portal--collapsed")).toBe(true);
    expect(screen.getByRole("button", { name: "Expand the menu" }).getAttribute("aria-expanded")).toBe("false");
    expect(screen.getByRole("link", { name: "Frozen Plan & Efficiency" }).getAttribute("title")).toBe("Frozen Plan & Efficiency");
    unmount?.();
    expect(localStorage.getItem("m-nav-collapsed")).toBe("1");
    localStorage.removeItem("m-nav-collapsed");
  });
});

describe("Delays by Customer page", () => {
  it("has no Date range; Status takes several values; only Total Delays stays, with no customer graph", async () => {
    const server = backend();
    renderApp("/planning/customer-delays");
    const user = userEvent.setup();
    expect(await screen.findByText("Total Delays", { selector: ".m-kpi-label" })).toBeTruthy();
    expect([...document.querySelectorAll(".m-kpi-label")].map((n) => n.textContent.trim())).toEqual(["Total Delays"]);
    for (const gone of ["Dispatched Late", "Division Affected", "Sales Orders", "Customer-wise Delays"]) expect(screen.queryByText(gone)).toBeNull();
    const order = [...document.querySelectorAll(".m-card h2, .m-card h3, .m-kpi-label")].map((n) => n.textContent.trim());
    expect(order.filter((t) => ["Delayed lines", "Total Delays", "Delays by Reason", "Division-wise Delays", "Delay List by Customer", "Oldest Open Delays"].includes(t)))
      .toEqual(["Total Delays", "Delays by Reason", "Delayed lines", "Division-wise Delays", "Delay List by Customer", "Oldest Open Delays"]);
    expect(screen.queryByLabelText("Date range")).toBeNull();
    await pick(user, /^Status/, "Open delays", "Dispatched late");
    await waitFor(() => expect(last(server, "delays/by-customer").get("status")).toBe("open,late"));
    expect(last(server, "delays/by-customer").get("range")).toBeNull();
    expect(screen.queryByRole("combobox", { name: /reason/i })).toBeNull();
  });

  it("the line table has the 15 columns; every line is loaded and a heading sorts them here, both ways", async () => {
    const server = backend();
    renderApp("/planning/customer-delays");
    const user = userEvent.setup();
    const region = await screen.findByRole("region", { name: "Delayed lines, scrollable" });
    const heads = within(region).getAllByRole("columnheader");
    expect(heads.map((h) => h.textContent.trim())).toEqual(F.lines.columns.map((c) => c.label));
    for (const th of heads) expect(within(th).getByRole("button", { name: /^Filter / })).toBeTruthy();
    expect(heads[0].getAttribute("aria-sort")).toBe("ascending");
    await waitFor(() => expect(params(server, "delays/lines").map((x) => x.get("offset"))).toEqual(["0", "100"]));
    expect(last(server, "delays/lines").get("limit")).toBe("100");
    await waitFor(() => expect(within(region).getAllByRole("row").length).toBe(101));  // 100 drawn at first
    const calls = params(server, "delays/lines").length;
    const price = () => within(region).getByRole("columnheader", { name: /^Total Price/ });
    await user.click(within(price()).getByRole("button", { name: /^Total Price/ }));
    expect(price().getAttribute("aria-sort")).toBe("descending");  // a value column: highest first
    expect(within(region).getAllByRole("row")[1].textContent).toContain(inr(120000));
    await user.click(within(price()).getByRole("button", { name: /^Total Price/ }));
    expect(price().getAttribute("aria-sort")).toBe("ascending");
    expect(within(region).getByRole("columnheader", { name: /^SO Number/ }).getAttribute("aria-sort")).toBe("none");
    expect(params(server, "delays/lines").length).toBe(calls);  // sorting asks the server for nothing
  });

  it("scrolling to the end draws the next 100 rows, and a page filter change loads the lines again", async () => {
    const server = backend();
    renderApp("/planning/customer-delays");
    const user = userEvent.setup();
    const region = await screen.findByRole("region", { name: "Delayed lines, scrollable" });
    await waitFor(() => expect(within(region).getAllByRole("row").length).toBe(101));
    Object.defineProperty(region, "scrollHeight", { configurable: true, value: 1000 });
    Object.defineProperty(region, "clientHeight", { configurable: true, value: 400 });
    region.scrollTop = 560;
    fireEvent.scroll(region);
    await waitFor(() => expect(within(region).getAllByRole("row").length).toBe(121));
    await pick(user, /^Division/, F.context.divisions.find((d) => d.id === "GEARS").label);
    await waitFor(() => expect(last(server, "delays/lines").get("division")).toBe("GEARS"));
    expect(params(server, "delays/lines").filter((x) => x.get("division") === "GEARS").map((x) => x.get("offset"))[0]).toBe("0");
  });

  it("the week filter carries over, Clear all filters resets it; every open delay is on the page, with no full-list drawer", async () => {
    const server = backend();
    renderApp("/planning/customer-delays?division=MMP");
    const user = userEvent.setup();
    await user.selectOptions(await screen.findByRole("combobox", { name: "Filter by period:" }), "W20");
    await waitFor(() => expect(last(server, "delays/by-customer").get("week")).toBe("W20"));
    await waitFor(() => expect(last(server, "delays/lines").get("week")).toBe("W20"));
    expect(screen.queryByRole("button", { name: /Open full delays list/ })).toBeNull();
    const oldest = (await screen.findByRole("heading", { name: "Oldest Open Delays" })).closest("section");
    expect(within(oldest).getByRole("button", { name: /^Columns/ })).toBeTruthy();
    expect(within(oldest).getByRole("button", { name: /Clear all filters/ })).toBeTruthy();
    // Clear all filters (client, 3 Dec 2026): Division, Customer, Status and the period go back to all
    await user.click(within(screen.getByRole("group", { name: "Filters" })).getByRole("button", { name: "Clear all filters" }));
    await waitFor(() => expect(last(server, "delays/by-customer").get("division")).toBeNull());
    expect(last(server, "delays/by-customer").get("week")).toBeNull();
  });

  it("Columns hides a column of Oldest Open Delays: its heading and cells are gone, and Reset brings them back", async () => {
    backend();
    renderApp("/planning/customer-delays");
    const user = userEvent.setup();
    const oldest = (await screen.findByRole("heading", { name: "Oldest Open Delays" })).closest("section");
    const heads = () => within(oldest).getAllByRole("columnheader").map((h) => h.textContent.trim());
    expect(heads()).toContain("Customer");
    const cells = within(oldest).getAllByRole("row")[1].children.length;
    await user.click(within(oldest).getByRole("button", { name: /^Columns/ }));
    await user.click(within(screen.getByRole("dialog", { name: "Show or hide columns" })).getByRole("checkbox", { name: "Customer" }));
    expect(heads()).not.toContain("Customer");
    expect(within(oldest).getAllByRole("row")[1].children.length).toBe(cells - 1);
    await user.click(screen.getByRole("button", { name: "Reset" }));
    expect(heads()).toContain("Customer");
  });

  it("the stock customer is not in Oldest Open Delays (the server leaves it out) and nothing can be edited", async () => {
    backend();
    renderApp("/planning/customer-delays");
    const card = (await screen.findByRole("heading", { name: "Oldest Open Delays" })).closest("section");
    expect(within(card).queryByText(/VULCAN STOCK/i)).toBeNull();
    expect(within(card).getAllByRole("row").length).toBe(F.delays.oldest.length + 1);
    expect(screen.queryByRole("textbox")).toBeNull();
  });
});

describe("Users & Departments", () => {
  const people = () => F.members.members;
  const row = (name) => screen.getByRole("button", { name: `Edit ${name}` });

  it("Settings offers the page only to people who may manage users", async () => {
    backend();
    const { unmount } = renderApp("/settings");
    expect(await screen.findByRole("link", { name: /Manage users/ })).toBeTruthy();
    unmount();
    const server2 = backend({ "GET /api/auth/session": { ...F.session, capabilities: ["all-departments", "email-reports"] } });
    renderApp("/settings");
    await waitFor(() => expect(server2.callsTo("GET /api/me/preferences").length).toBeGreaterThan(0));
    expect(screen.queryByRole("link", { name: /Manage users/ })).toBeNull();
  });

  it("lists everyone from the table with role, departments, status and who changed them; outside users cannot be edited", async () => {
    const server = backend();
    renderApp("/settings/users");
    const table = (await screen.findByRole("heading", { name: "Users" })).closest("section");
    expect(server.callsTo("GET /api/management/members").length).toBe(1);
    for (const m of people().filter((x) => x.active)) expect(within(table).getByText(m.name, { exact: false })).toBeTruthy();
    expect(within(table).queryByText("Olive Old")).toBeNull(); // inactive users are hidden until asked
    await userEvent.setup().click(within(table).getByRole("checkbox", { name: "Show inactive" }));
    expect(within(table).getByText("Olive Old")).toBeTruthy();
    expect(within(table).getByText("Managed outside the directory")).toBeTruthy();
    expect(row("Out Side").disabled).toBe(true);
    expect(row("Pat Planner").disabled).toBe(false);
  });

  it("adds a user: the form sends email, name, role and departments, then reloads the list", async () => {
    const server = backend({ "POST /api/management/members": { status: 201, body: { member: { ...people()[2], email: "new@example.com", name: "New Person" }, applied: { created: 1 }, note: null } } });
    renderApp("/settings/users");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: /Add user/ }));
    const dlg = await screen.findByRole("dialog", { name: "Add user" });
    await user.type(within(dlg).getByLabelText("Email"), "new@example.com");
    await user.type(within(dlg).getByLabelText("Name"), "New Person");
    await pick(user, /^Departments/, "MMP");
    await user.click(within(dlg).getByRole("button", { name: "Add user" }));
    await waitFor(() => expect(server.callsTo("POST /api/management/members").length).toBe(1));
    expect(server.callsTo("POST /api/management/members")[0].body).toEqual({ email: "new@example.com", name: "New Person", role: "planner", departments: ["MMP"] });
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Add user" })).toBeNull());
    expect(server.callsTo("GET /api/management/members").length).toBe(2);
    expect(screen.getByRole("status").textContent).toMatch(/Saved/);
  });

  it("removing a department asks first, then sends the new list with the version it was read at", async () => {
    const server = backend({ "PATCH /api/management/members/pat%40example.com": { member: people()[2], applied: { updated: 1 }, note: null } });
    renderApp("/settings/users");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Edit Pat Planner" }));
    const dlg = await screen.findByRole("dialog", { name: /Edit Pat Planner/ });
    await pick(user, /^Departments/, "IGS"); // unchoose IGS
    await user.click(within(dlg).getByRole("button", { name: "Save changes" }));
    const ask = await within(dlg).findByRole("alertdialog");
    expect(ask.textContent).toMatch(/stop seeing IGS/);
    expect(server.callsTo("PATCH /api/management/members/pat%40example.com").length).toBe(0);
    await user.click(within(ask).getByRole("button", { name: "Yes, save" }));
    await waitFor(() => expect(server.callsTo("PATCH /api/management/members/pat%40example.com").length).toBe(1));
    const sent = server.callsTo("PATCH /api/management/members/pat%40example.com")[0].body;
    expect(sent).toMatchObject({ expectedVersion: people()[2].version, departments: ["MMP"], active: true, role: "planner" });
  });

  it("Remove user asks first, then deletes with the version it was read at and reloads the list (client, 7 Dec 2026)", async () => {
    const server = backend({ "DELETE /api/management/members/pat%40example.com": { removed: "pat@example.com", applied: { disabled: 1 }, note: null } });
    renderApp("/settings/users");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Edit Pat Planner" }));
    const dlg = await screen.findByRole("dialog", { name: /Edit Pat Planner/ });
    await user.click(within(dlg).getByRole("button", { name: "Remove user" }));
    const ask = await within(dlg).findByRole("alertdialog", { name: "Confirm remove user" });
    expect(ask.textContent).toMatch(/Remove Pat Planner \(pat@example.com\)\? They will be signed out/);
    expect(server.calls.filter((c) => c.method === "DELETE").length).toBe(0);
    await user.click(within(ask).getByRole("button", { name: "Go back" }));
    expect(within(dlg).queryByRole("alertdialog")).toBeNull();
    await user.click(within(dlg).getByRole("button", { name: "Remove user" }));
    await user.click(within(await within(dlg).findByRole("alertdialog")).getByRole("button", { name: "Yes, remove user" }));
    const deletes = () => server.calls.filter((c) => c.method === "DELETE" && c.path.startsWith("/api/management/members/pat%40example.com?"));
    await waitFor(() => expect(deletes().length).toBe(1));
    const call = deletes()[0];
    expect(new URL(call.path, "http://x").searchParams.get("expectedVersion")).toBe(people()[2].version);
    await waitFor(() => expect(screen.queryByRole("dialog", { name: /Edit Pat Planner/ })).toBeNull());
    expect(screen.getByRole("status").textContent).toBe("Pat Planner was removed and can no longer sign in.");
    expect(server.callsTo("GET /api/management/members").length).toBe(2);
  });

  it("there is no Remove user for yourself, and a refused removal shows its message", async () => {
    backend({ "DELETE /api/management/members/pat%40example.com": { status: 409, body: { detail: { message: "This user is managed outside the directory and cannot be removed here." } } } });
    renderApp("/settings/users");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Edit Bo Boss" }));
    let dlg = await screen.findByRole("dialog", { name: /Edit Bo Boss/ });
    expect(within(dlg).queryByRole("button", { name: "Remove user" })).toBeNull();
    await user.click(within(dlg).getByRole("button", { name: "Cancel" }));
    await user.click(await screen.findByRole("button", { name: "Edit Pat Planner" }));
    dlg = await screen.findByRole("dialog", { name: /Edit Pat Planner/ });
    await user.click(within(dlg).getByRole("button", { name: "Remove user" }));
    await user.click(within(await within(dlg).findByRole("alertdialog")).getByRole("button", { name: "Yes, remove user" }));
    expect(await within(dlg).findByText(/cannot be removed here/)).toBeTruthy();
    expect(screen.getByRole("dialog", { name: /Edit Pat Planner/ })).toBeTruthy();  // stays open
  });

  it("a 409 shows what is saved now and offers to use it", async () => {
    const current = { ...people()[2], name: "Pat Changed", activeDepartments: ["FAB"], departments: [{ department: "FAB", active: true }], version: "v2" };
    backend({ "PATCH /api/management/members/pat%40example.com": { status: 409, body: { detail: { message: "This user was changed by someone else.", current } } } });
    renderApp("/settings/users");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Edit Pat Planner" }));
    const dlg = await screen.findByRole("dialog", { name: /Edit Pat Planner/ });
    await user.type(within(dlg).getByLabelText("Name"), " Jr");
    await user.click(within(dlg).getByRole("button", { name: "Save changes" }));
    const alert = await within(dlg).findByText(/Now saved: Pat Changed/);
    expect(alert.textContent).toMatch(/FAB/);
    await user.click(within(dlg).getByRole("button", { name: /Use these values/ }));
    expect(within(dlg).getByLabelText("Name").value).toBe("Pat Changed");
    expect(within(dlg).queryByText(/Now saved/)).toBeNull();
  });

  it("you cannot drop your own role or switch yourself off: the controls are locked, and a refusal shows its message", async () => {
    backend({ "PATCH /api/management/members/boss%40example.com": { status: 422, body: { detail: { message: "You cannot remove your own management role.", field: "role" } } } });
    renderApp("/settings/users");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Edit Bo Boss" }));
    const dlg = await screen.findByRole("dialog", { name: /Edit Bo Boss/ });
    expect(within(dlg).getByLabelText("Role").disabled).toBe(true);
    expect(within(dlg).getByRole("switch", { name: "Active" }).disabled).toBe(true);
    await user.click(within(dlg).getByRole("button", { name: "Save changes" }));
    expect(await within(dlg).findByText("You cannot remove your own management role.")).toBeTruthy();
  });

  it("shows 'Saving…' while the write runs, and people without the capability see no access", async () => {
    let release;
    backend({ "PATCH /api/management/members/pat%40example.com": () => new Promise((r) => { release = () => r({ member: people()[2], note: null }); }) });
    renderApp("/settings/users");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Edit Pat Planner" }));
    const dlg = await screen.findByRole("dialog", { name: /Edit Pat Planner/ });
    await user.type(within(dlg).getByLabelText("Name"), "x");
    await user.click(within(dlg).getByRole("button", { name: "Save changes" }));
    expect((await within(dlg).findByRole("button", { name: "Saving…" })).disabled).toBe(true);
    release();
  });

  it("without manage-members the page says so and never reads the table", async () => {
    const server = backend({ "GET /api/auth/session": { ...F.session, capabilities: ["all-departments"] } });
    renderApp("/settings/users");
    expect(await screen.findByText(/do not have access/)).toBeTruthy();
    expect(server.callsTo("GET /api/management/members").length).toBe(0);
  });
});
