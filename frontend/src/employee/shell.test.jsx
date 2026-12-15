// @vitest-environment jsdom
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";
import { setAuthMode, setUnauthorizedHandler } from "../api/client.js";
import { context, employeePlanner, head, planningBackend } from "../test/planningFixtures.js";
import { renderApp } from "../test/render.jsx";
import { designOpening } from "./fixtures.js";

const where = () => screen.getByTestId("location").textContent;
const backend = (profile, extra = {}) => planningBackend(profile, { "GET /api/planning/opening": designOpening(), ...extra });
beforeEach(() => { setAuthMode("demo"); setUnauthorizedHandler(null); globalThis.fetch = undefined; });

describe("Employee shell", () => {
  it("an employee gets the Employee shell with four sidebar items and no VULCAN shell", async () => {
    backend(employeePlanner());
    const { container } = renderApp("/planning/sales-summary");
    const nav = await screen.findByRole("navigation", { name: "Main" });
    expect(within(nav).getAllByRole("link").map((a) => a.textContent.trim())).toEqual(
      ["Opening Sheet-MMP", "Planning Week Update", "Delay Report", "Settings"]);
    expect(container.querySelector(".emp")).toBeTruthy();
    expect(container.querySelector(".vs")).toBeNull();
    expect(container.querySelector(".emp").getAttribute("data-page")).toBe("opening");
    expect(screen.getByAltText("VULCAN")).toBeTruthy();
  });

  it("the menu collapses to icons with tooltips and remembers it", async () => {
    try { localStorage.removeItem("emp-nav-collapsed"); } catch { /* ignore */ }
    backend(employeePlanner());
    const { container } = renderApp("/planning/sales-summary");
    const user = userEvent.setup();
    const toggle = await screen.findByRole("button", { name: "Collapse the menu" });
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    await user.click(toggle);
    expect(container.querySelector(".emp").classList.contains("emp--collapsed")).toBe(true);
    expect(screen.getByRole("button", { name: "Expand the menu" }).getAttribute("aria-expanded")).toBe("false");
    expect(screen.getByRole("link", { name: "Planning Week Update" }).getAttribute("title")).toBe("Planning Week Update");
    expect(localStorage.getItem("emp-nav-collapsed")).toBe("1");
    localStorage.removeItem("emp-nav-collapsed");
  });

  it("a management user keeps the VULCAN shell, and cannot open /settings", async () => {
    planningBackend(head());
    const { container } = renderApp("/settings");
    await waitFor(() => expect(where()).not.toBe("/settings"));
    await waitFor(() => expect(container.querySelector(".vs")).toBeTruthy());
    expect(container.querySelector(".emp")).toBeNull();
  });

  it("names the first item after the department", async () => {
    backend(employeePlanner({ scopeLabel: "Gears" }));
    renderApp("/planning/sales-summary");
    expect(await screen.findByRole("link", { name: "Opening Sheet-Gears" })).toBeTruthy();
  });

  it("marks the open page as current and fills it", async () => {
    backend(employeePlanner());
    renderApp("/planning/delays");
    const delay = await screen.findByRole("link", { name: "Delay Report" });
    expect(delay.getAttribute("aria-current")).toBe("page");
    expect(delay.className).toContain("is-active");
    expect(screen.getByRole("link", { name: "Settings" }).getAttribute("aria-current")).toBeNull();
    expect(document.querySelector(".emp").getAttribute("data-page")).toBe("delay");
  });

  it("navigates between the pages", async () => {
    backend(employeePlanner());
    renderApp("/planning/sales-summary");
    await userEvent.setup().click(await screen.findByRole("link", { name: "Settings" }));
    await waitFor(() => expect(where()).toBe("/settings"));
    expect(document.querySelector(".emp").getAttribute("data-page")).toBe("settings");
  });

  it("shows the bell badge from the planning context and opens the Delay Report", async () => {
    backend(employeePlanner());
    renderApp("/planning/sales-summary");
    const bell = await screen.findByRole("link", { name: "4 delays need a reason" });
    expect(bell.textContent).toBe("4");
    expect(bell.getAttribute("href")).toBe("/planning/delays?needsReason=1"); // opens the list of exactly those delays
    await userEvent.setup().click(bell);
    await waitFor(() => expect(where()).toBe("/planning/delays?needsReason=1"));
  });

  it("hides the badge when no delay needs a reason", async () => {
    backend(employeePlanner(), { "GET /api/planning/context": context({ notifications: { openDelaysWithoutReason: 0 } }) });
    renderApp("/planning/sales-summary");
    const bell = await screen.findByRole("link", { name: "No delays need a reason" });
    expect(bell.textContent).toBe("");
  });

  it("the sync pill says Simulated data, or SAP Sync with the age", async () => {
    backend(employeePlanner());
    renderApp("/planning/sales-summary");
    expect(await screen.findByText("Simulated data")).toBeTruthy();
  });

  it("the sync pill shows SAP Sync: N min ago for the SAP source", async () => {
    const synced = new Date(Date.now() - 2 * 60_000).toISOString();
    backend(employeePlanner({ dataSource: "sap" }), { "GET /api/planning/context": context({ source: "sap-sandbox", sourceInfo: { source: "sap", syncedAt: synced } }) });
    renderApp("/planning/sales-summary");
    expect(await screen.findByText("SAP Sync: 2 min ago")).toBeTruthy();
  });

  it("the sync pill shows when the SAP data was updated for the BigQuery source", async () => {
    backend(employeePlanner({ dataSource: "bigquery" }), { "GET /api/planning/context": context({ source: "bigquery", sourceInfo: { source: "bigquery", syncedAt: "2026-11-05T08:00:00Z" } }) });
    renderApp("/planning/sales-summary");
    expect(await screen.findByText("Updated: 5 Nov, 1:30 PM")).toBeTruthy();
  });

  it("the user menu shows the first name and role and opens Settings", async () => {
    backend(employeePlanner());
    renderApp("/planning/sales-summary");
    const user = await screen.findByRole("link", { name: /Mitul, MMP Planner/ });
    expect(user.textContent).toContain("Mitul");
    await userEvent.setup().click(user);
    await waitFor(() => expect(where()).toBe("/settings"));
  });

  it("a route the persona does not have goes to its home", async () => {
    backend(employeePlanner());
    renderApp("/planning/reports");
    await waitFor(() => expect(where()).toBe("/planning/sales-summary"));
  });

  it("on a narrow screen the menu button opens a drawer that closes with Escape", async () => {
    backend(employeePlanner());
    renderApp("/planning/sales-summary");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Open the menu" }));
    expect(screen.getByRole("dialog", { name: "Menu" })).toBeTruthy();
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Menu" })).toBeNull());
  });
});

describe("Employee shell and older stored personas", () => {
  it("still offers Settings when the persona has no settings view", async () => {
    const p = employeePlanner();
    p.views = p.views.filter((v) => v.id !== "settings");
    backend(p);
    renderApp("/settings");
    expect(await screen.findByRole("link", { name: "Settings" })).toBeTruthy();
    expect(await screen.findByRole("heading", { name: "Settings" })).toBeTruthy();
    expect(where()).toBe("/settings");
  });
});
