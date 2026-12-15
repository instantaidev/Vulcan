// Turns Gemini tool calls into actions: UI tools go to the agent registry, data tools to the backend.
import { api, ApiError } from "../api/client.js";
import { sleep } from "./AgentRegistry.jsx";

const QUERY_ENTITIES = { query_orders: "orders", query_billing: "billing", query_production_orders: "production-orders" };
const MODEL_ROW_CAP = 100;
const DEFAULT_ROWS_FOR_MODEL = 25;

// The model sends filters as {field, op, value, valueTo}; the API wants between as [from, to].
const toApiFilter = (f) => ({ field: f.field, op: f.op, value: f.op === "between" ? [f.value, f.valueTo] : f.value });

export function createDispatcher({ registry, navigate, getProfile }) {
  const fail = (error) => ({ ok: false, error });

  async function waitForScreen(path) {
    for (let waited = 0; waited < 8000; waited += 150) {
      await sleep(150);
      const snap = registry.snapshot();
      const ready = window.location.pathname === path && snap.widgets.some((w) => w.kind !== "drawer");
      if (ready && !snap.widgets.some((w) => w.state?.loading)) return snap;
    }
    return registry.snapshot();
  }

  const ui = {
    async navigate_to({ view }) {
      const target = getProfile().views.find((v) => v.id === view);
      if (!target) return fail(`You cannot open '${view}'. Allowed views: ${getProfile().views.map((v) => v.id).join(", ")}.`);
      if (window.location.pathname !== target.path) navigate(target.path);
      const snap = await waitForScreen(target.path);
      return { ok: true, view: target.id, route: snap.route, widgets: snap.widgets.map((w) => w.id) };
    },
    async get_screen_state() {
      const { route, filters, widgets } = registry.snapshot();
      return { ok: true, route, filters, widgets };
    },
    set_table_rows: ({ widgetId, rows }) => registry.execute(widgetId, "setRows", { rows }),
    sort_table: ({ widgetId, column, direction }) => registry.execute(widgetId, "sort", { column, direction }),
    apply_filter: (f) => registry.execute("filters", "apply", toApiFilter(f)),
    clear_filters: () => registry.execute("filters", "clear", {}),
    scroll_to: ({ widgetId }) => registry.scrollTo(widgetId),
    highlight: ({ widgetId, rowKey }) =>
      rowKey != null && rowKey !== "" ? registry.execute(widgetId, "highlightRow", { key: rowKey }) : registry.highlight(widgetId),
    open_record: ({ type, id }) => registry.execute("record-drawer", "open", { type, id }),
    change_chart: ({ widgetId, chartType }) => registry.execute(widgetId, "changeChart", { chartType }),
  };

  const data = {
    async get_kpi({ name, filters }) {
      const qs = new URLSearchParams({ name });
      if (filters?.length) qs.set("filters", JSON.stringify(filters.map(toApiFilter)));
      return api(`/api/kpi?${qs}`);
    },
    get_record: ({ type, id }) => api(`/api/records/${encodeURIComponent(type)}/${encodeURIComponent(id)}`),
  };
  for (const [tool, entity] of Object.entries(QUERY_ENTITIES)) {
    data[tool] = ({ filters, top, orderBy }) => api(`/api/query/${entity}`, {
      method: "POST",
      body: {
        filters: (filters || []).map(toApiFilter),
        top: Math.min(Number(top) || DEFAULT_ROWS_FOR_MODEL, MODEL_ROW_CAP),
        orderBy: orderBy?.column ? { column: orderBy.column, direction: orderBy.direction || "asc" } : undefined,
        assistant: true, // the backend enforces the 100-row cap for the model
      },
    });
  }

  /** Always resolves with a JSON-able object; failures come back as { ok: false, error }. */
  return async function dispatch(name, args = {}) {
    if (!getProfile().tools.includes(name)) {
      return fail(`The tool '${name}' is not available to ${getProfile().role}.`);
    }
    const fn = ui[name] || data[name];
    if (!fn) return fail(`Unknown tool '${name}'.`);
    try {
      const result = await fn(args);
      return result && typeof result === "object" ? result : { ok: true, result };
    } catch (e) {
      return fail(e instanceof ApiError ? e.message : String(e?.message || e));
    }
  };
}
