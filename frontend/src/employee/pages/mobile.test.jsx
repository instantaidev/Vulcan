// @vitest-environment jsdom
// Phone layout (change mobile-friendly-dashboards): tables stay tables on phones (client, 28 Nov 2026); calendars open as bottom sheets.
import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { setAuthMode, setUnauthorizedHandler } from "../../api/client.js";
import { employeePlanner, planningBackend } from "../../test/planningFixtures.js";
import { resetPhone, setPhone } from "../../test/phone.js";
import { renderApp } from "../../test/render.jsx";
import { designContext, designDelays, designOpening, designPlanning } from "../fixtures.js";

beforeEach(() => { setAuthMode("demo"); setUnauthorizedHandler(null); globalThis.fetch = undefined; setPhone(true); });
afterEach(resetPhone);

function open(extra = {}, ctx = {}) {
  const server = planningBackend(employeePlanner(), {
    "GET /api/planning/opening": designOpening(), "GET /api/planning/context": designContext(ctx), "GET /api/planning/lines": designPlanning(), ...extra,
  });
  renderApp("/planning/sales-plan");
  return server;
}
const table = async () => within(await screen.findByRole("table", { name: "Sales Order Details", hidden: true }));
const last = (server) => server.calls.filter((c) => c.path.startsWith("/api/planning/lines")).at(-1);
const query = (server) => new URLSearchParams(last(server).path.split("?")[1]);

describe("Planning Week Update on a phone", () => {
  it("shows the full table (not cards) with every column, in a box that scrolls both ways", async () => {
    open();
    const t = await table();
    await t.findByText("SO-000123");
    expect(t.getAllByRole("columnheader").length).toBeGreaterThanOrEqual(15);
    expect(screen.queryByRole("region", { name: "Sales Order Details cards" })).toBeNull();
    expect(document.querySelector(".e-grid-scroll")).toBeTruthy();
  });

  it("saves a planned week from the table, the same as on desktop", async () => {
    const server = open();
    const t = await table();
    await t.findByText("SO-000123");
    const row = t.getByText("SO-000123").closest("tr");
    await userEvent.setup().selectOptions(within(row).getByLabelText(/Planned week of/), "2026-45");
    await waitFor(() => expect(server.calls.some((c) => c.method === "PATCH")).toBe(true));
  });

  it("a column filter opens as a bottom sheet with the same value list as on the desktop", async () => {
    open();
    const user = userEvent.setup();
    await (await table()).findByText("SO-000123");
    await user.click(screen.getByRole("button", { name: "Filter Customer" }));
    const sheet = screen.getByRole("dialog", { name: "Filter Customer" });
    expect(sheet.className).toContain("sheet");
    await user.click(within(sheet).getByRole("checkbox", { name: "(Select all)" }));
    expect(document.querySelectorAll(".e-grid-row").length).toBe(0);
  });
});

describe("Delay Report on a phone", () => {
  it("shows the delay table, not cards", async () => {
    planningBackend(employeePlanner(), {
      "GET /api/planning/opening": designOpening(), "GET /api/planning/context": designContext(), "GET /api/planning/delays": designDelays(),
    });
    renderApp("/planning/delays");
    expect(await screen.findByRole("table", { name: "Delay Order Details", hidden: true })).toBeTruthy();
    expect(screen.queryByRole("region", { name: "Delay Order Details cards" })).toBeNull();
  });
});
