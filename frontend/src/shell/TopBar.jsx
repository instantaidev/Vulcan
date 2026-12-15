import { useEffect, useRef, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { useAuth } from "../auth/AuthContext.jsx";
import { updatedAt, fyLabel, formatDate, minutesAgo } from "../planning/format.js";
import Icon from "./icons.jsx";
import usePeriod from "./usePeriod.js";
import { usePlanningContext } from "./PlanningContext.jsx";

const SOURCE_LABEL = { simulated: "Simulated data", sap: "SAP connector", bigquery: "SAP data (BigQuery)" };

export function SourcePill({ context, source }) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => { const t = setInterval(() => setNow(Date.now()), 30000); return () => clearInterval(t); }, []);
  if (!context) return <span className="vs-pill is-sim">{SOURCE_LABEL[source] || "Simulated data"}</span>;
  if (context.source === "simulated") {
    return <span className="vs-pill is-sim" title="The data on every page is simulated">Simulated data · as of {formatDate(context.asOf, "long")}</span>;
  }
  if (context.source === "bigquery") {
    const updated = updatedAt(context.sourceInfo?.syncedAt);
    return <span className="vs-pill is-live" title="When the SAP data was last updated"><span className="vs-dot" aria-hidden="true" /> {updated ? `Updated: ${updated}` : "SAP data"}</span>;
  }
  const ago = minutesAgo(context.sourceInfo?.syncedAt, now);
  return <span className="vs-pill is-live"><span className="vs-dot" aria-hidden="true" /> SAP Sync: {ago === null ? "just now" : ago === 0 ? "just now" : `${ago} min ago`}</span>;
}

function UserMenu({ profile, onSignOut }) {
  const [open, setOpen] = useState(false);
  const ref = useRef(null);
  useEffect(() => {
    if (!open) return undefined;
    const close = (e) => { if (!ref.current?.contains(e.target)) setOpen(false); };
    const esc = (e) => { if (e.key === "Escape") { setOpen(false); ref.current?.querySelector("button")?.focus(); } };
    document.addEventListener("mousedown", close);
    document.addEventListener("keydown", esc);
    return () => { document.removeEventListener("mousedown", close); document.removeEventListener("keydown", esc); };
  }, [open]);
  const portal = profile.audience === "employee" ? "Employee Portal" : "Management Portal";
  return (
    <div className="vs-user" ref={ref}>
      <button type="button" className="vs-user-btn" aria-haspopup="menu" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
        <Icon name="user" size={26} /> <span className="vs-user-name">{profile.name}</span>
        <Icon name="chevron-down" size={14} />
      </button>
      {open && (
        <div className="vs-menu" role="menu" aria-label="Account">
          <p className="vs-menu-name">{profile.name}</p>
          <p className="vs-menu-sub">{profile.role} · {profile.scopeLabel}</p>
          <p className="vs-menu-sub">{portal}</p>
          <p className="vs-menu-sub">Data: {SOURCE_LABEL[profile.dataSource] || "Simulated data"}</p>
          <p className="vs-menu-hint">Sign out to change the data source.</p>
          <button type="button" role="menuitem" className="vs-menu-item" onClick={onSignOut}>Sign out</button>
        </div>
      )}
    </div>
  );
}

export default function TopBar({ onMenu }) {
  const { profile, logout } = useAuth();
  const { context } = usePlanningContext();
  const { fy, setFy } = usePeriod();
  const navigate = useNavigate();
  const reports = profile.views.find((v) => v.id === "reports");
  const [sp] = useSearchParams();
  const division = sp.get("division"); // the admin's current department: the bell stays in it
  const bell = context?.notifications?.openDelaysWithoutReason ?? 0;
  const delays = profile.views.find((v) => v.id === "delays");
  const signOut = async () => { await logout(); navigate("/login"); };

  return (
    <header className="vs-top">
      <button type="button" className="vs-menu-btn" onClick={onMenu} aria-label="Open the menu"><Icon name="menu" size={24} /></button>
      {context && (
        <div className="vs-period">
          <label htmlFor="vs-period-fy" className="vs-eyebrow">PERIOD:</label>
          <select id="vs-period-fy" className="vs-select-dark" value={fy} onChange={(e) => setFy(Number(e.target.value))}>
            {context.fyList.map((f) => <option key={f.fy} value={f.fy}>{fyLabel(f.fy)}</option>)}
          </select>
          <span className="vs-sep" aria-hidden="true" />
          <span className="vs-week" title="Current week"><b>{context.currentWeek.label}</b></span>
          <span className="vs-week-range">{context.currentWeek.range}</span>
        </div>
      )}
      <div className="vs-top-right">
        <SourcePill context={context} source={profile.dataSource} />
        {delays && context && (
          <Link className="vs-bell" to={`${delays.path}?${division ? `division=${encodeURIComponent(division)}&` : ""}reason=none&status=open`}
            aria-label={bell === 0 ? "No delays need a reason" : `${bell} delays need a reason`}>
            <Icon name="bell" size={22} />
            {bell > 0 && <span className="vs-badge" aria-hidden="true">{bell}</span>}
          </Link>
        )}
        {reports && <Link className="vs-btn-outline" to={reports.path}><Icon name="plus" size={14} /> Create Report</Link>}
        <span className="vs-sep" aria-hidden="true" />
        <UserMenu profile={profile} onSignOut={signOut} />
      </div>
    </header>
  );
}
