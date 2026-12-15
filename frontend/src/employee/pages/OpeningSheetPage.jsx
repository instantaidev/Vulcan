import { Link } from "react-router-dom";
import EmptyDepartment from "../../planning/components/EmptyDepartment.jsx";
import { useDepartment } from "../../planning/pageKit.jsx";
import usePlanning from "../../planning/usePlanning.js";
import { usePlanningContext } from "../../shell/PlanningContext.jsx";
import { useAuth } from "../../auth/AuthContext.jsx";
import { svg } from "../assets.js";
import { EmpHead } from "../EmployeeShell.jsx";
import { BarPairs, COLORS, DonutRing, HBarList } from "../components/charts.jsx";
import { monthShort, rupees, rupeesFit } from "../format.js";
import { useState } from "react";

// Opening Sheet – {department}: five metric cards, efficiency, two sales charts, the month list and the delay card.
const icon = (name) => svg("opening", name);

function Change({ percent, against }) {
  if (percent === null || percent === undefined) return <div className="e-cmp"><span className="e-muted">—</span>{against && <span className="e-cmp-text">vs {against}</span>}</div>;
  const up = percent >= 0;
  return (
    <div className="e-cmp">
      <span className={`e-change ${up ? "is-up" : "is-down"}`}><img src={icon(up ? "arrow-up0" : "arrow-down0")} alt="" /> {Math.abs(percent)}%</span>
      <span className="e-cmp-text">vs {against}</span>
    </div>
  );
}

function MetricCard({ tone, iconName, title, sub, value, change, children, label }) {
  return (
    <section className={`e-metric e-metric--${tone}`} aria-label={label ?? title}>
      <span className="e-accent" aria-hidden="true" />
      <span className="e-micon"><img src={icon(iconName)} alt="" /></span>
      {children}
      <h2 className="e-mtitle">{title}{sub && <small>{sub}</small>}</h2>
      <div className="e-mvalue"><b>{value}</b>{change}</div>
    </section>
  );
}

function FrozenCard({ card, month }) {
  const [open, setOpen] = useState(false);
  const title = `Frozen Targets (${monthShort(month).slice(0, 3)}) Month`;
  return (
    <section className="e-metric e-metric--sky" aria-label="Frozen Targets">
      <span className="e-accent" aria-hidden="true" />
      <span className="e-micon"><img src={icon("eye0")} alt="" /></span>
      {card.frozen ? (
        <button type="button" className="e-details" aria-expanded={open} aria-controls="e-frozen-tip" onClick={() => setOpen((o) => !o)}
          onBlur={() => setOpen(false)} onKeyDown={(e) => e.key === "Escape" && setOpen(false)}>
          <img src={icon("eye1")} alt="" /> View Details
        </button>
      ) : <span className="e-details is-off"><img src={icon("eye1")} alt="" /> View Details</span>}
      {open && card.frozen && (
        <div className="e-tip" id="e-frozen-tip" role="tooltip">
          <div className="e-tip-title"><img src={icon("lock-keyhole0")} alt="" /> Read Only</div>
          <div className="e-tip-row"><span>Target Amount</span><b>{rupees(card.target)}</b></div>
          <div className="e-tip-row"><span>Achieving Amount</span><b>{rupees(card.achieved)}</b></div>
          <div className="e-tip-row"><span>Remaining</span><b>{rupees(card.remaining)}</b></div>
        </div>
      )}
      <h2 className="e-mtitle e-mtitle--low">{title}</h2>
      <div className="e-mvalue"><b>{rupeesFit(card.frozen ? card.target : 0)}</b></div>
    </section>
  );
}

function Panel({ iconName, title, right, className = "", children, label }) {
  return (
    <section className={`e-panel ${className}`.trim()} aria-label={label ?? title}>
      <div className="e-panel-head">
        <span className="e-sicon"><img src={icon(iconName)} alt="" /></span>
        <h2>{title}</h2>
        {right}
      </div>
      {children}
    </section>
  );
}

const Legend = () => (
  <div className="e-legend" aria-hidden="true">
    <span><i style={{ background: COLORS.blue }} /> Sales (Invoiced)</span><span><i style={{ background: "#a78bfa" }} /> Target (Frozen)</span>
  </div>
);

