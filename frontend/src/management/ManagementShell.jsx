import "../employee/employee.css";
import "./management.css";
import "../shell/phone.css";
import { createContext, useContext, useEffect, useRef, useState } from "react";
import { Link, NavLink, Navigate, Outlet, useLocation, useNavigate, useSearchParams } from "react-router-dom";
import GhostCursor from "../agent/GhostCursor.jsx";
import { api } from "../api/client.js";
import { useAuth } from "../auth/AuthContext.jsx";
import AssistantGate from "../live/AssistantGate.jsx";
import { path as planningPath } from "../planning/planningApi.js";
import { divisionsOf } from "../shell/customerDivisions.js";
import { PlanningContextProvider, usePlanningContext } from "../shell/PlanningContext.jsx";
import useFocusTrap from "../shell/useFocusTrap.js";
import useIsPhone from "../shell/useIsPhone.js";
import { SyncPill, svg } from "../portal/index.js";
import { Drawer, inr } from "./components.jsx";
import Icon from "./icons.jsx";
import RefreshFromSap from "./RefreshFromSap.jsx";
import { carriedQuery } from "./useManagementFilters.js";

// The Management shell (design: `Vulcan Design Folder ( Management )`): white sidebar with four items, a top bar with
// search, the SAP Sync pill (on Sales Overview the quarter picker takes that slot), the bell and the user menu.
export const MANAGEMENT_VIEWS = new Set(["plan-overview", "customer-delays", "settings"]);
// A persona saved before the Reports page was removed may still list "reports": it still gets this shell (without that item).
const PORTAL_VIEWS = new Set([...MANAGEMENT_VIEWS, "reports"]);

/** Design D1: the Management shell is for management personas whose every view is one of the management pages. */
export const isManagementPortal = (profile) => profile?.audience === "management" && (profile.views?.length ?? 0) > 0
  && profile.views.every((v) => PORTAL_VIEWS.has(v.id));

const NAV = [
  { id: "plan-overview", label: "Sales Overview", icon: "clock-3", page: "overview" },
  // A sub-page of Sales Overview (change management-sales-and-frozen-plan-pages): no persona view of its own, so a persona
  // that may open Sales Overview may open it too.
  { id: "frozen-plan", label: "Frozen Plan & Efficiency", icon: "calendar-days", page: "frozen-plan", parent: "plan-overview", sub: "frozen-plan" },
  { id: "customer-delays", label: "Delays By Customer", icon: "chart-bars", page: "delays" },
  { id: "settings", label: "Settings", icon: "settings", page: "settings" },
];

// A page can put its own control (the quarter picker) where the SAP Sync pill sits.
const SlotCtx = createContext({ setSlot: () => {} });
export const useTopBarSlot = () => useContext(SlotCtx);

// ------------------------------------------------------------------------------------------------- line drawer
const LineCtx = createContext({ openLine: () => {} });
export const useLineDrawer = () => useContext(LineCtx);

function LineDetails({ lineId, soLine, onClose }) {
  const [state, setState] = useState({ line: null, error: null });
  useEffect(() => {
    let off = false;
    const so = (soLine || lineId).split("/")[0];
    api(planningPath("lines", { q: so, pageSize: 100 }))
      .then((d) => { if (!off) setState({ line: (d.items ?? []).find((l) => l.lineId === lineId) ?? null, error: null }); })
      .catch((error) => { if (!off) setState({ line: null, error }); });
    return () => { off = true; };
  }, [lineId, soLine]);
  const l = state.line;
  const rows = l ? [
    ["Sales order / line", `${l.salesOrder}/${l.item}/${l.scheduleLine}`], ["Customer", l.customerName], ["Department", l.divisionLabel ?? l.division],
    ["Material", l.material], ["Description", l.product], ["Order qty", l.qty], ["Open qty", l.openQty],
    ["Value", inr(l.totalPrice ?? l.value)], ["Customer delivery date", l.customerDeliveryDate], ["Planned week", l.plannedWeekDisplay ?? l.plannedWeekLabel],
    ["Status", l.statusLabel], ["Delay reason", l.delayReasonLabel || "—"], ["Remarks", l.remarks || "—"],
  ] : [];
  return (
    <Drawer title={`Order line ${soLine || lineId}`} onClose={onClose}>
      {state.error && <p role="alert">Could not load this line.</p>}
      {!state.error && !l && <p aria-live="polite">Loading…</p>}
      {l && <dl className="m-dl">{rows.map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{v ?? "—"}</dd></div>)}</dl>}
      <p className="m-note">Read-only. Planners edit their own lines.</p>
    </Drawer>
  );
}

