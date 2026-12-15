import { useEffect, useMemo, useState } from "react";
import { Link, NavLink, useLocation, useSearchParams } from "react-router-dom";
import logo from "../assets/shell/logo-white.png";
import Icon from "./icons.jsx";
import { isByDepartment } from "../planning/departments.js";
import { usePlanningContext } from "./PlanningContext.jsx";

/** Sidebar items from the persona's views, grouped by the catalog `group` (a group of 2+ is a disclosure button). */
export function buildNav(views) {
  const items = [];
  const groups = new Map();
  for (const v of views) {
    if (v.group && !groups.has(v.group)) {
      const g = { type: "group", name: v.group, icon: v.icon, children: [] };
      groups.set(v.group, g);
      items.push(g);
    }
    if (v.group) groups.get(v.group).children.push({ view: v, to: v.path });
    else items.push({ type: "link", view: v, to: v.path });
  }
  return items.map((it) => (it.type === "group" && it.children.length === 1 ? { type: "link", ...it.children[0] } : it));
}

/** The admin's sidebar: one group per department, each with the persona's sheets opened for that department. */
export function buildDepartmentNav(views, divisions) {
  return divisions.map((d) => ({
    type: "group", name: d.label, id: d.id, icon: "factory",
    children: views.map((v) => ({ view: v, to: `${v.path}?division=${encodeURIComponent(d.id)}`, division: d.id })),
  }));
}

const isActive = (child, pathname, division) =>
  child.view.path === pathname && (child.division === undefined || child.division === division);

function Group({ group, pathname, division, onNavigate }) {
  const hasActive = group.children.some((c) => isActive(c, pathname, division));
  const [open, setOpen] = useState(hasActive);
  useEffect(() => { if (hasActive) setOpen(true); }, [hasActive]);
  const id = `vs-group-${group.id || group.name}`;
  return (
    <div className="vs-group">
      <button type="button" className={`vs-nav-item vs-group-head${hasActive ? " has-active" : ""}`} aria-expanded={open}
        aria-controls={id} onClick={() => setOpen((o) => !o)}>
        <Icon name={group.icon} /> <span>{group.name}</span>
        <Icon name={open ? "chevron-up" : "chevron-down"} size={16} className="vs-caret" />
      </button>
      {open && (
        <ul id={id} className="vs-sub">
          {group.children.map((c) => (
            <li key={c.to}>
              {/* Link, not NavLink: the same path is listed once per department, only the query tells them apart */}
              <Link to={c.to} className="vs-nav-item vs-sub-item" onClick={onNavigate}
                aria-current={isActive(c, pathname, division) ? "page" : undefined}>
                <Icon name={c.view.icon} size={18} /> <span>{c.view.label}</span>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

export default function Sidebar({ views, capabilities = [], onNavigate }) {
  const { pathname } = useLocation();
  const [sp] = useSearchParams();
  const { context } = usePlanningContext();
  const division = sp.get("division");
  const departments = context?.divisions;
  const byDepartment = isByDepartment(capabilities, departments ?? [], views);
  const nav = useMemo(
    () => (byDepartment ? buildDepartmentNav(views, departments ?? []) : buildNav(views)),
    [views, byDepartment, departments],
  );
  return (
    <nav className="vs-nav" aria-label="Main">
      <img className="vs-logo" src={logo} alt="VULCAN" width="150" height="50" />
      <div className="vs-nav-list">
        {nav.map((it) => (it.type === "group"
          ? <Group key={it.id || it.name} group={it} pathname={pathname} division={division} onNavigate={onNavigate} />
          : (
            <NavLink key={it.view.id} to={it.to} className="vs-nav-item" onClick={onNavigate}
              aria-current={it.view.path === pathname ? "page" : undefined}>
              <Icon name={it.view.icon} /> <span>{it.view.label}</span>
            </NavLink>
          )))}
      </div>
    </nav>
  );
}
