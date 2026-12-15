// @vitest-environment jsdom
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";
import { setAuthMode, setUnauthorizedHandler } from "../api/client.js";
import { admin, context, head, mmpBackend, planner, planningBackend, PLANNING_VIEWS, SHEET_VIEWS } from "../test/planningFixtures.js";
import { renderApp } from "../test/render.jsx";
import { buildDepartmentNav, buildNav } from "./Sidebar.jsx";

const where = () => screen.getByTestId("location").textContent;
beforeEach(() => { setAuthMode("demo"); setUnauthorizedHandler(null); globalThis.fetch = undefined; });

describe("buildNav", () => {
  it("keeps views without a group as plain items, groups the others, and a group of one becomes a plain item", () => {
    expect(buildNav(SHEET_VIEWS).map((n) => `${n.type}:${n.view?.id}`)).toEqual(["link:opening-sheet", "link:sales-plan", "link:delays"]);
    const grouped = buildNav([{ ...PLANNING_VIEWS[0], group: "Sales" }, { ...PLANNING_VIEWS[1], group: "Sales" }, PLANNING_VIEWS[2]]);
    expect(grouped.map((n) => (n.type === "group" ? `group:${n.name}(${n.children.length})` : `link:${n.view.id}`))).toEqual(["group:Sales(2)", "link:delays"]);
    expect(buildNav([{ ...PLANNING_VIEWS[0], group: "Solo" }])[0]).toMatchObject({ type: "link" });
  });

  it("builds one group per department for the admin, each with the sheets opened for that department", () => {
    const nav = buildDepartmentNav(SHEET_VIEWS, [{ id: "MMP", label: "MMP" }, { id: "GEARS", label: "Gears" }]);
    expect(nav.map((g) => g.name)).toEqual(["MMP", "Gears"]);
    expect(nav[1].children.map((c) => c.to)).toEqual([
      "/planning/sales-summary?division=GEARS", "/planning/sales-plan?division=GEARS", "/planning/delays?division=GEARS"]);
  });
});

describe("sidebar", () => {
  it("a management-design planner sees its two sheets, without groups (no Sales Summary since 10 Dec 2026)", async () => {
    mmpBackend();
    renderApp("/planning/sales-plan");
    const nav = await screen.findByRole("navigation", { name: "Main" });
    await within(nav).findByRole("link", { name: "Planning Week update" });
    expect(within(nav).getAllByRole("link").map((a) => a.textContent.trim())).toEqual(["Planning Week update", "Delay"]);
    expect(within(nav).queryAllByRole("button")).toEqual([]);
    expect(within(nav).getByRole("link", { name: "Planning Week update" }).getAttribute("aria-current")).toBe("page");
    expect(within(nav).queryByText(/Over View|Non - Conformity/)).toBeNull();
  });

  it("the admin sees each department as a group with its sheets, and opens pages per department", async () => {
    planningBackend(admin());
    renderApp("/planning/sales-plan");
    await waitFor(() => expect(where()).toBe("/planning/sales-plan?division=MMP")); // the first department by default
    const nav = await screen.findByRole("navigation", { name: "Main" });
    const user = userEvent.setup();
    const mmp = within(nav).getByRole("button", { name: "MMP" });
    const gears = within(nav).getByRole("button", { name: "Gears" });
    expect(mmp.getAttribute("aria-expanded")).toBe("true");
    expect(gears.getAttribute("aria-expanded")).toBe("false");
    expect(within(nav).getAllByRole("link", { name: "Planning Week update" })[0].getAttribute("aria-current")).toBe("page");
    await user.click(gears);
    const links = within(nav).getAllByRole("link", { name: "Delay" });
    expect(links.map((a) => a.getAttribute("href"))).toEqual(["/planning/delays?division=MMP", "/planning/delays?division=GEARS"]);
    await user.click(links[1]);
    expect(where()).toBe("/planning/delays?division=GEARS");
    expect(await screen.findByRole("heading", { name: "Delay - Gears" })).toBeTruthy();
    const current = within(nav).getAllByRole("link").filter((a) => a.getAttribute("aria-current") === "page");
    expect(current.map((a) => a.getAttribute("href"))).toEqual(["/planning/delays?division=GEARS"]);
  });

  it("a planner does not get the department groups", async () => {
    mmpBackend();
    renderApp("/planning/delays");
    await screen.findByRole("heading", { name: "Delay - MMP" });
    expect(screen.queryByRole("button", { name: "Gears" })).toBeNull();
    expect(where()).toBe("/planning/delays");
  });

  it("redirects a route the persona does not have to its home", async () => {
    planningBackend(planner({ id: "finance-controller", name: "Daniel Ortiz", role: "Finance Controller", entities: ["billing"], capabilities: [], home: "/finance/revenue",
      views: [{ id: "revenue-overview", label: "Revenue Overview", path: "/finance/revenue", entity: "billing", kind: "dashboard", group: "Finance", icon: "dashboard", status: "active" },
              { id: "billing-documents", label: "Billing Documents", path: "/finance/billing", entity: "billing", kind: "table", group: "Finance", icon: "table", status: "active" }] }), {
      "GET /api/dashboard": { status: 500, body: { detail: "n/a" } },
    });
    renderApp("/planning/sales-plan");
    await waitFor(() => expect(where()).toBe("/finance/revenue"));
    expect(await screen.findByRole("heading", { name: "Revenue Overview" })).toBeTruthy(); // an existing view, hosted in the shell
  });

  it("the removed Over View and Non-Conformity paths go to the persona's home", async () => {
    mmpBackend();
    renderApp("/non-conformity");
    await waitFor(() => expect(where()).toBe("/planning/sales-plan"));
  });

  it("the old management Sales Summary is gone: a management user goes to their home page", async () => {
    planningBackend(admin());
    renderApp("/planning/sales-summary");
    await waitFor(() => expect(where()).toBe("/planning/sales-plan?division=MMP"));
    expect(await screen.findByRole("navigation", { name: "Main" })).toBeTruthy();  // the server sets home = the first own page, so no loop
  });
});

