// @vitest-environment jsdom
import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { setAuthMode, setUnauthorizedHandler } from "../../api/client.js";
import { fakeServer, LOCAL_CONFIG, PROFILE } from "../../test/fakeServer.js";
import { renderApp } from "../../test/render.jsx";

const NOT_SIGNED_IN = { status: 401, body: { code: "unauthenticated", message: "Please sign in." } };
const INVALID = { status: 401, body: { code: "invalid_credentials", message: "Invalid email or password." } };

function backend(extra = {}) {
  return fakeServer({
    "GET /api/auth/config": LOCAL_CONFIG,
    "GET /api/auth/session": NOT_SIGNED_IN,
    "POST /api/auth/login": PROFILE,
    "POST /api/auth/logout": { status: 204 },
    "GET /api/health": { ok: true, mode: "mock" },
    "GET /api/live/status": { enabled: false },
    "GET /api/dashboard": { status: 500, body: { detail: "not needed in these tests" } },
    "GET /api/me": PROFILE,
    "POST /api/auth/password/forgot": { status: 202, body: { ok: true, resendSeconds: 30, delivery: "sent to your email address" } },
    "POST /api/auth/password/otp/resend": { status: 202, body: { ok: true, resendSeconds: 30 } },
    ...extra,
  });
}

const where = () => screen.getByTestId("location").textContent;
const inputs = () => screen.getAllByRole("textbox").filter((b) => b.getAttribute("aria-label")?.startsWith("Digit"));

beforeEach(() => { setAuthMode("demo"); setUnauthorizedHandler(null); globalThis.fetch = undefined; });
afterEach(() => { vi.useRealTimers(); });

async function loginScreen() {
  if (!globalThis.fetch) backend();
  const user = userEvent.setup();
  renderApp("/login");
  await screen.findByRole("heading", { name: "Welcome back" });
  return user;
}

async function fillAndSubmit(user, email = "daniel@example.com", password = "a long enough password") {
  await user.type(screen.getByLabelText("Email address"), email);
  await user.type(screen.getByLabelText("Password"), password);
  await user.click(screen.getByRole("button", { name: "Sign in" }));
}

