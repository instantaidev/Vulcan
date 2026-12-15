// @vitest-environment jsdom
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";
import { setAuthMode, setUnauthorizedHandler } from "../../api/client.js";
import { employeePlanner, planningBackend } from "../../test/planningFixtures.js";
import { renderApp } from "../../test/render.jsx";
import { designContext, designOpening } from "../fixtures.js";

const where = () => screen.getByTestId("location").textContent;
beforeEach(() => { setAuthMode("demo"); setUnauthorizedHandler(null); globalThis.fetch = undefined; });

const PREFS = { emailNotifications: true, dashboardAlerts: true, marketingUpdates: true };
function open(extra = {}, profile = {}) {
  const server = planningBackend(employeePlanner(profile), {
    "GET /api/planning/opening": designOpening(), "GET /api/planning/context": designContext(), "GET /api/me/preferences": PREFS, ...extra,
  });
  renderApp("/settings");
  return server;
}
const panel = (name) => screen.findByRole(name === "Profile Update" ? "form" : "region", { name });

describe("Employee Settings", () => {
  it("shows the heading, description and the profile banner", async () => {
    open();
    expect(await screen.findByRole("heading", { name: "Settings" })).toBeTruthy();
    expect(screen.getByText("Manage your profile, preferences and account settings.")).toBeTruthy();
    const banner = await panel("Your profile");
    expect(within(banner).getByRole("heading", { name: "Mitul Planner" })).toBeTruthy();
    for (const text of ["mitul@vulcan.com", "MMP Planner", "Vulcan Technologies", "Not set", "Member Since", "Jan 2025"]) expect(banner.textContent).toContain(text);
  });

  it("shows the designation as the role when there is one, and the location when stored", async () => {
    open({}, { designation: "Senior Planner", location: "Bengaluru, KA" });
    const banner = await panel("Your profile");
    expect(banner.textContent).toContain("Senior Planner"); expect(banner.textContent).toContain("Bengaluru, KA");
    expect(banner.textContent).not.toContain("Not set");
  });

  it("fills the Profile Update form; email is read-only and the phone field is disabled", async () => {
    open();
    await panel("Profile Update");
    expect(screen.getByLabelText("Full Name").value).toBe("Mitul Planner");
    expect(screen.getByLabelText("Email Address").readOnly).toBe(true);
    const phone = screen.getByLabelText("Phone Number");
    expect(phone.disabled).toBe(true); expect(phone.placeholder).toBe("Not stored yet");
    expect(screen.getByLabelText("Designation")).toBeTruthy();
  });

  it("saves the name and designation and shows the new name everywhere", async () => {
    const server = open({ "PUT /api/me/profile": (call) => ({ ...employeePlanner(), fullName: call.body.fullName, name: call.body.fullName, designation: call.body.designation || null }) });
    await panel("Profile Update");
    const user = userEvent.setup();
    await user.clear(screen.getByLabelText("Full Name")); await user.type(screen.getByLabelText("Full Name"), "Mitul Kumar");
    await user.type(screen.getByLabelText("Designation"), "Senior Planner");
    await user.click(screen.getByRole("button", { name: /Save Changes/ }));
    await waitFor(() => expect(server.calls.find((c) => c.method === "PUT" && c.path === "/api/me/profile")?.body).toEqual({ fullName: "Mitul Kumar", designation: "Senior Planner" }));
    expect(await screen.findByText("Profile saved.")).toBeTruthy();
    expect(within(await panel("Your profile")).getByRole("heading", { name: "Mitul Kumar" })).toBeTruthy();
    expect(screen.getByRole("link", { name: /Mitul, Senior Planner/ })).toBeTruthy(); // the top bar
  });

  it("refuses an empty name without a request", async () => {
    const server = open();
    await panel("Profile Update");
    const user = userEvent.setup();
    await user.clear(screen.getByLabelText("Full Name"));
    await user.click(screen.getByRole("button", { name: /Save Changes/ }));
    expect((await screen.findByRole("alert")).textContent).toBe("Enter your name.");
    expect(server.calls.some((c) => c.method === "PUT")).toBe(false);
  });

  it("shows the server's message when saving fails", async () => {
    open({ "PUT /api/me/profile": { status: 422, body: { detail: "Use at most 80 characters for the name." } } });
    await panel("Profile Update");
    await userEvent.setup().click(screen.getByRole("button", { name: /Save Changes/ }));
    expect((await screen.findByRole("alert")).textContent).toContain("Use at most 80 characters");
  });

  it("Change Password opens Forgot Password with the user's email and sends nothing yet", async () => {
    const server = open();
    await panel("Security");
    await userEvent.setup().click(screen.getByRole("link", { name: /Change Password/ }));
    await waitFor(() => expect(where()).toBe("/forgot-password"));
    expect((await screen.findByLabelText("Enter work Email address")).value).toBe("mitul@vulcan.com");
    expect(server.calls.some((c) => c.path === "/api/auth/password/forgot")).toBe(false);
  });

  it("draws Two-Factor Authentication and Active Sessions as Coming soon and they do nothing", async () => {
    const server = open();
    const security = await panel("Security");
    expect(security.querySelectorAll(".e-soon")).toHaveLength(2);
    expect(within(security).getAllByText("Coming soon", { selector: ".e-soon" })).toHaveLength(2);
    const twoFactor = within(security).getByRole("switch", { name: /Two-Factor Authentication/ });
    expect(twoFactor.disabled).toBe(true); expect(twoFactor.getAttribute("aria-checked")).toBe("false");
    await userEvent.setup().click(within(security).getByText("Active Sessions"));
    expect(where()).toBe("/settings");
    expect(server.calls.filter((c) => c.method !== "GET")).toHaveLength(0);
  });

  it("loads the notification switches, saves a change and keeps it", async () => {
    const server = open({ "PUT /api/me/preferences": (call) => ({ ...PREFS, ...call.body }) });
    const notify = await panel("Notifications");
    const marketing = await within(notify).findByRole("switch", { name: "Marketing Updates" });
    await waitFor(() => expect(marketing.disabled).toBe(false));
    expect(marketing.getAttribute("aria-checked")).toBe("true");
    await userEvent.setup().click(marketing);
    await waitFor(() => expect(server.calls.find((c) => c.method === "PUT" && c.path === "/api/me/preferences")?.body).toEqual({ marketingUpdates: false }));
    await waitFor(() => expect(marketing.getAttribute("aria-checked")).toBe("false"));
  });

  it("starts from the stored preferences", async () => {
    open({ "GET /api/me/preferences": { ...PREFS, dashboardAlerts: false } });
    const alerts = await within(await panel("Notifications")).findByRole("switch", { name: "Dashboard Alerts" });
    await waitFor(() => expect(alerts.getAttribute("aria-checked")).toBe("false"));
  });

  it("puts a switch back and says so when saving fails", async () => {
    open({ "PUT /api/me/preferences": { status: 500, body: { detail: "boom" } } });
    const notify = await panel("Notifications");
    const email = await within(notify).findByRole("switch", { name: "Email Notifications" });
    await waitFor(() => expect(email.disabled).toBe(false));
    await userEvent.setup().click(email);
    expect((await within(notify).findByRole("alert")).textContent).toContain("Could not save that setting");
    expect(email.getAttribute("aria-checked")).toBe("true");
  });

  it("switches are keyboard operable", async () => {
    const server = open({ "PUT /api/me/preferences": (call) => ({ ...PREFS, ...call.body }) });
    const email = await within(await panel("Notifications")).findByRole("switch", { name: "Email Notifications" });
    await waitFor(() => expect(email.disabled).toBe(false));
    email.focus();
    await userEvent.setup().keyboard("{Enter}");
    await waitFor(() => expect(server.calls.some((c) => c.method === "PUT" && c.path === "/api/me/preferences")).toBe(true));
  });

  it("Contact Support opens a mail to the admin contact", async () => {
    open();
    const link = await screen.findByRole("link", { name: /Contact Support/ });
    expect(link.getAttribute("href")).toMatch(/^mailto:admin@example\.com\?subject=/);
  });

  it("Logout revokes the session and opens the Login screen", async () => {
    const server = open();
    await userEvent.setup().click(await screen.findByRole("button", { name: /Logout/ }));
    await waitFor(() => expect(where()).toBe("/login"));
    expect(server.calls.some((c) => c.method === "POST" && c.path === "/api/auth/logout")).toBe(true);
  });

  it("shows Settings last in the sidebar", async () => {
    open();
    const nav = await screen.findByRole("navigation", { name: "Main" });
    const links = within(nav).getAllByRole("link");
    expect(links.at(-1).textContent.trim()).toBe("Settings");
  });
});
