import { useEffect, useState } from "react";
import { Navigate, NavLink, Outlet, useLocation, useNavigate, useSearchParams } from "react-router-dom";
import { api } from "../api/client.js";
import AgentDebugPanel from "../agent/AgentDebugPanel.jsx";
import GhostCursor from "../agent/GhostCursor.jsx";
import { usePersona } from "../auth/AuthContext.jsx";
import AssistantGate from "../live/AssistantGate.jsx";
import RecordDrawer from "../widgets/RecordDrawer.jsx";

export default function AppShell() {
  const { profile, logout, authMode } = usePersona();
  const { pathname } = useLocation();
  const navigate = useNavigate();
  const [mode, setMode] = useState("");
  const [sp] = useSearchParams();

  useEffect(() => { api("/api/health").then((h) => setMode(h.mode)).catch(() => {}); }, []);

  const current = profile.views.find((v) => v.path === pathname);
  if (!current) return <Navigate to={profile.home} replace />; // route not allowed for this persona

  const leave = async () => {
    // Signing out revokes the session on the server; unmounting the shell also ends any voice session.
    await logout();
    navigate("/login");
  };

  return (
    <div className="shell">
      <aside className="sidebar">
        <div className="brand">SAP Business Dashboard</div>
        <div className="me">
          <span className="avatar">{profile.initials}</span>
          <div>
            <div className="persona-name">{profile.name}</div>
            <div className="persona-role">{profile.role} · {profile.scopeLabel}</div>
          </div>
        </div>
        <nav>
          {profile.views.map((v) => <NavLink key={v.id} to={v.path}>{v.label}</NavLink>)}
        </nav>
        <button className="ghost switch" onClick={leave}>{authMode === "local" ? "Sign out" : "Switch persona"}</button>
      </aside>

      <main className="main">
        <header className="main-head">
          <div>
            <h1>{current.label}</h1>
            <p className="sub">Source: SAP S/4HANA Cloud {mode && <span className={`badge ${mode}`}>{mode}</span>}</p>
          </div>
        </header>
        <Outlet />
      </main>

      <RecordDrawer />
      <GhostCursor />
      {sp.get("agentDebug") === "1" && <AgentDebugPanel />}
      <AssistantGate />
    </div>
  );
}