// ------------------------------------------------------------------------------------------------------ search
function SearchBox({ placeholder }) {
  const [q, setQ] = useState("");
  const [res, setRes] = useState(null);
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1);
  const phone = useIsPhone();
  const [expanded, setExpanded] = useState(false);
  const [, setSp] = useSearchParams();
  const { openLine } = useLineDrawer();
  const listId = "m-search-list";
  useEffect(() => {
    const text = q.trim();
    if (text.length < 2) { setRes(null); return undefined; }
    const ctrl = new AbortController();
    const t = setTimeout(() => {
      api(planningPath("search", { q: text.slice(0, 50) }), { signal: ctrl.signal })
        .then((d) => { setRes(d); setOpen(true); setActive(-1); })
        .catch(() => {});
    }, 250);
    return () => { clearTimeout(t); ctrl.abort(); };
  }, [q]);
  const items = res ? [...res.customers.map((c) => ({ kind: "customer", key: `c-${c.id}`, c })), ...res.lines.map((l) => ({ kind: "line", key: `l-${l.lineId}`, l }))] : [];
  const choose = (it) => {
    setOpen(false);
    setQ("");
    setExpanded(false);
    // a customer in one department opens that department; in several, all of its departments (no division filter)
    if (it.kind === "customer") setSp((prev) => {
      const n = new URLSearchParams(prev);
      if (divisionsOf(it.c).length > 1) n.delete("division"); else n.set("division", it.c.division);
      n.set("customer", it.c.id);
      return n;
    });
    else openLine(it.l.lineId, it.l.soLine);
  };
  const onKey = (e) => {
    if (!open || !items.length) return;
    if (e.key === "ArrowDown") { e.preventDefault(); setActive((a) => (a + 1) % items.length); }
    else if (e.key === "ArrowUp") { e.preventDefault(); setActive((a) => (a <= 0 ? items.length - 1 : a - 1)); }
    else if (e.key === "Enter" && active >= 0) { e.preventDefault(); choose(items[active]); }
    else if (e.key === "Escape") setOpen(false);
  };
  // On a phone the search is an icon until tapped; then the field covers the top bar. Closing it restores the icons.
  const close = () => { setExpanded(false); setOpen(false); setQ(""); };
  if (phone && !expanded) {
    return <button type="button" className="m-search-btn" aria-label="Search orders and customers" onClick={() => setExpanded(true)}><Icon name="search" size={22} /></button>;
  }
  return (
    <div className={`m-search${phone ? " is-phone-open" : ""}`}>
      <Icon name="search" size={18} />
      <input type="search" role="combobox" autoFocus={phone} aria-label="Search orders and customers" aria-expanded={open && items.length > 0} aria-controls={listId}
        aria-autocomplete="list" aria-activedescendant={active >= 0 ? `m-opt-${items[active]?.key}` : undefined}
        placeholder={placeholder} value={q} maxLength={50} onChange={(e) => setQ(e.target.value)} onKeyDown={onKey}
        onBlur={() => setTimeout(() => setOpen(false), 150)} onFocus={() => res && setOpen(true)} />
      {phone && <button type="button" className="m-search-close" aria-label="Close search" onClick={close}><Icon name="x" size={20} /></button>}
      {open && res && (
        <ul id={listId} role="listbox" className="m-search-list">
          {!items.length && <li className="m-search-empty" role="option" aria-selected="false" aria-disabled="true">No matches</li>}
          {items.map((it, i) => (
            <li key={it.key} id={`m-opt-${it.key}`} role="option" aria-selected={i === active} className={i === active ? "is-active" : ""}
              onMouseDown={(e) => { e.preventDefault(); choose(it); }}>
              {it.kind === "customer"
                ? <><b>{it.c.name}</b><span>Customer · {(it.c.divisionLabels ?? [it.c.divisionLabel]).join(", ")}</span></>
                : <><b>{it.l.soLine}</b><span>{it.l.customer} · {it.l.material}</span></>}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

// ------------------------------------------------------------------------------------------------------- frame
const first = (text) => (text || "").trim().split(/\s+/)[0] || "";
const NAV_KEY = "m-nav-collapsed";

function Frame() {
  const { profile } = useAuth();
  const { context } = usePlanningContext();
  const { pathname, search } = useLocation();
  const [sp] = useSearchParams();
  const navigate = useNavigate();
  const [drawer, setDrawer] = useState(false);
  const [slot, setSlot] = useState(null);
  const [line, setLine] = useState(null);
  const [collapsed, setCollapsed] = useState(() => { try { return localStorage.getItem(NAV_KEY) === "1"; } catch { return false; } });
  const toggleNav = () => setCollapsed((c) => {
    try { localStorage.setItem(NAV_KEY, c ? "0" : "1"); } catch { /* storage unavailable: the choice lasts this visit */ }
    return !c;
  });
  const sideRef = useRef(null);
  useFocusTrap(sideRef, drawer, () => setDrawer(false));
  useEffect(() => { setDrawer(false); }, [pathname]);

  const byId = Object.fromEntries((profile.views ?? []).map((v) => [v.id, v]));
  const views = NAV.filter((n) => byId[n.id] || byId[n.parent] || n.id === "settings")
    .map((n) => ({ ...n, path: n.parent ? `${byId[n.parent].path}/${n.sub}` : byId[n.id]?.path ?? "/settings" }));
  // Settings has a sub-page (/settings/users): the sidebar keeps Settings active there.
  const current = views.find((v) => v.path === pathname) ?? views.find((v) => v.id === "settings" && pathname.startsWith(`${v.path}/`));
  if (!current) return <Navigate to={`${profile.home}${search}`} replace />;
  const carry = carriedQuery(sp);
  const bell = context?.notifications?.openDelaysWithoutReason ?? 0;
  const delays = views.find((v) => v.id === "customer-delays");
  const person = first(profile.fullName || profile.name);
  const settings = views.find((v) => v.id === "settings");

  return (
    <SlotCtx.Provider value={{ setSlot }}>
      <LineCtx.Provider value={{ openLine: (lineId, soLine) => setLine({ lineId, soLine }) }}>
        <div className={`emp m-portal${collapsed ? " m-portal--collapsed" : ""}`} data-page={`m-${current.page}`}>
          <a className="emp-skip" href="#emp-main">Skip to content</a>
          {drawer && <div className="emp-scrim is-open" onClick={() => setDrawer(false)} aria-hidden="true" />}
          <aside ref={sideRef} className={`emp-side m-side${drawer ? " is-open" : ""}`} role={drawer ? "dialog" : undefined} aria-modal={drawer ? "true" : undefined} aria-label={drawer ? "Menu" : undefined}>
            <div className="m-side-in">
              <div className="m-brand">
                <img src={svg("opening", "brand-wordmark0")} alt="VULCAN" />
                <span className="m-brand-mark" aria-hidden="true">V</span>
                <button type="button" className="m-nav-toggle" onClick={toggleNav} aria-expanded={!collapsed}
                  aria-label={collapsed ? "Expand the menu" : "Collapse the menu"} title={collapsed ? "Expand the menu" : "Collapse the menu"}>
                  <Icon name={collapsed ? "chevron-right" : "chevron-left"} size={18} />
                </button>
              </div>
              <nav className="m-nav" aria-label="Main">
                {views.map((v) => {
                  const active = v.id === current.id;
                  return (
                    <NavLink key={v.id} to={`${v.path}${v.id === "settings" ? "" : carry}`} className={`m-nav-item${active ? " is-active" : ""}`}
                      aria-current={active ? "page" : undefined} onClick={() => setDrawer(false)} title={collapsed ? v.label : undefined}>
                      <Icon name={v.icon} size={24} /> <span>{v.label}</span>
                    </NavLink>
                  );
                })}
              </nav>
            </div>
          </aside>
          <div className="m-work">
            <header className="m-top">
              <button type="button" className="emp-menu-btn" onClick={() => setDrawer(true)} aria-label="Open the menu"><Icon name="menu" /></button>
              <SearchBox placeholder={current.page === "overview" ? "Search by customer, product, order ID..." : "Search by SO No., Customer, Material Code..."} />
              <div className="m-top-actions">
                {slot ?? <SyncPill context={context} source={profile.dataSource} />}
                {context?.source === "bigquery" && profile?.audience === "management" && <RefreshFromSap />}
                {delays ? (
                  <Link to={`${delays.path}?${new URLSearchParams([...new URLSearchParams(carry.slice(1)), ["status", "open"]])}`} className="m-bell"
                    aria-label={bell ? `${bell} open delays have no reason` : "No open delay is missing a reason"}>
                    <Icon name="bell" size={24} />{bell > 0 && <span className="m-badge" aria-hidden="true">{bell > 99 ? "99+" : bell}</span>}
                  </Link>
                ) : null}
                <span className="m-divider" aria-hidden="true" />
                <button type="button" className="m-user" onClick={() => navigate(settings.path)} aria-label={`${person}, Management. Open Settings`}>
                  <span className="m-avatar" aria-hidden="true">{(person[0] || "?").toUpperCase()}</span>
                  <span className="m-ident"><b>{person}</b><span>Management</span></span>
                  <Icon name="chevron-down" size={20} />
                </button>
              </div>
            </header>
            <main className="m-main emp-main" id="emp-main" tabIndex={-1}><Outlet /></main>
          </div>
          {line && <LineDetails lineId={line.lineId} soLine={line.soLine} onClose={() => setLine(null)} />}
          <GhostCursor />
          <AssistantGate />
        </div>
      </LineCtx.Provider>
    </SlotCtx.Provider>
  );
}

export default function ManagementShell() {
  return <PlanningContextProvider><Frame /></PlanningContextProvider>;
}

/** The heading block of the management pages: gradient icon tile, title, description, optional tagline. */
export function MgmtHead({ icon, title, description, tagline = false }) {
  return (
    <div className="m-head">
      <div className="m-tile"><Icon name={icon} size={26} /></div>
      <div className="m-head-text">
        <h1 tabIndex={-1}>{title}</h1>
        <p>{description}</p>
      </div>
      {tagline && <div className="m-tagline" aria-hidden="true"><b>Better Planning</b><b>Stronger Tomorrow</b></div>}
    </div>
  );
}
