// @vitest-environment jsdom
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";
import { setAuthMode, setUnauthorizedHandler } from "../api/client.js";
import { DEFAULT_NOTE, NO_DEPARTMENTS_NOTE, departmentState, isByDepartment } from "../planning/departments.js";
import { context, employeePlanner, lines, planningBackend } from "../test/planningFixtures.js";
import { renderApp } from "../test/render.jsx";
import { designOpening } from "./fixtures.js";

const where = () => screen.getByTestId("location").textContent;
beforeEach(() => { setAuthMode("demo"); setUnauthorizedHandler(null); globalThis.fetch = undefined; });

const TRD = { id: "TRD", label: "TRD", dataNote: null, lineCount: 4 };
const BHT = { id: "BHT", label: "BHT", dataNote: "No sales orders in SAP for BHT yet.", lineCount: 0 };
const MPD = { id: "MPD", label: "MPD", dataNote: null, lineCount: 0 };

function open(path, divisions, profile = {}, extra = {}) {
  const p = employeePlanner({ scopeLabel: divisions.map((d) => d.label).join(" · "), ...profile });
  const server = planningBackend(p, {
    "GET /api/planning/context": context({ capabilities: p.capabilities, divisions }),
    "GET /api/planning/opening": designOpening(), "GET /api/planning/lines": lines(), ...extra,
  });
  renderApp(path);
  return server;
}

describe("departmentState", () => {
  it("is empty only when the department has no lines, with its note or the default", () => {
    const ctx = { divisions: [TRD, BHT, MPD] };
    expect(departmentState(ctx, "TRD")).toMatchObject({ empty: false, note: null, label: "TRD" });
    expect(departmentState(ctx, "BHT")).toMatchObject({ empty: true, note: "No sales orders in SAP for BHT yet." });
    expect(departmentState(ctx, "MPD")).toMatchObject({ empty: true, note: DEFAULT_NOTE });
    expect(departmentState(ctx, "")).toMatchObject({ division: "", empty: false });
  });

  it("uses the only department of a single-department user, and says so when there is none", () => {
    expect(departmentState({ divisions: [BHT] }, "")).toMatchObject({ division: "BHT", empty: true });
    expect(departmentState({ divisions: [] }, "")).toMatchObject({ empty: true, note: NO_DEPARTMENTS_NOTE });
    expect(departmentState({ divisions: [{ id: "X", label: "X" }] }, "X").empty).toBe(false); // an older payload without lineCount
  });

  it("chooses the per-department sidebar for all-departments or several departments of sheet-only personas", () => {
    expect(isByDepartment(["all-departments"], [TRD])).toBe(true);
    expect(isByDepartment([], [TRD, BHT], [{ id: "delays" }, { id: "settings" }])).toBe(true);
    expect(isByDepartment([], [TRD])).toBe(false);
    expect(isByDepartment([], [TRD, BHT], [{ id: "delays" }, { id: "reports" }])).toBe(false);
  });
});

describe("Employee portal with several departments", () => {
  it("opens the first department and shows a group per department with the three sheets", async () => {
    open("/planning/sales-summary", [TRD, BHT]);
    await waitFor(() => expect(where()).toBe("/planning/sales-summary?division=TRD"));
    const nav = await screen.findByRole("navigation", { name: "Main" });
    expect(within(nav).getByRole("button", { name: /TRD/ }).getAttribute("aria-expanded")).toBe("true");
    expect(within(nav).getByRole("button", { name: /BHT/ }).getAttribute("aria-expanded")).toBe("false");
    expect(within(nav).getAllByRole("link").map((a) => a.textContent.trim())).toEqual(["Opening Sheet", "Planning Week Update", "Delay Report", "Settings"]);
    const current = within(nav).getByRole("link", { name: "Opening Sheet" });
    expect(current.getAttribute("aria-current")).toBe("page");
    expect(current.getAttribute("href")).toBe("/planning/sales-summary?division=TRD");
  });

  it("opens another department's sheet and asks the server for that department", async () => {
    open("/planning/sales-plan?division=TRD", [TRD, MPD]);
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: /MPD/ }));
    await user.click(within(screen.getByRole("navigation", { name: "Main" })).getAllByRole("link", { name: "Delay Report" })[1]);
    await waitFor(() => expect(where()).toBe("/planning/delays?division=MPD"));
    expect((await screen.findByRole("status", { name: "MPD: no data" })).textContent).toContain(DEFAULT_NOTE);
  });

  it("sends division to the lines request", async () => {
    const p = employeePlanner({ scopeLabel: "TRD · BHT" });
    const server = planningBackend(p, { "GET /api/planning/context": context({ capabilities: p.capabilities, divisions: [TRD, BHT] }), "GET /api/planning/lines": lines() });
    renderApp("/planning/sales-plan?division=TRD");
    await screen.findByText("Sales Order Details", { selector: "h2" });
    await waitFor(() => expect(server.calls.some((c) => c.path.startsWith("/api/planning/lines") && c.path.includes("division=TRD"))).toBe(true));
  });

  it("shows the department's own note on every sheet when it has no lines", async () => {
    open("/planning/sales-summary?division=BHT", [TRD, BHT]);
    expect((await screen.findByRole("status", { name: "BHT: no data" })).textContent).toContain("No sales orders in SAP for BHT yet.");
    expect(screen.getByRole("heading", { name: /Opening Sheet/ })).toBeTruthy();
    expect(screen.queryByRole("region", { name: "Delay Orders" })).toBeNull();
  });

  it("the Planning Week and Delay pages show the note instead of a table", async () => {
    open("/planning/sales-plan?division=BHT", [TRD, BHT]);
    expect((await screen.findByRole("status", { name: "BHT: no data" })).textContent).toContain("No sales orders in SAP for BHT yet.");
    expect(document.querySelector(".e-grid")).toBeNull();
  });
});

describe("Employee portal with one department", () => {
  it("keeps the flat sidebar and adds no department parameter", async () => {
    const p = employeePlanner({ scopeLabel: "TRD" });
    const server = planningBackend(p, { "GET /api/planning/context": context({ capabilities: p.capabilities, divisions: [TRD] }), "GET /api/planning/opening": designOpening() });
    renderApp("/planning/sales-summary");
    const nav = await screen.findByRole("navigation", { name: "Main" });
    expect(within(nav).queryAllByRole("button")).toEqual([]);
    expect(within(nav).getAllByRole("link").map((a) => a.textContent.trim())).toEqual(["Opening Sheet-TRD", "Planning Week Update", "Delay Report", "Settings"]);
    await waitFor(() => expect(server.callsTo("GET /api/planning/opening").length).toBeGreaterThan(0));
    expect(server.callsTo("GET /api/planning/opening").every((c) => !c.path.includes("division"))).toBe(true);
    expect(where()).toBe("/planning/sales-summary");
  });

  it("shows the default text for a department with no lines and no note", async () => {
    open("/planning/delays", [MPD]);
    expect((await screen.findByRole("status", { name: "MPD: no data" })).textContent).toContain(DEFAULT_NOTE);
  });

  it("explains a planner who has no department", async () => {
    open("/planning/delays", [], { scopeLabel: "No departments" });
    expect((await screen.findByRole("status", { name: /no data/i })).textContent).toContain(NO_DEPARTMENTS_NOTE);
  });
});