describe("top bar", () => {
  it("shows PERIOD, the week chip with its dates, the bell count and Create Report", async () => {
    planningBackend();
    renderApp("/planning/sales-overview");
    expect(await screen.findByLabelText("PERIOD:")).toBeTruthy();
    expect(screen.getByLabelText("PERIOD:").value).toBe("2026");
    expect(screen.getByTitle("Current week").textContent).toBe("W26");
    expect(screen.getByText("23 Sep — 29 Sep")).toBeTruthy();
    const bell = screen.getByRole("link", { name: "4 delays need a reason" });
    expect(bell.getAttribute("href")).toBe("/planning/delays?reason=none&status=open");
    expect(screen.getByRole("link", { name: /Create Report/ }).getAttribute("href")).toBe("/planning/reports");
  });

  it("hides Create Report for a persona without the Reports view and shows a zero bell plainly", async () => {
    planningBackend(planner({ views: PLANNING_VIEWS.filter((v) => v.id !== "reports") }), {
      "GET /api/planning/context": context({ notifications: { openDelaysWithoutReason: 0 } }),
    });
    renderApp("/planning/sales-overview");
    await screen.findByLabelText("PERIOD:");
    expect(screen.queryByRole("link", { name: /Create Report/ })).toBeNull();
    expect(screen.getByRole("link", { name: "No delays need a reason" })).toBeTruthy();
  });

  it("shows when the SAP data was updated for the BigQuery source", async () => {
    planningBackend({ ...head(), dataSource: "bigquery" }, { "GET /api/planning/context": context({ source: "bigquery", sourceInfo: { source: "bigquery", syncedAt: "2026-11-05T08:00:00Z" } }) });
    renderApp("/planning/sales-overview");
    expect(await screen.findByText(/Updated: 5 Nov, 1:30 PM/)).toBeTruthy();
  });

  it("user menu: name, role, portal, source, and Sign out", async () => {
    const server = planningBackend(head());
    renderApp("/planning/sales-overview");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: /Meera Kapoor/ }));
    const menu = screen.getByRole("menu", { name: "Account" });
    expect(within(menu).getByText("Sales Head · All divisions")).toBeTruthy();
    expect(within(menu).getByText("Management Portal")).toBeTruthy();
    expect(within(menu).getByText("Data: Simulated data")).toBeTruthy();
    await user.click(within(menu).getByRole("menuitem", { name: "Sign out" }));
    await waitFor(() => expect(where()).toMatch(/^\/login/));
    expect(server.callsTo("POST /api/auth/logout").length + server.callsTo("GET /api/auth/config").length).toBeGreaterThan(0);
  });

  it("the user menu closes with Escape", async () => {
    planningBackend();
    renderApp("/planning/sales-overview");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: /Anita Desai/ }));
    expect(screen.getByRole("menu")).toBeTruthy();
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("menu")).toBeNull();
  });
});

