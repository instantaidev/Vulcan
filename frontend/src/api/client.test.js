import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fakeServer } from "../test/fakeServer.js";
import { api, ApiError, setAuthMode, setPersonaId, setUnauthorizedHandler } from "./client.js";

const store = {};
beforeEach(() => {
  vi.stubGlobal("sessionStorage", { getItem: (k) => store[k] ?? null, setItem: (k, v) => { store[k] = v; }, removeItem: (k) => { delete store[k]; } });
  setPersonaId("sales-manager");
});
afterEach(() => {
  setAuthMode("demo");
  setUnauthorizedHandler(null);
  setPersonaId(null);
  vi.unstubAllGlobals();
});

describe("api client", () => {
  it("demo mode: sends X-Persona as before and no CSRF header on reads", async () => {
    const s = fakeServer({ "GET /api/me": { ok: 1 } });
    await api("/api/me");
    expect(s.calls[0].headers["x-persona"]).toBe("sales-manager");
    expect(s.calls[0].headers["x-requested-with"]).toBeUndefined();
  });

  it("local mode: never sends X-Persona, includes the cookie, adds X-Requested-With on state-changing calls", async () => {
    setAuthMode("local");
    const s = fakeServer({ "POST /api/query/orders": { rows: [] }, "GET /api/dashboard": {} });
    await api("/api/query/orders", { method: "POST", body: { top: 5 } });
    await api("/api/dashboard");
    const [post, get] = s.calls;
    expect(post.headers["x-persona"]).toBeUndefined();
    expect(post.headers["x-requested-with"]).toBe("fetch");
    expect(post.headers["content-type"]).toBe("application/json");
    expect(post.credentials).toBe("same-origin");
    expect(get.headers["x-requested-with"]).toBeUndefined();
    expect(get.headers["x-persona"]).toBeUndefined();
  });

  it("parses backend error shapes: code, message, Retry-After and the whole body", async () => {
    fakeServer({ "POST /x": { status: 429, headers: { "Retry-After": "900" }, body: { code: "too_many_attempts", message: "Slow down", attemptsLeft: 0 } } });
    const err = await api("/x", { method: "POST", body: {}, auth: true }).catch((e) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err).toMatchObject({ status: 429, code: "too_many_attempts", message: "Slow down", retryAfter: 900 });
    expect(err.data.attemptsLeft).toBe(0);
  });

  it("still understands FastAPI detail errors", async () => {
    fakeServer({ "GET /a": { status: 403, body: { detail: "Not allowed" } }, "GET /b": { status: 422, body: { detail: [{ msg: "bad" }, { msg: "worse" }] } },
      "GET /c": { status: 400, body: { detail: { code: "persona_invalid", errors: ["e1", "e2"] } } }, "GET /d": { status: 500 } });
    expect((await api("/a").catch((e) => e)).message).toBe("Not allowed");
    expect((await api("/b").catch((e) => e)).message).toBe("bad; worse");
    expect((await api("/c").catch((e) => e)).message).toBe("e1; e2");
    expect((await api("/d").catch((e) => e)).message).toBe("HTTP 500");
  });

  it("a 401 while signed in calls the unauthorized handler (local mode and demo mode)", async () => {
    const handler = vi.fn();
    setUnauthorizedHandler(handler);
    fakeServer({ "GET /api/dashboard": { status: 401, body: { code: "session_expired", message: "Your session expired." } } });
    await api("/api/dashboard").catch(() => {});
    expect(handler).toHaveBeenCalledTimes(1); // demo mode with a stored persona
    setPersonaId(null);
    setAuthMode("local");
    await api("/api/dashboard").catch(() => {});
    expect(handler).toHaveBeenCalledTimes(2);
  });

  it("a 401 on an auth call (wrong password, no session) is an answer, not an expiry", async () => {
    setAuthMode("local");
    const handler = vi.fn();
    setUnauthorizedHandler(handler);
    fakeServer({ "POST /api/auth/login": { status: 401, body: { code: "invalid_credentials", message: "Invalid email or password." } } });
    await api("/api/auth/login", { method: "POST", body: {}, auth: true }).catch(() => {});
    expect(handler).not.toHaveBeenCalled();
  });

  it("reports an unreachable backend with code 'network'", async () => {
    globalThis.fetch = vi.fn(async () => { throw new TypeError("fetch failed"); });
    const err = await api("/api/me").catch((e) => e);
    expect(err).toMatchObject({ status: 0, code: "network" });
  });
});
