import "./employee.css";
import "../shell/phone.css";
import { useEffect, useRef, useState } from "react";
import { Link, NavLink, Navigate, Outlet, useLocation, useSearchParams } from "react-router-dom";
import AssistantGate from "../live/AssistantGate.jsx";
import GhostCursor from "../agent/GhostCursor.jsx";
import { useAuth } from "../auth/AuthContext.jsx";
import { isByDepartment } from "../planning/departments.js";
import { updatedAt, minutesAgo } from "../planning/format.js";
import { PlanningContextProvider, usePlanningContext } from "../shell/PlanningContext.jsx";
import useFocusTrap from "../shell/useFocusTrap.js";
import { NAV_ICONS, svg } from "./assets.js";

// The Employee shell (design: `Vulcan Design Folder ( Employee )`): white sidebar, top bar, page content.
// The four design frames differ a little, so the page key picks the numbers (employee.css: .emp[data-page=...]).
const PAGE_KEY = { "opening-sheet": "opening", "sales-plan": "planning", delays: "delay", settings: "settings" };

const first = (text) => (text || "").trim().split(/\s+/)[0] || "";

export function SyncPill({ context, source }) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => { const t = setInterval(() => setNow(Date.now()), 30000); return () => clearInterval(t); }, []);
  const mode = context?.source ?? source;
  const live = mode === "sap-sandbox" || mode === "bigquery" || source === "sap" || source === "bigquery";
  if (!live) return <span className="emp-sync is-sim" title="The data on every page is simulated"><span className="emp-dot" aria-hidden="true" /><span className="emp-sync-text">Simulated data</span></span>;
  if (mode === "bigquery" || source === "bigquery") {
    const updated = updatedAt(context?.sourceInfo?.syncedAt);
    return <span className="emp-sync" title="When the SAP data was last updated"><span className="emp-dot" aria-hidden="true" /><span className="emp-sync-text">{updated ? `Updated: ${updated}` : "SAP data"}</span></span>;
  }
  const ago = minutesAgo(context?.sourceInfo?.syncedAt, now);
  return <span className="emp-sync"><span className="emp-dot" aria-hidden="true" /><span className="emp-sync-text">SAP Sync: {ago ? `${ago} min ago` : "just now"}</span></span>;
}

const SHEET_LABEL = { "opening-sheet": "Opening Sheet", "sales-plan": "Planning Week Update", delays: "Delay Report" };

function Nav({ views, department, onNavigate, collapsed }) {
  const { pathname } = useLocation();
  return (
    <nav className="emp-nav" aria-label="Main">
      {views.map((v) => {
        const active = pathname === v.path;
        const [page, name] = NAV_ICONS[v.id][active ? "active" : "idle"];
        const label = v.id === "opening-sheet" ? `Opening Sheet-${department}` : SHEET_LABEL[v.id] ?? v.label;
        return (
          <NavLink key={v.id} to={v.path} className={`emp-nav-item${active ? " is-active" : ""}`} aria-current={active ? "page" : undefined} onClick={onNavigate} title={collapsed ? label : undefined}>
            <img src={svg(page, name)} alt="" /> <span>{label}</span>
          </NavLink>
        );
      })}
    </nav>
  );
}