describe("Login screen", () => {
  it("shows the designed copy and controls", async () => {
    await loginScreen();
    expect(screen.getByText("Sign in to continue to your dashboard")).toBeTruthy();
    expect(screen.queryByRole("combobox", { name: "Login as" })).toBeNull();
    expect(screen.queryByText("Login as")).toBeNull();
    expect(screen.getByLabelText("Email address").placeholder).toBe("Enter your work email");
    expect(screen.getByLabelText("Password").type).toBe("password");
    expect(screen.getByLabelText("Remember me")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Forgot Password ?" }).getAttribute("href")).toBe("/forgot-password");
    expect(screen.getByLabelText("Password").placeholder).toBe("Enter your Password");
    expect(screen.queryByText("Data source")).toBeNull();
    expect(screen.getByRole("button", { name: "Sign in" })).toBeTruthy();
    expect(screen.getByText(/Don’t have an account\?/)).toBeTruthy();
    expect(document.activeElement).toBe(screen.getByLabelText("Email address")); // first field focused
  });

  it("Contact Administrator opens a mail message to the configured contact", async () => {
    await loginScreen();
    const link = screen.getByRole("link", { name: "Contact Administrator" });
    expect(link.getAttribute("href")).toMatch(/^mailto:admin@example\.com\?subject=/);
  });

  it("signs in and lands on the persona's home dashboard", async () => {
    const server = backend();
    const user = await loginScreen();
    await fillAndSubmit(user);
    await waitFor(() => expect(where()).toBe("/finance/revenue"));
    const call = server.callsTo("POST /api/auth/login")[0];
    expect(call.body).toEqual({ email: "daniel@example.com", password: "a long enough password", remember: false, dataSource: "simulated" });
    expect(call.headers["x-requested-with"]).toBe("fetch");
    expect(server.calls.every((c) => c.headers["x-persona"] === undefined)).toBe(true); // local mode ignores personas
    expect(await screen.findByText("Daniel Ortiz")).toBeTruthy();
  });

  it("sends Remember me", async () => {
    const server = backend();
    const user = await loginScreen();
    await user.click(screen.getByLabelText("Remember me"));
    await fillAndSubmit(user);
    await waitFor(() => expect(server.callsTo("POST /api/auth/login")[0]?.body.remember).toBe(true));
  });

  it("shows a banner on failure and clears and focuses the password field", async () => {
    backend({ "POST /api/auth/login": INVALID });
    const user = await loginScreen();
    await fillAndSubmit(user);
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toBe("Invalid email or password.");
    const pw = screen.getByLabelText("Password");
    expect(pw.value).toBe("");
    expect(document.activeElement).toBe(pw);
    expect(screen.getByLabelText("Email address").value).toBe("daniel@example.com");
    expect(where()).toBe("/login");
  });

  it("an employee outside the office network gets the office-only message and stays on login", async () => {
    const msg = "Planning pages are available only from the Vulcan office network. Please connect from the office.";
    backend({ "POST /api/auth/login": { status: 403, body: { code: "network_not_allowed", message: msg } } });
    const user = await loginScreen();
    await fillAndSubmit(user);
    expect((await screen.findByRole("alert")).textContent).toBe(msg);
    expect(where()).toBe("/login");
  });

  it("a session refused by the network rule opens login with the office-only notice", async () => {
    backend({ "GET /api/auth/session": { status: 403, body: { code: "network_not_allowed", message: "x" } } });
    renderApp("/planning/sales-plan");
    expect(await screen.findByText(/available only from the Vulcan office network/)).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Welcome back" })).toBeTruthy();
  });

  it("asks for missing fields without a request", async () => {
    const server = backend();
    const user = await loginScreen();
    await user.click(screen.getByRole("button", { name: "Sign in" }));
    expect(screen.getByText("Enter your email address.")).toBeTruthy();
    expect(document.activeElement).toBe(screen.getByLabelText("Email address"));
    await user.type(screen.getByLabelText("Email address"), "a@b.co");
    await user.click(screen.getByRole("button", { name: "Sign in" }));
    expect(screen.getByText("Enter your password.")).toBeTruthy();
    expect(server.callsTo("POST /api/auth/login")).toHaveLength(0);
  });

  it("locks the button with a live countdown on 429", async () => {
    backend({ "POST /api/auth/login": { status: 429, headers: { "Retry-After": "90" }, body: { code: "too_many_attempts", message: "Too many" } } });
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderApp("/login");
    await screen.findByRole("heading", { name: "Welcome back" });
    await fillAndSubmit(user);
    const timer = await screen.findByRole("timer");
    expect(timer.textContent).toBe("Too many attempts. Try again in 01:30.");
    expect(screen.getByRole("button", { name: "Sign in" }).disabled).toBe(true);
    await act(async () => { await vi.advanceTimersByTimeAsync(31_000); });
    expect(screen.getByRole("timer").textContent).toMatch(/Try again in 00:5\d\./);
    await act(async () => { await vi.advanceTimersByTimeAsync(60_000); });
    expect(screen.queryByRole("timer")).toBeNull();
    expect(screen.getByRole("button", { name: "Sign in" }).disabled).toBe(false);
  });

  it("a second click while the request is in flight sends nothing", async () => {
    let release;
    const gate = new Promise((r) => { release = r; });
    const server = backend({ "POST /api/auth/login": async () => { await gate; return PROFILE; } });
    const user = await loginScreen();
    await fillAndSubmit(user);
    const button = screen.getByRole("button", { name: "Sign in" });
    await waitFor(() => expect(button.disabled).toBe(true));
    expect(button.getAttribute("aria-busy")).toBe("true");
    await user.click(button);
    expect(server.callsTo("POST /api/auth/login")).toHaveLength(1);
    release();
    await waitFor(() => expect(where()).toBe("/finance/revenue"));
  });

  it("reports an unreachable backend and keeps the form editable", async () => {
    const server = backend();
    const user = await loginScreen();
    server.fetchMock.mockImplementation(async () => { throw new TypeError("offline"); });
    await fillAndSubmit(user);
    expect((await screen.findByRole("alert")).textContent).toMatch(/Could not reach the server/);
    expect(screen.getByLabelText("Email address").disabled).toBe(false);
    expect(screen.getByRole("button", { name: "Sign in" }).disabled).toBe(false);
  });

  it("toggles the password", async () => {
    const user = await loginScreen();
    await user.click(screen.getByRole("button", { name: "Show password" }));
    expect(screen.getByLabelText("Password").type).toBe("text");
    expect(screen.getByRole("button", { name: "Hide password" }).getAttribute("aria-pressed")).toBe("true");
  });

  it("lets keyboard users fill the form and submit with Enter", async () => {
    const server = backend();
    const user = await loginScreen();
    await user.keyboard("daniel@example.com{Tab}a long enough password{Enter}");
    await waitFor(() => expect(server.callsTo("POST /api/auth/login")).toHaveLength(1));
  });

  it("explains an expired session", async () => {
    // signed in, then the server answers 401 to a data call
    backend({ "GET /api/auth/session": PROFILE,
              "GET /api/dashboard": { status: 401, body: { code: "session_expired", message: "Your session expired." } } });
    renderApp("/finance/revenue");
    await waitFor(() => expect(where()).toMatch(/^\/login/));
    expect((await screen.findByRole("status")).textContent).toBe("Your session expired. Please sign in again.");
  });
});

describe("Routing and the guarded app", () => {
  it("sends a signed-out visitor to login and returns them after signing in", async () => {
    backend();
    const user = userEvent.setup();
    renderApp("/finance/billing");
    await screen.findByRole("heading", { name: "Welcome back" });
    expect(where()).toBe("/login?returnTo=%2Ffinance%2Fbilling");
    await fillAndSubmit(user);
    await waitFor(() => expect(where()).toBe("/finance/billing"));
  });

  it("ignores a returnTo that is not an internal path", async () => {
    backend();
    const user = userEvent.setup();
    renderApp("/login?returnTo=https%3A%2F%2Fevil.example%2F");
    await screen.findByRole("heading", { name: "Welcome back" });
    await fillAndSubmit(user);
    await waitFor(() => expect(where()).toBe("/finance/revenue"));
  });

  it("an already signed-in user opening /login goes to their home", async () => {
    backend({ "GET /api/auth/session": PROFILE });
    renderApp("/login");
    await waitFor(() => expect(where()).toBe("/finance/revenue"));
  });

  it("signing out revokes the session and returns to login", async () => {
    const server = backend({ "GET /api/auth/session": PROFILE });
    const user = userEvent.setup();
    renderApp("/finance/revenue");
    await user.click(await screen.findByRole("button", { name: /Daniel Ortiz/ })); // the user menu
    await user.click(await screen.findByRole("menuitem", { name: "Sign out" }));
    await waitFor(() => expect(where()).toMatch(/^\/login/));
    expect(server.callsTo("POST /api/auth/logout")).toHaveLength(1);
    expect(await screen.findByRole("heading", { name: "Welcome back" })).toBeTruthy();
  });

  it("demo mode keeps the persona picker and the old behaviour", async () => {
    const server = fakeServer({
      "GET /api/auth/config": { ...LOCAL_CONFIG, authMode: "demo" },
      "GET /api/personas": [{ id: "finance-controller", name: "Daniel Ortiz", role: "Finance Controller", initials: "DO", description: "Billing", home: "/finance/revenue" }],
      "GET /api/me": PROFILE, "GET /api/health": { ok: true, mode: "mock" }, "GET /api/live/status": { enabled: false }, "GET /api/dashboard": { status: 500, body: { detail: "x" } },
    });
    const user = userEvent.setup();
    renderApp("/login");
    expect(await screen.findByText("Simulation · no password")).toBeTruthy();
    await user.click(await screen.findByRole("button", { name: /Daniel Ortiz/ }));
    await waitFor(() => expect(where()).toBe("/finance/revenue"));
    expect(server.callsTo("GET /api/me")[0].headers["x-persona"]).toBe("finance-controller");
    expect(server.callsTo("GET /api/auth/session")).toHaveLength(0);
    expect(await screen.findByRole("button", { name: /Daniel Ortiz/ })).toBeTruthy(); // the shell's user menu
  });

  it("demo mode sends reset screens back to login", async () => {
    fakeServer({ "GET /api/auth/config": { ...LOCAL_CONFIG, authMode: "demo" }, "GET /api/personas": [] });
    renderApp("/forgot-password/verify");
    await waitFor(() => expect(where()).toBe("/login"));
  });

  it("shows a retry when the backend is down", async () => {
    globalThis.fetch = vi.fn(async () => { throw new TypeError("offline"); });
    renderApp("/login");
    expect((await screen.findByRole("alert")).textContent).toMatch(/Could not reach the backend/);
  });
});

async function toForgot(typed = "") {
  const server = backend();
  const user = await loginScreen();
  if (typed) await user.type(screen.getByLabelText("Email address"), typed);
  await user.click(screen.getByRole("link", { name: "Forgot Password ?" }));
  await screen.findByRole("heading", { name: "Forgot your Password ?" });
  return { server, user };
}

describe("Forgot Password screen", () => {
  it("shows the designed copy and controls, and opens without requesting a code", async () => {
    const { server } = await toForgot();
    expect(where()).toBe("/forgot-password");
    expect(screen.getByText("Don’t worry. Enter your email address & we’ll send you a verification code.")).toBeTruthy();
    expect(screen.getByLabelText("Enter work Email address").placeholder).toBe("Enter your work email");
    expect(screen.getByRole("button", { name: "Send OTP" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "Back to Login" })).toBeTruthy();
    expect(document.activeElement).toBe(screen.getByLabelText("Enter work Email address"));
    expect(server.callsTo("POST /api/auth/password/forgot")).toHaveLength(0);
  });

  it("carries over the email typed on Login, not through the URL", async () => {
    await toForgot("daniel@example.com");
    expect(screen.getByLabelText("Enter work Email address").value).toBe("daniel@example.com");
    expect(where()).toBe("/forgot-password");
  });

  it("Back to Login opens the Login screen", async () => {
    const { user } = await toForgot();
    await user.click(screen.getByRole("link", { name: "Back to Login" }));
    expect(await screen.findByRole("heading", { name: "Welcome back" })).toBeTruthy();
  });

  it("needs a valid email: inline error, focus, no request", async () => {
    const { server, user } = await toForgot();
    await user.click(screen.getByRole("button", { name: "Send OTP" }));
    expect(screen.getByText("Enter your work email.")).toBeTruthy();
    expect(document.activeElement).toBe(screen.getByLabelText("Enter work Email address"));
    await user.type(screen.getByLabelText("Enter work Email address"), "not-an-email");
    await user.click(screen.getByRole("button", { name: "Send OTP" }));
    expect(screen.getByText("Enter your work email.")).toBeTruthy();
    expect(server.callsTo("POST /api/auth/password/forgot")).toHaveLength(0);
  });

  it("opens the OTP screen for any well-formed email, known or not", async () => {
    const { server, user } = await toForgot("nobody@example.com");
    await user.click(screen.getByRole("button", { name: "Send OTP" }));
    await waitFor(() => expect(where()).toBe("/forgot-password/verify"));
    expect(server.callsTo("POST /api/auth/password/forgot")[0].body).toEqual({ email: "nobody@example.com" });
    expect(await screen.findByRole("heading", { name: "Verify OTP" })).toBeTruthy();
  });

  it("goes to the OTP screen with the countdown when a code was just sent (429)", async () => {
    backend({ "POST /api/auth/password/forgot": { status: 429, headers: { "Retry-After": "20" }, body: { code: "too_many_requests", message: "wait" } } });
    const user = await loginScreen();
    await user.type(screen.getByLabelText("Email address"), "daniel@example.com");
    await user.click(screen.getByRole("link", { name: "Forgot Password ?" }));
    await user.click(await screen.findByRole("button", { name: "Send OTP" }));
    await waitFor(() => expect(where()).toBe("/forgot-password/verify"));
    expect(screen.getByText("Resend code in 00:20")).toBeTruthy();
  });

  it("shows the server's message for other failures and stays on the screen", async () => {
    backend({ "POST /api/auth/password/forgot": { status: 500, body: { detail: "boom" } } });
    const user = await loginScreen();
    await user.click(screen.getByRole("link", { name: "Forgot Password ?" }));
    await user.type(await screen.findByLabelText("Enter work Email address"), "daniel@example.com");
    await user.click(screen.getByRole("button", { name: "Send OTP" }));
    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(where()).toBe("/forgot-password");
  });

  it("demo mode sends it back to login", async () => {
    fakeServer({ "GET /api/auth/config": { ...LOCAL_CONFIG, authMode: "demo" }, "GET /api/personas": [] });
    renderApp("/forgot-password");
    await waitFor(() => expect(where()).toBe("/login"));
  });
});

async function toOtp(extra = {}, config = LOCAL_CONFIG) {
  const server = backend({ "GET /api/auth/config": config, ...extra });
  const user = await loginScreen();
  await user.type(screen.getByLabelText("Email address"), "daniel@example.com");
  await user.click(screen.getByRole("link", { name: "Forgot Password ?" }));
  await user.click(await screen.findByRole("button", { name: "Send OTP" }));
  await screen.findByRole("heading", { name: "Verify OTP" });
  return { server, user };
}

describe("Verify OTP screen", () => {
  it("shows the copy, six boxes, the countdown and focuses the heading", async () => {
    await toOtp();
    expect(document.activeElement).toBe(screen.getByRole("heading", { name: "Verify OTP" }));
    expect(screen.getByText("Enter the 6- digit code sent to your email address.")).toBeTruthy();
    expect(inputs()).toHaveLength(6);
    expect(screen.getByText("Resend code in 00:30")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Verify OTP" }).disabled).toBe(true);
    expect(screen.getByRole("link", { name: "Back to Login" })).toBeTruthy();
  });

  it("uses the WhatsApp wording when that is the channel", async () => {
    await toOtp({}, { ...LOCAL_CONFIG, otpChannel: "whatsapp" });
    expect(screen.getByText("Enter the 6- digit code sent to your WhatsApp number.")).toBeTruthy();
  });

  it("enables Verify after a code is pasted, and a correct code opens Create New Password", async () => {
    const { server, user } = await toOtp({ "POST /api/auth/password/otp/verify": { resetToken: "tok-123" } });
    await user.click(inputs()[0]);
    await user.paste("482913");
    const verify = screen.getByRole("button", { name: "Verify OTP" });
    expect(verify.disabled).toBe(false);
    await user.click(verify);
    await waitFor(() => expect(where()).toBe("/reset-password"));
    expect(server.callsTo("POST /api/auth/password/otp/verify")[0].body).toEqual({ email: "daniel@example.com", code: "482913" });
    expect(await screen.findByRole("heading", { name: "Create New Password" })).toBeTruthy();
  });

  it("wrong code: attempts-left banner, boxes cleared, first box focused", async () => {
    const { user } = await toOtp({ "POST /api/auth/password/otp/verify": { status: 400, body: { code: "otp_invalid", message: "That code is not correct.", attemptsLeft: 4 } } });
    await user.click(inputs()[0]);
    await user.paste("111111");
    await user.click(screen.getByRole("button", { name: "Verify OTP" }));
    expect((await screen.findByRole("alert")).textContent).toBe("That code is not correct. 4 attempts left.");
    expect(inputs().map((i) => i.value).join("")).toBe("");
    await waitFor(() => expect(document.activeElement).toBe(inputs()[0]));
  });

  it.each([
    ["otp_expired", "That code has expired. Request a new one."],
    ["otp_locked", "Too many wrong codes. Request a new one."],
  ])("%s explains and offers a new code once the countdown allows", async (code, text) => {
    const { user } = await toOtp({ "POST /api/auth/password/otp/verify": { status: 400, body: { code, message: "x" } } });
    await user.click(inputs()[0]);
    await user.paste("111111");
    await user.click(screen.getByRole("button", { name: "Verify OTP" }));
    expect((await screen.findByRole("alert")).textContent).toBe(text);
    expect(screen.getByText(/Resend code in/)).toBeTruthy(); // still cooling down
  });

  it("counts down, then offers Resend; resend restarts the countdown and announces it", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const server = backend();
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    renderApp("/login");
    await screen.findByRole("heading", { name: "Welcome back" });
    await user.type(screen.getByLabelText("Email address"), "daniel@example.com");
    await user.click(screen.getByRole("link", { name: "Forgot Password ?" }));
    await user.click(await screen.findByRole("button", { name: "Send OTP" }));
    await screen.findByRole("heading", { name: "Verify OTP" });

    await act(async () => { await vi.advanceTimersByTimeAsync(10_000); });
    expect(screen.getByText(/Resend code in 00:(19|20)/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Resend code" })).toBeNull();
    await act(async () => { await vi.advanceTimersByTimeAsync(21_000); });
    const resend = await screen.findByRole("button", { name: "Resend code" });

    await user.click(resend);
    await waitFor(() => expect(server.callsTo("POST /api/auth/password/otp/resend")).toHaveLength(1));
    expect(server.callsTo("POST /api/auth/password/otp/resend")[0].body).toEqual({ email: "daniel@example.com" });
    expect(await screen.findByText(/Resend code in 00:(29|30)/)).toBeTruthy();
    expect(screen.getAllByRole("status").some((el) => el.textContent === "A new code has been sent.")).toBe(true);
  });

  it("direct visit without a started flow goes to login", async () => {
    backend();
    renderApp("/forgot-password/verify");
    await waitFor(() => expect(where()).toBe("/login"));
  });

  it("Back to Login clears the flow", async () => {
    const { user } = await toOtp();
    await user.click(screen.getByRole("link", { name: "Back to Login" }));
    await screen.findByRole("heading", { name: "Welcome back" });
    expect(screen.getByLabelText("Email address").value).toBe("");
  });
});

async function toNewPassword(extra = {}) {
  const { server, user } = await toOtp({ "POST /api/auth/password/otp/verify": { resetToken: "tok-123" }, ...extra });
  await user.click(inputs()[0]);
  await user.paste("482913");
  await user.click(screen.getByRole("button", { name: "Verify OTP" }));
  await screen.findByRole("heading", { name: "Create New Password" });
  return { server, user };
}

describe("Create New Password screen", () => {
  it("shows the copy and two password fields, each with its own toggle", async () => {
    await toNewPassword();
    expect(screen.getByText("Your new password must be different from your previous password.")).toBeTruthy();
    expect(screen.getByLabelText("Enter your password").type).toBe("password");
    expect(screen.getByLabelText("confirm your Password").type).toBe("password");
    expect(screen.getAllByRole("button", { name: "Show password" })).toHaveLength(2);
    expect(document.activeElement).toBe(screen.getByRole("heading", { name: "Create New Password" }));
    expect(screen.getByText("Your password must:")).toBeTruthy(); // the rules are shown up front
    expect(screen.getByText(/Be at least 12 characters long/)).toBeTruthy();
    expect(screen.getByText(/Not be one of your last 5 passwords/)).toBeTruthy();
  });

  it("ticks the rules as the user types", async () => {
    const { user } = await toNewPassword();
    const rule = (k) => document.querySelector(`[data-rule="${k}"]`);
    expect(rule("length").className).toBe("");
    await user.type(screen.getByLabelText("Enter your password"), "purple walrus drives");
    expect(rule("length").className).toBe("is-met");
    expect(rule("match").className).toBe("");
    await user.type(screen.getByLabelText("confirm your Password"), "purple walrus drives");
    expect(rule("match").className).toBe("is-met");
    expect(screen.getByLabelText("Enter your password").placeholder).toBe("Enter your Password");
    expect(screen.getByLabelText("confirm your Password").placeholder).toBe("confirm your Password");
  });

  it("direct visit without a reset token goes to login", async () => {
    backend();
    renderApp("/reset-password");
    await waitFor(() => expect(where()).toBe("/login"));
  });

  it("a mismatch shows an error under the confirm field and sends no request", async () => {
    const { server, user } = await toNewPassword();
    await user.type(screen.getByLabelText("Enter your password"), "purple walrus drives a tractor");
    await user.type(screen.getByLabelText("confirm your Password"), "something else entirely");
    await user.click(screen.getByRole("button", { name: "Update Password" }));
    expect(screen.getByText("The two passwords do not match.")).toBeTruthy();
    expect(screen.getByLabelText("confirm your Password").getAttribute("aria-invalid")).toBe("true");
    expect(server.callsTo("POST /api/auth/password/reset")).toHaveLength(0);
  });

  it("a too short password is refused locally", async () => {
    const { server, user } = await toNewPassword();
    await user.type(screen.getByLabelText("Enter your password"), "short");
    await user.click(screen.getByRole("button", { name: "Update Password" }));
    expect(screen.getByText("Use at least 12 characters.")).toBeTruthy();
    expect(server.callsTo("POST /api/auth/password/reset")).toHaveLength(0);
  });

  it("shows the server's reason under the field and stays on the screen", async () => {
    const { user } = await toNewPassword({ "POST /api/auth/password/reset": { status: 400, body: { code: "password_policy", message: "This password is too common. Choose something less guessable." } } });
    await user.type(screen.getByLabelText("Enter your password"), "password1234567");
    await user.type(screen.getByLabelText("confirm your Password"), "password1234567");
    await user.click(screen.getByRole("button", { name: "Update Password" }));
    expect(await screen.findByText("This password is too common. Choose something less guessable.")).toBeTruthy();
    expect(where()).toBe("/reset-password");
  });

  it("an expired reset token sends the user back to login with a notice", async () => {
    const { user } = await toNewPassword({ "POST /api/auth/password/reset": { status: 400, body: { code: "reset_token_invalid", message: "gone" } } });
    await user.type(screen.getByLabelText("Enter your password"), "purple walrus drives a tractor");
    await user.type(screen.getByLabelText("confirm your Password"), "purple walrus drives a tractor");
    await user.click(screen.getByRole("button", { name: "Update Password" }));
    await waitFor(() => expect(where()).toBe("/login"));
    expect((await screen.findByRole("status")).textContent).toBe("This reset session has expired. Start again from the login page.");
  });

  it("success opens Password Updated, clears the flow and Back to login shows an empty form", async () => {
    const { server, user } = await toNewPassword({ "POST /api/auth/password/reset": { ok: true } });
    await user.type(screen.getByLabelText("Enter your password"), "purple walrus drives a tractor");
    await user.type(screen.getByLabelText("confirm your Password"), "purple walrus drives a tractor");
    await user.click(screen.getByRole("button", { name: "Update Password" }));
    await waitFor(() => expect(where()).toBe("/password-updated"));
    expect(server.callsTo("POST /api/auth/password/reset")[0].body).toEqual({
      resetToken: "tok-123", newPassword: "purple walrus drives a tractor", confirmPassword: "purple walrus drives a tractor" });

    const heading = await screen.findByRole("heading", { name: "Password Updated" });
    expect(document.activeElement).toBe(heading);
    expect(screen.getByText("Your new password must be different from your previous password.")).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Back to login" }));
    await screen.findByRole("heading", { name: "Welcome back" });
    expect(screen.getByLabelText("Email address").value).toBe("");
    expect(screen.getByLabelText("Password").value).toBe("");
  });
});
