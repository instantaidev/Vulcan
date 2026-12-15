import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createDispatcher } from "./dispatcher.js";

const PROFILE = {
  role: "Production Manager",
  tools: ["navigate_to", "get_screen_state", "set_table_rows", "sort_table", "apply_filter", "clear_filters", "scroll_to",
          "highlight", "open_record", "change_chart", "get_kpi", "get_record", "query_production_orders"],
  views: [{ id: "production-overview", path: "/production/overview" }, { id: "production-orders", path: "/production/orders" }],
};

function setup() {
  const calls = { execute: [], scrollTo: [], highlight: [], navigate: [], fetch: [] };
  const registry = {
    execute: async (...a) => { calls.execute.push(a); return { ok: true, state: {} }; },
    scrollTo: async (id) => { calls.scrollTo.push(id); return { ok: true }; },
    highlight: async (...a) => { calls.highlight.push(a); return { ok: true }; },
    snapshot: () => ({ route: globalThis.window.location.pathname, filters: [], widgets: [{ id: "production-orders-table", kind: "table", state: {} }] }),
  };
  const navigate = (path) => { calls.navigate.push(path); globalThis.window.location.pathname = path; };
  const dispatch = createDispatcher({ registry, navigate, getProfile: () => PROFILE });
  return { calls, dispatch };
}

const jsonResponse = (status, body) => ({ ok: status < 400, status, json: async () => body });

beforeEach(() => {
  globalThis.window = { location: { pathname: "/production/overview", search: "" } };
});
afterEach(() => vi.unstubAllGlobals());

describe("permissions", () => {
  it("refuses tools the persona does not have, and unknown tools", async () => {
    const { dispatch } = setup();
    expect(await dispatch("query_billing", {})).toEqual({ ok: false, error: "The tool 'query_billing' is not available to Production Manager." });
    const profileWithGhost = { ...PROFILE, tools: [...PROFILE.tools, "teleport"] };
    const d = createDispatcher({ registry: {}, navigate() {}, getProfile: () => profileWithGhost });
    expect((await d("teleport", {})).error).toMatch(/Unknown tool/);
  });

  it("navigate_to only opens the persona's own views", async () => {
    const { dispatch, calls } = setup();
    const r = await dispatch("navigate_to", { view: "billing-documents" });
    expect(r.ok).toBe(false);
    expect(r.error).toMatch(/production-overview, production-orders/);
    expect(calls.navigate).toEqual([]);
  });
});

describe("UI tools", () => {
  it("navigate_to changes the route and waits for the new screen", async () => {
    const { dispatch, calls } = setup();
    const r = await dispatch("navigate_to", { view: "production-orders" });
    expect(calls.navigate).toEqual(["/production/orders"]);
    expect(r).toMatchObject({ ok: true, view: "production-orders", route: "/production/orders", widgets: ["production-orders-table"] });
  });

  it("maps each UI tool onto the right registry action", async () => {
    const { dispatch, calls } = setup();
    await dispatch("set_table_rows", { widgetId: "t", rows: 50 });
    await dispatch("sort_table", { widgetId: "t", column: "plannedQty", direction: "desc" });
    await dispatch("apply_filter", { field: "status", op: "eq", value: "Released" });
    await dispatch("apply_filter", { field: "plannedQty", op: "between", value: "100", valueTo: "500" });
    await dispatch("clear_filters", {});
    await dispatch("open_record", { type: "production-order", id: "1079521" });
    await dispatch("change_chart", { widgetId: "c", chartType: "bar" });
    await dispatch("highlight", { widgetId: "t", rowKey: "1079521" });
    await dispatch("highlight", { widgetId: "t" });
    await dispatch("scroll_to", { widgetId: "t" });
    expect(calls.execute).toEqual([
      ["t", "setRows", { rows: 50 }],
      ["t", "sort", { column: "plannedQty", direction: "desc" }],
      ["filters", "apply", { field: "status", op: "eq", value: "Released" }],
      ["filters", "apply", { field: "plannedQty", op: "between", value: ["100", "500"] }],
      ["filters", "clear", {}],
      ["record-drawer", "open", { type: "production-order", id: "1079521" }],
      ["c", "changeChart", { chartType: "bar" }],
      ["t", "highlightRow", { key: "1079521" }],
    ]);
    expect(calls.highlight).toEqual([["t"]]);
    expect(calls.scrollTo).toEqual(["t"]);
  });

  it("get_screen_state returns the registry snapshot", async () => {
    const { dispatch } = setup();
    expect(await dispatch("get_screen_state")).toMatchObject({ ok: true, route: "/production/overview", filters: [] });
  });

  it("passes registry failures straight back to the model", async () => {
    const dispatch = createDispatcher({
      registry: { execute: async () => ({ ok: false, error: "No widget 'x' on screen. Widgets on screen: a, b." }) },
      navigate() {}, getProfile: () => PROFILE,
    });
    expect(await dispatch("set_table_rows", { widgetId: "x", rows: 5 })).toEqual({ ok: false, error: "No widget 'x' on screen. Widgets on screen: a, b." });
  });
});

