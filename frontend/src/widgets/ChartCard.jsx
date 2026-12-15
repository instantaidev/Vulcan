import { useState } from "react";
import {
  Bar, BarChart, CartesianGrid, Cell, Legend, Line, LineChart, Pie, PieChart,
  ResponsiveContainer, Tooltip, XAxis, YAxis,
} from "recharts";
import { useAgentWidget } from "../agent/AgentRegistry.jsx";
import { PALETTE } from "../format.js";

const TYPE_LABELS = { line: "Line", bar: "Bar", donut: "Donut" };
const legend = <Legend iconSize={10} formatter={(v) => <span style={{ color: "#3e4c59", fontSize: 12 }}>{v}</span>} />;

/**
 * One chart widget that can switch between chart types.
 * series: [{ key, label, color? }]; donut uses the first series and xKey as slice names.
 */
export default function ChartCard({ id, title, data, xKey, series, types = ["bar"], defaultType,
                                    colors = {}, format = (v) => v, horizontal = false, height = 260 }) {
  const [type, setType] = useState(defaultType || types[0]);

  const agent = useAgentWidget({
    id, kind: "chart", description: `Chart: ${title}`,
    getState: () => ({ title, chartType: type, availableTypes: types, points: data.length, data: data.slice(0, 12) }),
    actions: {
      changeChart: {
        description: "Switch the chart type",
        validate: (a) => (types.includes(a.chartType) ? null : `chartType must be one of: ${types.join(", ")}`),
        target: (a) => `button[data-type="${a.chartType}"]`,
        run: (a) => setType(a.chartType),
      },
    },
  });

  const color = (s, i) => s.color || PALETTE[i % PALETTE.length];
  const common = { data, margin: { left: 8, right: 8 } };

  let chart;
  if (type === "donut") {
    const s = series[0];
    chart = (
      <PieChart>
        <Pie data={data} dataKey={s.key} nameKey={xKey} innerRadius={55} outerRadius={90} paddingAngle={2}>
          {data.map((d, i) => <Cell key={d[xKey]} fill={colors[d[xKey]] || PALETTE[i % PALETTE.length]} />)}
        </Pie>
        <Tooltip formatter={format} />{legend}
      </PieChart>
    );
  } else if (type === "line") {
    chart = (
      <LineChart {...common}>
        <CartesianGrid strokeDasharray="3 3" stroke="#e5e7eb" />
        <XAxis dataKey={xKey} fontSize={12} /><YAxis fontSize={12} tickFormatter={format} />
        <Tooltip formatter={format} />{series.length > 1 && legend}
        {series.map((s, i) => <Line key={s.key} name={s.label} type="monotone" dataKey={s.key} stroke={color(s, i)} strokeWidth={2} dot={false} />)}
      </LineChart>
    );
  } else {
    chart = (
      <BarChart {...common} layout={horizontal ? "vertical" : "horizontal"}>
        <CartesianGrid strokeDasharray="3 3" stroke="#e5e7eb" horizontal={!horizontal} vertical={horizontal} />
        {horizontal
          ? (<><XAxis type="number" fontSize={12} tickFormatter={format} /><YAxis type="category" dataKey={xKey} fontSize={12} width={90} /></>)
          : (<><XAxis dataKey={xKey} fontSize={12} /><YAxis fontSize={12} tickFormatter={format} /></>)}
        <Tooltip formatter={format} />{series.length > 1 && legend}
        {series.map((s, i) => (
          <Bar key={s.key} name={s.label} dataKey={s.key} fill={color(s, i)} radius={horizontal ? [0, 4, 4, 0] : [4, 4, 0, 0]}>
            {series.length === 1 && Object.keys(colors).length > 0 && data.map((d) => <Cell key={d[xKey]} fill={colors[d[xKey]] || color(s, i)} />)}
          </Bar>
        ))}
      </BarChart>
    );
  }

  return (
    <section className="card" {...agent}>
      <div className="card-head">
        <h2>{title}</h2>
        {types.length > 1 && (
          <div className="seg">
            {types.map((t) => (
              <button key={t} data-type={t} className={t === type ? "on" : ""} onClick={() => setType(t)}>{TYPE_LABELS[t]}</button>
            ))}
          </div>
        )}
      </div>
      {data.length ? <ResponsiveContainer width="100%" height={height}>{chart}</ResponsiveContainer>
                   : <div className="empty">No data</div>}
    </section>
  );
}
