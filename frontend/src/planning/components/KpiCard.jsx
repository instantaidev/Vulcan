import Icon from "../../shell/icons.jsx";

/** A KPI card: label, value, optional sub line, progress bar, icon and a coloured left border (the designs' variants). */
export default function KpiCard({ label, value, unit, sub, tone = "default", icon, progress, progressLabel, title }) {
  return (
    <section className={`pk pk--${tone}`} aria-label={label} title={title}>
      <header className="pk-head">
        <h3 className="pk-label">{label}</h3>
        {icon && <Icon name={icon} size={22} className="pk-icon" />}
      </header>
      <p className="pk-value">{value}{unit && <small>{unit}</small>}</p>
      {progress != null && (
        <div className="pk-progress">
          <div className="pk-bar" role="progressbar" aria-valuenow={Math.round(progress)} aria-valuemin={0} aria-valuemax={100} aria-label={`${label} progress`}>
            <span style={{ width: `${Math.max(0, Math.min(progress, 100))}%` }} />
          </div>
          {progressLabel && <span className="pk-progress-label">{progressLabel}</span>}
        </div>
      )}
      {sub && <p className="pk-sub">{sub}</p>}
    </section>
  );
}
