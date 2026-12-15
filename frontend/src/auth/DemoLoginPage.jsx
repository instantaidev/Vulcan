import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, setDataSource } from "../api/client.js";
import DataSourceToggle, { hasChoice } from "./components/DataSourceToggle.jsx";
import { usePersona } from "./AuthContext.jsx";

export default function LoginPage() {
  const [personas, setPersonas] = useState(null);
  const [error, setError] = useState("");
  const { login, config } = usePersona();
  const [source, setSource] = useState(() => (config?.defaultDataSource) || "simulated");
  const navigate = useNavigate();

  useEffect(() => {
    api("/api/personas").then(setPersonas).catch((e) => setError(e.message));
  }, []);

  const choose = (p) => {
    setDataSource(hasChoice(config?.dataSources) ? source : config?.defaultDataSource || "simulated"); // before the first request with the persona
    login(p.id);
    navigate(p.home);
  };

  return (
    <div className="login">
      <div className="login-head">
        <h1>SAP Business Dashboard</h1>
        <p>Choose who you are signing in as.</p>
        <span className="badge mock">Simulation · no password</span>
        <div className="demo-source"><DataSourceToggle sources={config?.dataSources} value={source} onChange={setSource} /></div>
      </div>
      {error && <div className="error">Could not load personas: {error}</div>}
      <div className="persona-grid">
        {personas?.map((p) => (
          <button key={p.id} className="persona-card" onClick={() => choose(p)}>
            <span className="avatar">{p.initials}</span>
            <span className="persona-name">{p.name}</span>
            <span className="persona-role">{p.role}</span>
            <span className="persona-desc">{p.description}</span>
          </button>
        ))}
      </div>
    </div>
  );
}
