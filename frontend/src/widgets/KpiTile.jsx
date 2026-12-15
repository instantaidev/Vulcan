import { useAgentWidget } from "../agent/AgentRegistry.jsx";

export default function KpiTile({ id, label, value, display }) {
  const agent = useAgentWidget({
    id: `kpi-${id}`, kind: "kpi", description: `KPI tile: ${label}`,
    getState: () => ({ label, value, shown: display ?? String(value) }), actions: {},
  });
  return (
    <div className="kpi" {...agent}>
      <div className="kpi-label">{label}</div>
      <div className="kpi-value">{display ?? value}</div>
    </div>
  );
}