/** A member of several departments (or the admin): one group per department, each with the three sheets for that department. */
function DepartmentNav({ views, departments, division, onNavigate, collapsed }) {
  const { pathname } = useLocation();
  const sheets = views.filter((v) => SHEET_LABEL[v.id]);
  const others = views.filter((v) => !SHEET_LABEL[v.id]);
  const [open, setOpen] = useState(() => new Set(division ? [division] : []));
  useEffect(() => { if (division) setOpen((o) => (o.has(division) ? o : new Set([...o, division]))); }, [division]);
  const toggle = (id) => setOpen((o) => { const n = new Set(o); if (n.has(id)) n.delete(id); else n.add(id); return n; });
  return (
    <nav className="emp-nav" aria-label="Main">
      {departments.map((d) => {
        const shown = open.has(d.id);
        const hasActive = division === d.id && sheets.some((v) => v.path === pathname);
        return (
          <div key={d.id} className="emp-group">
            <button type="button" className={`emp-nav-item emp-nav-group${hasActive ? " has-active" : ""}`} aria-expanded={shown} aria-controls={`emp-sub-${d.id}`} onClick={() => toggle(d.id)} title={collapsed ? d.label : undefined}>
              <span>{d.label}</span><span className="emp-caret" aria-hidden="true">{shown ? "▴" : "▾"}</span>
            </button>
            {shown && (
              <ul id={`emp-sub-${d.id}`} className="emp-sub">
                {sheets.map((v) => {
                  const active = pathname === v.path && division === d.id;
                  const [page, name] = NAV_ICONS[v.id][active ? "active" : "idle"];
                  return (
                    <li key={v.id}>
                      <Link to={`${v.path}?division=${encodeURIComponent(d.id)}`} className={`emp-nav-item emp-nav-sub${active ? " is-active" : ""}`} aria-current={active ? "page" : undefined} onClick={onNavigate} title={collapsed ? `${d.label}: ${SHEET_LABEL[v.id]}` : undefined}>
                        <img src={svg(page, name)} alt="" /> <span>{SHEET_LABEL[v.id]}</span>
                      </Link>
                    </li>
                  );
                })}
              </ul>
            )}
          </div>
        );
      })}
      {others.map((v) => {
        const active = pathname === v.path;
        const [page, name] = NAV_ICONS[v.id][active ? "active" : "idle"];
        return (
          <NavLink key={v.id} to={v.path} className={`emp-nav-item${active ? " is-active" : ""}`} aria-current={active ? "page" : undefined} onClick={onNavigate} title={collapsed ? v.label : undefined}>
            <img src={svg(page, name)} alt="" /> <span>{v.label}</span>
          </NavLink>
        );
      })}
    </nav>
  );
}

const NAV_KEY = "emp-nav-collapsed";

