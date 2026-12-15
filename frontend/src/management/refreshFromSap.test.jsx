// @vitest-environment jsdom
// "Refresh from SAP" button (change management-sales-plan-refinements, task 7.6).
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { DATA_REFRESHED } from "../shell/dataRefreshed.js";
import { fakeServer } from "../test/fakeServer.js";
import RefreshFromSap from "./RefreshFromSap.jsx";

const URL = "/api/planning/data-refresh";
const base = { enabled: true, runnerAlive: true, canRequest: true, reason: null, latest: null, coolDownUntil: null };
const req = (status, extra = {}) => ({ id: "r1", status, requestedBy: "Bo Boss", requestedAt: "2026-12-01T05:00:00+00:00",
  startedAt: status === "queued" ? null : "2026-12-01T05:01:00+00:00", finishedAt: null, message: null, slow: false, ...extra });

describe("Refresh from SAP", () => {
  it("is hidden while it is off or no runner is alive", async () => {
    const server = fakeServer({ [`GET ${URL}`]: { ...base, enabled: false, canRequest: false } });
    const { container } = render(<RefreshFromSap />);
    await waitFor(() => expect(server.calls.length).toBe(1));
    expect(container.textContent).toBe("");
  });

  it("asks for a refresh, then shows the SAP machine starting, disabled (9 Dec 2026)", async () => {
    const server = fakeServer({
      [`GET ${URL}`]: base,
      [`POST ${URL}`]: { ...base, canRequest: false, reason: "A refresh is already in progress.", latest: req("queued", { phase: "starting" }) },
    });
    render(<RefreshFromSap />);
    const btn = await screen.findByRole("button", { name: /Refresh from SAP/ });
    await userEvent.setup().click(btn);
    await waitFor(() => expect(server.callsTo(`POST ${URL}`)).toHaveLength(1));
    const starting = await screen.findByRole("button", { name: /Starting SAP machine…/ });
    expect(starting.disabled).toBe(true);
    server.set(`GET ${URL}`, { ...base, canRequest: false, latest: req("queued", { phase: "queued" }) });
  });

  it("says it waits for the SAP machine once the machine runs", async () => {
    fakeServer({ [`GET ${URL}`]: { ...base, canRequest: false, latest: req("queued", { phase: "queued" }) } });
    render(<RefreshFromSap />);
    expect((await screen.findByRole("button", { name: /Waiting for the SAP machine…/ })).disabled).toBe(true);
  });

  it("shows a running refresh, a slow one, and a failure", async () => {
    const server = fakeServer({ [`GET ${URL}`]: { ...base, canRequest: false, latest: req("running") } });
    const { unmount } = render(<RefreshFromSap />);
    expect((await screen.findByRole("button", { name: /Refreshing… started/ })).disabled).toBe(true);
    unmount();
    server.set(`GET ${URL}`, { ...base, canRequest: false, latest: req("running", { slow: true }) });
    const second = render(<RefreshFromSap />);
    expect(await screen.findByRole("button", { name: /taking longer than usual/ })).toBeTruthy();
    second.unmount();
    server.set(`GET ${URL}`, { ...base, latest: req("failed", { message: "The SAP extraction failed." }) });
    render(<RefreshFromSap />);
    expect(await screen.findByText(/Last refresh failed: The SAP extraction failed./)).toBeTruthy();
    expect(screen.getByRole("button", { name: /Refresh from SAP/ }).disabled).toBe(false);
  });

  it("shows table progress, then the dashboard rebuild, and who started it", async () => {
    const running = (progress, extra = {}) => ({ ...base, canRequest: false, latest: req("running", { progress, ...extra }) });
    const server = fakeServer({ [`GET ${URL}`]: running({ tables: 12, total: 23, failed: [], phase: "sap" }, { trigger: "scheduled", requestedBy: "Nightly schedule (10 PM)" }) });
    const first = render(<RefreshFromSap />);
    const btn = await screen.findByRole("button", { name: /Refreshing… 12\/23 SAP tables/ });
    expect(btn.disabled).toBe(true);
    expect(btn.title).toBe("");  // no hover messages (client, 9 Dec 2026)
    first.unmount();
    server.set(`GET ${URL}`, running({ tables: 23, total: 23, failed: [], phase: "views" }));
    const second = render(<RefreshFromSap />);
    expect((await screen.findByRole("button", { name: /Rebuilding dashboard…/ })).title).toBe("");
    second.unmount();
    server.set(`GET ${URL}`, { ...base, latest: req("failed", { message: "SAP tables failed: KONV. The dashboard kept its previous data." }) });
    render(<RefreshFromSap />);
    expect(await screen.findByText(/Last refresh failed: SAP tables failed: KONV/)).toBeTruthy();
  });

  it("shows the server's reason when the request is refused", async () => {
    fakeServer({ [`GET ${URL}`]: base, [`POST ${URL}`]: { status: 409, body: { detail: "The data was refreshed less than 30 minutes ago." } } });
    render(<RefreshFromSap />);
    await userEvent.setup().click(await screen.findByRole("button", { name: /Refresh from SAP/ }));
    expect(await screen.findByText("The data was refreshed less than 30 minutes ago.")).toBeTruthy();
  });

  it("when a refresh it watched finishes, the page's data reloads by itself; opening a page after one does not (9 Dec 2026)", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const heard = [];
    const listen = () => heard.push(1);
    window.addEventListener(DATA_REFRESHED, listen);
    try {
      const server = fakeServer({ [`GET ${URL}`]: { ...base, canRequest: false, latest: req("running", { progress: { tables: 22, total: 23, failed: [], phase: "sap" } }) } });
      render(<RefreshFromSap />);
      await screen.findByRole("button", { name: /22\/23 SAP tables/ });
      server.set(`GET ${URL}`, { ...base, canRequest: false, latest: req("done", { finishedAt: "2026-12-01T05:12:00+00:00" }) });
      await vi.advanceTimersByTimeAsync(15000);  // the next status poll sees it done
      await screen.findByRole("button", { name: /Refresh from SAP/ });
      expect(heard.length).toBe(0);
      await vi.advanceTimersByTimeAsync(3000);  // a moment for the server to pick up the new build
      expect(heard.length).toBe(1);
    } finally {
      window.removeEventListener(DATA_REFRESHED, listen);
      vi.useRealTimers();
    }
  });

  it("does not reload when the page opens after a refresh already finished", async () => {
    const heard = [];
    const listen = () => heard.push(1);
    window.addEventListener(DATA_REFRESHED, listen);
    try {
      fakeServer({ [`GET ${URL}`]: { ...base, latest: req("done", { finishedAt: "2026-12-01T05:12:00+00:00" }) } });
      render(<RefreshFromSap />);
      await screen.findByRole("button", { name: /Refresh from SAP/ });
      await new Promise((r) => setTimeout(r, 3500));
      expect(heard.length).toBe(0);
    } finally {
      window.removeEventListener(DATA_REFRESHED, listen);
    }
  });
});