describe("data tools", () => {
  it("query tools cap rows at 100, default to 25 and flag the call as the assistant's", async () => {
    const { dispatch } = setup();
    const fetchMock = vi.fn(async () => jsonResponse(200, { ok: true, rows: [], total: 0 }));
    vi.stubGlobal("fetch", fetchMock);
    await dispatch("query_production_orders", { top: 1000, filters: [{ field: "overdue", op: "eq", value: "true" }], orderBy: { column: "scheduledEnd" } });
    await dispatch("query_production_orders", {});
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/api/query/production-orders");
    expect(JSON.parse(init.body)).toEqual({ filters: [{ field: "overdue", op: "eq", value: "true" }], top: 100, orderBy: { column: "scheduledEnd", direction: "asc" }, assistant: true });
    expect(JSON.parse(fetchMock.mock.calls[1][1].body)).toMatchObject({ top: 25, filters: [], assistant: true });
  });

  it("get_kpi sends the KPI name and filters", async () => {
    const { dispatch } = setup();
    const fetchMock = vi.fn(async () => jsonResponse(200, { ok: true, value: 26 }));
    vi.stubGlobal("fetch", fetchMock);
    const r = await dispatch("get_kpi", { name: "overdueOrders", filters: [{ field: "material", op: "contains", value: "R100" }] });
    expect(r.value).toBe(26);
    const url = new URL(fetchMock.mock.calls[0][0], "http://x");
    expect(url.pathname).toBe("/api/kpi");
    expect(url.searchParams.get("name")).toBe("overdueOrders");
    expect(JSON.parse(url.searchParams.get("filters"))).toEqual([{ field: "material", op: "contains", value: "R100" }]);
  });

  it("get_record encodes the id", async () => {
    const { dispatch } = setup();
    const fetchMock = vi.fn(async () => jsonResponse(200, { ok: true, record: {} }));
    vi.stubGlobal("fetch", fetchMock);
    await dispatch("get_record", { type: "production-order", id: "a/b" });
    expect(fetchMock.mock.calls[0][0]).toBe("/api/records/production-order/a%2Fb");
  });

  it("turns backend errors into { ok: false, error } for the model", async () => {
    const { dispatch } = setup();
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse(400, { detail: "Unknown filter field 'password'. Allowed fields: order, material." })));
    expect(await dispatch("query_production_orders", { filters: [{ field: "password", op: "eq", value: "x" }] }))
      .toEqual({ ok: false, error: "Unknown filter field 'password'. Allowed fields: order, material." });
  });

  it("turns an unreachable backend into a readable error", async () => {
    const { dispatch } = setup();
    vi.stubGlobal("fetch", vi.fn(async () => { throw new TypeError("Failed to fetch"); }));
    const r = await dispatch("get_record", { type: "production-order", id: "1" });
    expect(r.ok).toBe(false);
    expect(r.error).toMatch(/Could not reach the backend/);
  });
});
