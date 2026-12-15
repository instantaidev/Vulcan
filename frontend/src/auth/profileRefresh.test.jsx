// @vitest-environment jsdom
import { act, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { setAuthMode, setUnauthorizedHandler } from "../api/client.js";
import { LOCAL_CONFIG, fakeServer } from "../test/fakeServer.js";
import F from "../test/managementFixtures.json";
import { renderApp } from "../test/render.jsx";

// Roles live in BigQuery and change without a restart: the SPA re-reads who it is, so the sidebar and controls follow.
let session;
function backend() {
  return fakeServer({
    "GET /api/auth/config": { ...LOCAL_CONFIG, audiences: ["employee", "management"], dataSources: [{ id: "simulated", label: "Simulated data", enabled: true }], defaultDataSource: "simulated" },
    "GET /api/auth/session": () => session,
    "GET /api/health": { ok: true, mode: "simulated" },
    "GET /api/live/status": { enabled: false },
    "GET /api/planning/context": F.context,
    "GET /api/planning/overview": F.overview,
    "GET /api/planning/delays/by-customer": F.delays,
    "GET /api/planning/delays/lines": F.lines,
    "GET /api/planning/search": F.search,
    "GET /api/me/preferences": { emailNotifications: true, dashboardAlerts: true, marketingUpdates: true },
  });
}
// Let a minute pass until the app has asked who it is again (the timer may be set a moment after the page shows).
async function nextRead(server) {
  const before = server.callsTo("GET /api/auth/session").length;
  for (let i = 0; i < 4 && server.callsTo("GET /api/auth/session").length === before; i++) {
    await act(async () => { vi.advanceTimersByTime(61_000); });
  }
}
const links = () => within(screen.getByRole("navigation", { name: "Main" })).getAllByRole("link").map((a) => a.textContent.trim());

beforeEach(() => { setAuthMode("local"); setUnauthorizedHandler(null); session = F.session; vi.useFakeTimers({ shouldAdvanceTime: true }); });
afterEach(() => { vi.useRealTimers(); });

describe("Profile refresh", () => {
  it("a view removed from the role disappears from the sidebar within a minute, without a reload", async () => {
    const server = backend();
    renderApp("/planning/sales-overview");
    await screen.findByRole("navigation", { name: "Main" });
    expect(links()).toEqual(["Sales Overview", "Frozen Plan & Efficiency", "Delays By Customer", "Settings"]);
    const reads = server.callsTo("GET /api/auth/session").length;
    session = { ...F.session, views: F.session.views.filter((v) => v.id !== "customer-delays") };
    await nextRead(server);
    await waitFor(() => expect(links()).toEqual(["Sales Overview", "Frozen Plan & Efficiency", "Settings"]));
    expect(server.callsTo("GET /api/auth/session").length).toBeGreaterThan(reads);
  });

  it("a removed capability reaches the controls too, and an unchanged profile causes no change", async () => {
    const server = backend();
    renderApp("/settings");
    expect(await screen.findByRole("link", { name: /Manage users/ })).toBeTruthy();
    await nextRead(server);
    expect(screen.getByRole("link", { name: /Manage users/ })).toBeTruthy(); // same profile: nothing flickers
    session = { ...F.session, capabilities: ["all-departments", "email-reports"] };
    await nextRead(server);
    await waitFor(() => expect(screen.queryByRole("link", { name: /Manage users/ })).toBeNull());
  });
});