export default function OpeningSheetPage() {
  const { profile } = useAuth();
  const { context } = usePlanningContext();
  const { param, label, empty, note } = useDepartment(context);
  const { data, loading, error, reload } = usePlanning("opening", { division: param }, { enabled: !empty });
  const department = label || profile.scopeLabel || "";
  const head = <EmpHead title={`Opening Sheet – ${department}`} description="Sales overview, monthly & quarterly sales, targets and pending sales." icon={icon("chart-no-axes-column-increasing1")} />;

  if (empty) return <>{head}<EmptyDepartment note={note} label={label} className="e-state" /></>;
  if (error && !data) {
    return <>{head}<div className="e-state" role="alert"><p>{error.message || "Something went wrong."}</p><button type="button" className="e-btn" onClick={reload}>Try again</button></div></>;
  }
  if (!data) return <>{head}<div className="e-state" role="status" aria-busy="true">Loading the opening sheet…</div></>;

  const c = data.cards;
  // EFFICIENCY_V2_EMPLOYEE on (mode "v2"): the ring is efficiency by value, the foot shows by value and by quantity
  // (Dharmesh, 30 Nov 2026). Off: the on-time line share against the 100% target, as before.
  // "invoice-ready" (client, 4 Dec 2026): (I − C + U) ÷ T, shown as one figure against 100%.
  const v2 = c.efficiency.mode === "v2";
  const eff = v2 || c.efficiency.mode === "invoice-ready" ? c.efficiency.efficiencyValue : c.efficiency.value;
  const pct = eff === null || eff === undefined ? null : Math.round(eff);
  const qty = c.efficiency.efficiencyQty;
  const qtyPct = qty === null || qty === undefined ? null : Math.round(qty);
  const monthName = monthShort(c.currentMonthly.month);
  return (
    <>
      {head}
      <div className="e-row e-cards" aria-busy={loading || undefined}>
        <MetricCard tone="blue" iconName="database0" title="Total Sales" sub={` (${monthShort(c.totalSales.from)} -${monthShort(c.totalSales.to)})`}
          value={rupeesFit(c.totalSales.value)} change={<Change percent={c.totalSales.changePercent} against={c.totalSales.against} />} />
        <MetricCard tone="violet" iconName="calendar-days1" title="Quarterly Sales" value={rupeesFit(c.quarterly.value)}
          change={<Change percent={c.quarterly.changePercent} against={c.quarterly.against ?? "last quarter"} />}>
          <p className="e-msub">( Q{c.quarterly.quarter}’{monthName.slice(-2)})</p>
        </MetricCard>
        <FrozenCard card={c.frozenTarget} month={c.frozenTarget.month} />
        <MetricCard tone="green" iconName="goal0" title="Current Monthly Sales" label="Current Monthly Sales" value={rupeesFit(c.currentMonthly.value)}
          change={<Change percent={c.currentMonthly.changePercent} against={c.currentMonthly.against} />}>
          <p className="e-msub">( {monthName})</p>
        </MetricCard>
        <MetricCard tone="amber" iconName="clock0" title="Pending Monthly Sales" value={rupeesFit(c.pendingMonthly.value)}
          change={<Change percent={c.pendingMonthly.changePercent} against={c.pendingMonthly.against} />}>
          <p className="e-msub">( {monthName})</p>
        </MetricCard>
      </div>

      <div className="e-row e-charts">
        <Panel iconName="goal1" title="Current Monthly Efficiency" className="e-eff">
          <DonutRing size={151} thickness={15} total={100} round start={-118} segments={[{ value: pct ?? 0, color: COLORS.green, label: "Actual" }]} label="Current monthly efficiency">
            {pct === null ? <span className="e-ring-none">Not frozen yet</span> : <><b>{pct}%</b><span>{v2 ? "By value" : "Efficiency"}</span></>}
          </DonutRing>
          {v2 ? (
            <div className="e-eff-foot">
              <div><span>By value</span><b>{pct === null ? "—" : `${pct}%`}</b></div>
              <i aria-hidden="true" />
              <div><span>By quantity</span><b>{qtyPct === null ? "—" : `${qtyPct}%`}</b></div>
            </div>
          ) : (
            <div className="e-eff-foot">
              <div><span>Target</span><b>{c.efficiency.target}%</b></div>
              <i aria-hidden="true" />
              <div><span>Actual</span><b>{pct === null ? "—" : `${pct}%`}{pct !== null && pct < c.efficiency.target && <img src={icon("south0")} alt="below target" />}</b></div>
            </div>
          )}
        </Panel>
        <Panel iconName="chart-no-axes-combined0" title="Monthly Sales Summary" className="e-monthly" right={<Legend />}>
          <BarPairs data={data.monthlySummary} width={448} height={191} caption="Monthly Sales Summary" barWidth={9} />
        </Panel>
        <Panel iconName="files0" title="Quarterly Sales Summary" className="e-quarterly" right={<Legend />}>
          <BarPairs data={data.quarterlySummary} width={361} height={140} caption="Quarterly Sales Summary" line="arrow" barWidth={14} />
        </Panel>
      </div>

      <div className="e-row e-bottom">
        <section className="e-panel e-months" aria-label="Monthly Sales, Last 6 Months">
          <div className="e-panel-head e-panel-head--sm">
            <span className="e-sicon e-sicon--sm"><img src={icon("chart-no-axes-column0")} alt="" /></span>
            <h2>Monthly Sales, Last 6 Months</h2>
            <span className="e-tag">₹ Amount (Rs)</span>
          </div>
          <HBarList caption="Invoiced sales of the last 6 months" rows={(data.recentSales ?? []).map((m) => ({ label: m.label, value: m.value, display: `₹ ${Math.round(m.value).toLocaleString("en-IN")}` }))} />
        </section>
        <section className="e-panel e-delay" aria-label="Delay Orders">
          <div className="e-panel-head">
            <span className="e-sicon"><img src={icon("clock1")} alt="" /></span>
            <h2>Delay Orders</h2>
            <Link to={param ? `/planning/delays?division=${encodeURIComponent(param)}` : "/planning/delays"} className="e-link">View All →</Link>
          </div>
          <span className="e-alarm"><img src={icon("alarm-clock0")} alt="" /></span>
          <p className="e-delay-label">Delay Orders</p>
          <p className="e-delay-n">{data.delayOrders}</p>
        </section>
      </div>
    </>
  );
}
