// The agent registry lets an assistant "see" and operate the dashboard like a mouse user.
// Widgets register an id, a description, their current state and the actions they support.
import { createContext, useContext, useEffect, useMemo, useRef } from "react";

const Ctx = createContext(null);
export const useAgentRegistry = () => useContext(Ctx);

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const frame = () => new Promise((r) => requestAnimationFrame(() => r()));
const safe = (fn) => { try { return fn?.(); } catch (e) { return { error: String(e) }; } };
const rootOf = (id) => document.querySelector(`[data-agent-id="${id}"]`);

export function AgentRegistryProvider({ children }) {
  const widgets = useRef(new Map()); // id -> { id, live: { current: { kind, description, getState, actions } } }
  const cursor = useRef(null); // set by <GhostCursor/>: { clickOn(el), flash(el) }

  const api = useMemo(() => {
    const ids = () => [...widgets.current.keys()];

    // Wait until no widget is loading (a filter reloads the table; opening a record loads the drawer).
    const settle = async () => {
      await sleep(150);
      for (let waited = 0; waited < 6000; waited += 100) {
        const busy = [...widgets.current.values()].some((w) => safe(() => w.live.current.getState())?.loading);
        if (!busy) return;
        await sleep(100);
      }
    };

    return {
      register(entry) {
        widgets.current.set(entry.id, entry);
        return () => { if (widgets.current.get(entry.id) === entry) widgets.current.delete(entry.id); };
      },
      setCursor(c) { cursor.current = c; },
      ids,

      snapshot() {
        const list = ids().map((id) => {
          const live = widgets.current.get(id).live.current;
          return { id, kind: live.kind, description: live.description,
                   actions: Object.keys(live.actions || {}), state: safe(live.getState) };
        });
        const filters = list.find((w) => w.kind === "filters")?.state?.filters ?? [];
        return { route: window.location.pathname + window.location.search, filters, widgets: list };
      },

      async execute(widgetId, actionName, args = {}) {
        const entry = widgets.current.get(widgetId);
        if (!entry) {
          return { ok: false, error: `No widget '${widgetId}' on screen. Widgets on screen: ${ids().join(", ") || "none"}.` };
        }
        const live = entry.live.current;
        const action = live.actions?.[actionName];
        if (!action) {
          return { ok: false, error: `Widget '${widgetId}' does not support '${actionName}'. Supported: ${Object.keys(live.actions || {}).join(", ") || "none"}.` };
        }
        const problem = action.validate?.(args);
        if (problem) return { ok: false, error: problem };

        try {
          const root = rootOf(widgetId);
          const selector = action.target?.(args);
          const target = (selector && (root?.querySelector(selector) || document.querySelector(selector))) || root;
          if (target) await cursor.current?.clickOn(target);
          await action.run(args);
          await frame();
          await settle();
          return { ok: true, state: safe(() => widgets.current.get(widgetId)?.live.current.getState()) };
        } catch (e) {
          return { ok: false, error: String(e.message || e) };
        }
      },

      // Generic helpers (any widget can be scrolled to or highlighted).
      async scrollTo(widgetId) {
        const el = rootOf(widgetId);
        if (!el) return { ok: false, error: `No widget '${widgetId}' on screen. Widgets on screen: ${ids().join(", ") || "none"}.` };
        await cursor.current?.clickOn(el, { click: false });
        return { ok: true };
      },
      async highlight(widgetId, rowKey) {
        const root = rootOf(widgetId);
        if (!root) return { ok: false, error: `No widget '${widgetId}' on screen. Widgets on screen: ${ids().join(", ") || "none"}.` };
        const el = rowKey != null ? root.querySelector(`[data-row-key="${CSS.escape(String(rowKey))}"]`) : root;
        if (!el) return { ok: false, error: `Row '${rowKey}' is not visible in '${widgetId}'.` };
        await cursor.current?.clickOn(el, { click: false });
        return { ok: true };
      },
    };
  }, []);

  return <Ctx.Provider value={api}>{children}</Ctx.Provider>;
}

/**
 * Register a widget. Spread the returned props on the widget's root element.
 * `actions` is { name: { description, validate?(args)->string|null, target?(args)->css selector, run(args) } }
 */
export function useAgentWidget({ id, kind, description, getState, actions }) {
  const registry = useAgentRegistry();
  const live = useRef(null);
  live.current = { kind, description, getState, actions }; // always the latest closures

  useEffect(() => registry?.register({ id, live }), [registry, id]);
  return { "data-agent-id": id };
}

export { sleep };