function Frame() {
  const { profile } = useAuth();
  const { context } = usePlanningContext();
  const { pathname } = useLocation();
  const [sp] = useSearchParams();
  const [drawer, setDrawer] = useState(false);
  const [collapsed, setCollapsed] = useState(() => { try { return localStorage.getItem(NAV_KEY) === "1"; } catch { return false; } });
  const toggleNav = () => setCollapsed((c) => {
    try { localStorage.setItem(NAV_KEY, c ? "0" : "1"); } catch { /* storage unavailable: the choice lasts this visit */ }
    return !c;
  });
  const drawerRef = useRef(null);
  useFocusTrap(drawerRef, drawer, () => setDrawer(false));
  useEffect(() => { setDrawer(false); }, [pathname]);

  // Settings belongs to every employee, even when the stored persona predates it (the page works on the account, not the persona).
  const own = profile.views.filter((v) => NAV_ICONS[v.id]);
  const views = own.some((v) => v.id === "settings") ? own : [...own, { id: "settings", label: "Settings", path: "/settings" }];
  const current = views.find((v) => v.path === pathname);
  if (!current) return <Navigate to={profile.home} replace />;
  // Several departments: each sheet opens for one department at a time (?division=); the first one is the default.
  const departments = context?.divisions ?? [];
  const byDepartment = isByDepartment(profile.capabilities ?? [], departments, views);
  const division = sp.get("division") || "";
  if (byDepartment && SHEET_LABEL[current.id] && !departments.some((d) => d.id === division) && departments.length) {
    const p = new URLSearchParams(sp);
    p.set("division", departments[0].id);
    return <Navigate to={`${pathname}?${p}`} replace />;
  }
  const delays = views.find((v) => v.id === "delays");
  const bell = context?.notifications?.openDelaysWithoutReason ?? 0;
  const department = profile.scopeLabel || "";
  const settings = views.find((v) => v.id === "settings");
  const person = first(profile.fullName || profile.name);
  const role = profile.designation || profile.role;

  return (
    <div className={`emp${collapsed ? " emp--collapsed" : ""}`} data-page={PAGE_KEY[current.id]}>
      <a className="emp-skip" href="#emp-main">Skip to content</a>
      {drawer && <div className="emp-scrim is-open" onClick={() => setDrawer(false)} aria-hidden="true" />}
      <aside ref={drawerRef} className={`emp-side${drawer ? " is-open" : ""}`} role={drawer ? "dialog" : undefined} aria-modal={drawer ? "true" : undefined} aria-label={drawer ? "Menu" : undefined}>
        <div className="emp-side-in">
          <div className="emp-brand">
            <img src={svg("opening", "brand-wordmark0")} alt="VULCAN" />
            <span className="emp-brand-mark" aria-hidden="true">V</span>
            <button type="button" className="emp-nav-toggle" onClick={toggleNav} aria-expanded={!collapsed}
              aria-label={collapsed ? "Expand the menu" : "Collapse the menu"} title={collapsed ? "Expand the menu" : "Collapse the menu"}>
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <path d={collapsed ? "m9 18 6-6-6-6" : "m15 18-6-6 6-6"} />
              </svg>
            </button>
          </div>
          {byDepartment
            ? <DepartmentNav views={views} departments={departments} division={division} onNavigate={() => setDrawer(false)} collapsed={collapsed} />
            : <Nav views={views} department={department} onNavigate={() => setDrawer(false)} collapsed={collapsed} />}
        </div>
      </aside>
      <div className="emp-work">
        <div className="emp-top" role="banner">
          <button type="button" className="emp-menu-btn" onClick={() => setDrawer(true)} aria-label="Open the menu">
            <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true"><path d="M4 6h16M4 12h16M4 18h16" /></svg>
          </button>
          <div className="emp-top-in">
            <SyncPill context={context} source={profile.dataSource} />
            {delays ? (
              <Link to={`${delays.path}?${byDepartment && division ? `division=${encodeURIComponent(division)}&` : ""}needsReason=1`} className="emp-bell" aria-label={bell ? `${bell} delays need a reason` : "No delays need a reason"}>
                <img src={svg("opening", "bell0")} alt="" />{bell > 0 && <span className="emp-badge" aria-hidden="true">{bell}</span>}
              </Link>
            ) : <span className="emp-bell"><img src={svg("opening", "bell0")} alt="" /></span>}
            <span className="emp-divider" aria-hidden="true" />
            <Link to={settings?.path ?? "/settings"} className="emp-user" aria-label={`${person}, ${role}. Open Settings`} style={{ textDecoration: "none" }}>
              <span className="emp-avatar" aria-hidden="true">{(person[0] || "?").toUpperCase()}</span>
              <span className="emp-ident"><b>{person}</b><span>{role}</span></span>
              {PAGE_KEY[current.id] === "settings" && <img className="emp-user-chev" src={svg("settings", "chevron-down0")} alt="" />}
            </Link>
          </div>
        </div>
        <main className="emp-main" id="emp-main" tabIndex={-1}><Outlet /></main>
      </div>
      <GhostCursor />
      <AssistantGate />
    </div>
  );
}

export default function EmployeeShell() {
  return <PlanningContextProvider><Frame /></PlanningContextProvider>;
}

/** The heading block every Employee page starts with: icon tile, title and description. */
export function EmpHead({ title, description, icon }) {
  return (
    <div className="emp-head">
      <div className="emp-tile"><img src={icon} alt="" /></div>
      <div>
        <h1 className="emp-title" tabIndex={-1}>{title}</h1>
        {description && <p className="emp-desc">{description}</p>}
      </div>
    </div>
  );
}
