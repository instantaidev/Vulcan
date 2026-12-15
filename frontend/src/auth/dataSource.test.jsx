// @vitest-environment jsdom
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { setAuthMode, setDataSource, setPersonaId, setUnauthorizedHandler } from "../api/client.js";
import { fakeServer, LOCAL_CONFIG } from "../test/fakeServer.js";
import { context, planner, planningBackend } from "../test/planningFixtures.js";
import { renderApp } from "../test/render.jsx";
import DataSourceToggle from "./components/DataSourceToggle.jsx";

const BOTH = [{ id: "simulated", label: "Simulated data", enabled: true }, { id: "sap", label: "SAP connector", enabled: true }];
const SAP_OFF = [BOTH[0], { ...BOTH[1], enabled: false, reason: "SAP connector is not configured" }];

beforeEach(() => { setAuthMode("demo"); setUnauthorizedHandler(null); globalThis.fetch = undefined; setDataSource(null); setPersonaId(null); });
afterEach(() => { setDataSource(null); setPersonaId(null); });

describe("DataSourceToggle", () => {
  it("shows both options with the default preselected", () => {
    render(<DataSourceToggle sources={BOTH} value="simulated" onChange={() => {}} />);
    expect(screen.getByRole("group", { name: "Data source" })).toBeTruthy();
    expect(screen.getByLabelText("Simulated data").checked).toBe(true);
    expect(screen.getByLabelText("SAP connector").checked).toBe(false);
  });

  it("is hidden when only one source is enabled", () => {
    const { container } = render(<DataSourceToggle sources={SAP_OFF} value="simulated" onChange={() => {}} />);
    expect(container.firstChild).toBeNull();
    const none = render(<DataSourceToggle sources={undefined} value="" onChange={() => {}} />);
    expect(none.container.firstChild).toBeNull();
  });

  it("explains a disabled option and does not let it be selected", () => {
    const sources = [...BOTH, { id: "other", label: "Other", enabled: false, reason: "Not available" }];
    let picked = null;
    render(<DataSourceToggle sources={sources} value="simulated" onChange={(v) => { picked = v; }} />);
    expect(screen.getByLabelText("Other").disabled).toBe(true);
    expect(screen.getByText("Other: Not available")).toBeTruthy();
    userEvent.setup().click(screen.getByLabelText("Other"));
    expect(picked).toBeNull();
  });

  it("moves between the enabled options with the arrow keys", async () => {
    const user = userEvent.setup();
    let value = "simulated";
    const { rerender } = render(<DataSourceToggle sources={BOTH} value={value} onChange={(v) => { value = v; }} />);
    screen.getByLabelText("Simulated data").focus();
    await user.keyboard("{ArrowDown}");
    expect(value).toBe("sap");
    rerender(<DataSourceToggle sources={BOTH} value={value} onChange={(v) => { value = v; }} />);
    screen.getByLabelText("SAP connector").focus();
    await user.keyboard("{ArrowUp}");
    expect(value).toBe("simulated");
  });
});

