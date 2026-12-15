import { useEffect, useState } from "react";
import { useAgentRegistry } from "./AgentRegistry.jsx";

// Dev tool, shown only with ?agentDebug=1: run registry actions by hand (no Gemini needed).
export default function AgentDebugPanel() {
  const registry = useAgentRegistry();
  const [snap, setSnap] = useState(registry.snapshot());
  const [widget, setWidget] = useState("");
  const [action, setAction] = useState("");
  const [args, setArgs] = useState("{}");
  const [out, setOut] = useState("");

  useEffect(() => {
    window.__agent = registry; // lets browser tests call registry.execute(...) directly
    const t = setInterval(() => setSnap(registry.snapshot()), 700);
    return () => { clearInterval(t); delete window.__agent; };
  }, [registry]);

  const w = snap.widgets.find((x) => x.id === widget);
  const run = async () => {
    try { setOut(JSON.stringify(await registry.execute(widget, action, JSON.parse(args || "{}")), null, 1)); }
    catch (e) { setOut(String(e)); }
  };

  return (
    <div className="agent-debug">
      <h3>Agent debug · {snap.widgets.length} widgets</h3>
      <select value={widget} onChange={(e) => { setWidget(e.target.value); setAction(""); }}>
        <option value="">widget…</option>
        {snap.widgets.map((x) => <option key={x.id} value={x.id}>{x.id} ({x.kind})</option>)}
      </select>
      <select value={action} onChange={(e) => setAction(e.target.value)}>
        <option value="">action…</option>
        {w?.actions.map((a) => <option key={a}>{a}</option>)}
      </select>
      <textarea rows={2} value={args} onChange={(e) => setArgs(e.target.value)} placeholder='{"rows": 50}' />
      <div className="row">
        <button disabled={!widget || !action} onClick={run}>Run</button>
        <button className="ghost" style={{ color: "#3e4c59", borderColor: "#cbd2d9" }} onClick={() => setOut(JSON.stringify(registry.snapshot(), null, 1))}>Snapshot</button>
      </div>
      {out && <pre>{out}</pre>}
    </div>
  );
}