describe("financial year and month strip", () => {
  it("selects the as-of month by default and says what is frozen", async () => {
    planningBackend();
    renderApp("/planning/sales-overview");
    const sep = await screen.findByRole("tab", { name: "Sep" });
    expect(sep.getAttribute("aria-selected")).toBe("true");
    expect(screen.getAllByRole("tab")).toHaveLength(12);
    expect(screen.getByText("Sep 26 and earlier frozen")).toBeTruthy();
  });

  it("keeps the month in the URL and restores it on reload", async () => {
    planningBackend();
    const { unmount } = renderApp("/planning/sales-overview");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("tab", { name: "Oct" }));
    expect(where()).toContain("m=10");
    expect(where()).toContain("fy=2026");
    expect(screen.getByRole("tab", { name: "Oct" }).getAttribute("aria-selected")).toBe("true");
    unmount();
    renderApp("/planning/sales-overview?fy=2026&m=10"); // a reload
    expect((await screen.findByRole("tab", { name: "Oct" })).getAttribute("aria-selected")).toBe("true");
  });

  it("works with the keyboard: arrows, Home and End", async () => {
    planningBackend();
    renderApp("/planning/reports");
    const user = userEvent.setup();
    const sep = await screen.findByRole("tab", { name: "Sep" });
    sep.focus();
    await user.keyboard("{ArrowRight}");
    expect(screen.getByRole("tab", { name: "Oct" }).getAttribute("aria-selected")).toBe("true");
    expect(document.activeElement).toBe(screen.getByRole("tab", { name: "Oct" }));
    await user.keyboard("{Home}");
    expect(screen.getByRole("tab", { name: "Apr" }).getAttribute("aria-selected")).toBe("true");
    await user.keyboard("{End}");
    expect(screen.getByRole("tab", { name: "Mar" }).getAttribute("aria-selected")).toBe("true");
    await user.keyboard("{ArrowRight}");
    expect(screen.getByRole("tab", { name: "Apr" }).getAttribute("aria-selected")).toBe("true"); // wraps
  });

  it("the financial year is one state in the top bar and the strip", async () => {
    planningBackend();
    renderApp("/planning/delays");
    const user = userEvent.setup();
    const strip = await screen.findByLabelText("FINANCIAL YEAR");
    await user.selectOptions(strip, "2025");
    expect(screen.getByLabelText("PERIOD:").value).toBe("2025");
    expect(where()).toContain("fy=2025");
    await user.selectOptions(screen.getByLabelText("PERIOD:"), "2026");
    expect(screen.getByLabelText("FINANCIAL YEAR").value).toBe("2026");
  });

  it("the Sales Plan has no strip", async () => {
    planningBackend();
    renderApp("/planning/sales-plan");
    await screen.findByRole("heading", { name: /^Planning Week update/ });
    expect(screen.queryByRole("tablist")).toBeNull();
    expect(screen.queryByLabelText("FINANCIAL YEAR")).toBeNull();
  });
});

describe("narrow screens", () => {
  it("the menu button opens the sidebar as a dialog and Escape closes it", async () => {
    planningBackend();
    renderApp("/planning/sales-overview");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Open the menu" }));
    const dialog = screen.getByRole("dialog", { name: "Menu" });
    expect(within(dialog).getByRole("link", { name: "Reports" })).toBeTruthy();
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("choosing a page closes the drawer", async () => {
    planningBackend();
    renderApp("/planning/sales-overview");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Open the menu" }));
    await user.click(within(screen.getByRole("dialog")).getByRole("link", { name: "Delay" }));
    await waitFor(() => expect(where()).toMatch(/\/planning\/delays/));
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});