describe("login payload and demo header", () => {
  async function localLogin(path, sources = BOTH) {
    const server = fakeServer({
      "GET /api/auth/config": { ...LOCAL_CONFIG, dataSources: sources, defaultDataSource: "simulated" },
      "GET /api/auth/session": { status: 401, body: { code: "unauthenticated", message: "x" } },
      "POST /api/auth/login": planner(), "GET /api/health": { ok: true }, "GET /api/live/status": { enabled: false },
      "GET /api/planning/context": context(), "GET /api/planning/overview": { status: 500, body: { detail: "n/a" } },
    });
    renderApp(path);
    const user = userEvent.setup();
    await screen.findByRole("heading", { name: "Welcome back" });
    expect(screen.queryByRole("group", { name: "Data source" })).toBeNull(); // the login screen has no toggle
    await user.type(screen.getByLabelText("Email address"), "ana@example.com");
    await user.type(screen.getByLabelText("Password"), "a long enough password");
    await user.click(screen.getByRole("button", { name: "Sign in" }));
    await waitFor(() => expect(server.callsTo("POST /api/auth/login")).toHaveLength(1));
    return server.callsTo("POST /api/auth/login")[0].body.dataSource;
  }

  it("local login shows no toggle and sends the default source", async () => {
    expect(await localLogin("/login")).toBe("simulated");
  });

  it("local login sends the source named in ?dataSource= when it is enabled", async () => {
    expect(await localLogin("/login?dataSource=sap")).toBe("sap");
  });

  it("local login falls back to the default for a disabled or unknown source in the URL", async () => {
    expect(await localLogin("/login?dataSource=sap", SAP_OFF)).toBe("simulated");
    expect(await localLogin("/login?dataSource=bogus")).toBe("simulated");
  });

  it("local login sends no choice when only one source exists, and shows no toggle", async () => {
    const server = fakeServer({
      "GET /api/auth/config": { ...LOCAL_CONFIG, dataSources: SAP_OFF, defaultDataSource: "simulated" },
      "GET /api/auth/session": { status: 401, body: { code: "unauthenticated", message: "x" } },
      "POST /api/auth/login": planner(), "GET /api/health": { ok: true }, "GET /api/live/status": { enabled: false }, "GET /api/planning/context": context(),
    });
    renderApp("/login");
    const user = userEvent.setup();
    await screen.findByRole("heading", { name: "Welcome back" });
    expect(screen.queryByRole("group", { name: "Data source" })).toBeNull();
    await user.type(screen.getByLabelText("Email address"), "ana@example.com");
    await user.type(screen.getByLabelText("Password"), "a long enough password");
    await user.click(screen.getByRole("button", { name: "Sign in" }));
    await waitFor(() => expect(server.callsTo("POST /api/auth/login")).toHaveLength(1));
    expect(server.callsTo("POST /api/auth/login")[0].body.dataSource).toBe("simulated");
  });

  it("demo mode: choosing SAP and a persona makes every call carry X-Data-Source: sap", async () => {
    const server = fakeServer({
      "GET /api/auth/config": { ...LOCAL_CONFIG, authMode: "demo", dataSources: BOTH, defaultDataSource: "simulated" },
      "GET /api/personas": [{ id: "mmp-planner", name: "Anita Desai", role: "MMP Planner", initials: "AD", description: "d", home: "/planning/sales-overview" }],
      "GET /api/me": planner({ dataSource: "sap" }), "GET /api/health": { ok: true }, "GET /api/live/status": { enabled: false },
      "GET /api/planning/context": context({ source: "sap-sandbox", asOfPinned: false, sourceInfo: { source: "sap", syncedAt: new Date(Date.now() - 120000).toISOString(), asOfPinned: false } }),
      "GET /api/planning/overview": { status: 500, body: { detail: "n/a" } },
    });
    renderApp("/login");
    const user = userEvent.setup();
    await screen.findByText("Simulation · no password");
    await user.click(await screen.findByLabelText("SAP connector"));
    await user.click(await screen.findByRole("button", { name: /Anita Desai/ }));
    await waitFor(() => expect(server.callsTo("GET /api/me")).toHaveLength(1));
    expect(server.callsTo("GET /api/me")[0].headers["x-data-source"]).toBe("sap");
    expect(server.callsTo("GET /api/me")[0].headers["x-persona"]).toBe("mmp-planner");
    await waitFor(() => expect(server.callsTo("GET /api/planning/context").length).toBeGreaterThan(0));
    expect(server.callsTo("GET /api/planning/context")[0].headers["x-data-source"]).toBe("sap");
    expect(await screen.findByText(/SAP Sync: 2 min ago/)).toBeTruthy();
  });

  it("demo mode with a single enabled source sends the default and shows no toggle", async () => {
    const server = fakeServer({
      "GET /api/auth/config": { ...LOCAL_CONFIG, authMode: "demo", dataSources: SAP_OFF, defaultDataSource: "simulated" },
      "GET /api/personas": [{ id: "mmp-planner", name: "Anita Desai", role: "MMP Planner", initials: "AD", description: "d", home: "/x" }],
      "GET /api/me": planner(), "GET /api/health": { ok: true }, "GET /api/live/status": { enabled: false }, "GET /api/planning/context": context(),
    });
    renderApp("/login");
    const user = userEvent.setup();
    await screen.findByText("Simulation · no password");
    expect(screen.queryByRole("group", { name: "Data source" })).toBeNull();
    await user.click(await screen.findByRole("button", { name: /Anita Desai/ }));
    await waitFor(() => expect(server.callsTo("GET /api/me")).toHaveLength(1));
    expect(server.callsTo("GET /api/me")[0].headers["x-data-source"]).toBe("simulated");
  });
});

describe("the source pill in the shell", () => {
  it("simulated: amber pill with the as-of date", async () => {
    planningBackend();
    renderApp("/planning/sales-overview");
    expect(await screen.findByText("Simulated data · as of 24 Sep 2026")).toBeTruthy();
  });

  it("sap: green pill with the sync age", async () => {
    planningBackend(planner({ dataSource: "sap" }), {
      "GET /api/planning/context": context({ source: "sap-sandbox", asOfPinned: false, sourceInfo: { source: "sap", syncedAt: new Date(Date.now() - 2 * 60000).toISOString(), asOfPinned: false } }),
    });
    renderApp("/planning/sales-overview");
    expect(await screen.findByText(/SAP Sync: 2 min ago/)).toBeTruthy();
    expect(screen.queryByText(/Simulated data ·/)).toBeNull();
  });

  it("the user menu repeats the source and says how to change it", async () => {
    planningBackend(planner({ dataSource: "sap" }));
    renderApp("/planning/sales-overview");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: /Anita Desai/ }));
    expect(screen.getByText("Data: SAP connector")).toBeTruthy();
    expect(screen.getByText("Sign out to change the data source.")).toBeTruthy();
  });
});
