import "@fontsource-variable/inter";
import "./tokens.css";
import "./shell.css";
import "../planning/planning.css";
import { useEffect, useRef, useState } from "react";
import { Navigate, Outlet, useLocation, useSearchParams } from "react-router-dom";
import AgentDebugPanel from "../agent/AgentDebugPanel.jsx";
import GhostCursor from "../agent/GhostCursor.jsx";
import { useAuth } from "../auth/AuthContext.jsx";
import AssistantGate from "../live/AssistantGate.jsx";
import RecordDrawer from "../widgets/RecordDrawer.jsx";
import { isByDepartment } from "../planning/departments.js";
import Icon from "./icons.jsx";
import MonthStrip from "./MonthStrip.jsx";
import { PlanningContextProvider, usePlanningContext } from "./PlanningContext.jsx";
import Sidebar from "./Sidebar.jsx";
import TopBar from "./TopBar.jsx";
import useFocusTrap from "./useFocusTrap.js";

// Pages that work on a month show the financial year and month strip. The Sales Plan has its own Month filter and
// the Sales Summary always shows the current financial year, as the spreadsheet does.
const STRIP_VIEWS = new Set(["plan-overview", "delays", "customer-delays", "reports"]);

function Drawer({ open, onClose, children }) {
  const ref = useRef(null);
  useFocusTrap(ref, open, onClose);
  return (
    <>
      {open && <div className="vs-scrim" onClick={onClose} aria-hidden="true" />}
      <aside ref={ref} className={`vs-side${open ? " is-open" : ""}`} role={open ? "dialog" : undefined}
        aria-modal={open ? "true" : undefined} aria-label={open ? "Menu" : undefined}>
        {open && <button type="button" className="vs-drawer-close" onClick={onClose} aria-label="Close the menu"><Icon name="close" /></button>}
        {children}
      </aside>
    </>
  );
}

/**
 * The admin (capability all-departments), and anyone with several departments, opens every planning page for one department
 * at a time (`?division=`).
 * Without one in the URL, the first department is opened, so the sidebar always has an active item.
 */
function DepartmentPage({ capabilities, views, children }) {
  const { context } = usePlanningContext();
  const byDepartment = isByDepartment(capabilities, context?.divisions ?? [], views);
  const { pathname } = useLocation();
  const [sp] = useSearchParams();
  const first = context?.divisions?.[0]?.id;
  if (byDepartment && first && !sp.get("division")) {
    const p = new URLSearchParams(sp);
    p.set("division", first);
    return <Navigate to={`${pathname}?${p}`} replace />;
  }
  return children;
}

/** The VULCAN shell for every persona: background, sidebar, top bar, month strip. Existing views sit in a white card. */
export default function VulcanShell() {
  const { profile } = useAuth();
  const { pathname } = useLocation();
  const [sp] = useSearchParams();
  const [drawer, setDrawer] = useState(false);

  useEffect(() => { setDrawer(false); }, [pathname]);

  const current = profile.views.find((v) => v.path === pathname);
  if (!current) return <Navigate to={profile.home} replace />; // a route this persona does not have
  const capabilities = profile.capabilities ?? [];

  const planning = current.entity === "sales-plan";
  return (
    <PlanningContextProvider>
      <div className="vs">
        <div className="vs-bg" aria-hidden="true" />
        <Drawer open={drawer} onClose={() => setDrawer(false)}>
          <Sidebar views={profile.views} capabilities={capabilities} onNavigate={() => setDrawer(false)} />
        </Drawer>
        <div className="vs-main">
          <TopBar onMenu={() => setDrawer(true)} />
          {STRIP_VIEWS.has(current.id) && <MonthStrip />}
          <main className="vs-content" id="vs-content" tabIndex={-1}>
            {planning ? <DepartmentPage capabilities={capabilities} views={profile.views}><Outlet /></DepartmentPage> : (
              <div className="vs-legacy">
                <h1 className="vs-legacy-title">{current.label}</h1>
                <Outlet />
              </div>
            )}
          </main>
        </div>
        <RecordDrawer />
        <GhostCursor />
        {sp.get("agentDebug") === "1" && <AgentDebugPanel />}
        <AssistantGate />
      </div>
    </PlanningContextProvider>
  );
}
