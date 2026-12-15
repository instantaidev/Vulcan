import { useId } from "react";
import { copy } from "../copy.js";

/** True when the user has a real choice: at least two sources are enabled. */
export const hasChoice = (sources) => (sources || []).filter((s) => s.enabled).length > 1;

/**
 * "Data source": Simulated data or SAP connector (a design addition: two options drawn as the design's checkboxes).
 * A disabled option says why. Hidden when only one source is enabled. Native radios: the arrow keys move between
 * the enabled options.
 */
export default function DataSourceToggle({ sources, value, onChange, dark = false }) {
  const name = `ds${useId().replace(/:/g, "")}`;
  if (!hasChoice(sources)) return null;
  const disabled = sources.filter((s) => !s.enabled);
  return (
    <div className={`datasource${dark ? " datasource--dark" : ""}`}>
      <fieldset className="datasource-box">
        <legend className="datasource-legend">{copy.login.dataSource}</legend>
        {sources.map((s) => (
          <label key={s.id} className={`ds-option${s.enabled ? "" : " ds-option--off"}`} title={s.enabled ? undefined : s.reason}>
            <input type="radio" className="sr-only" name={name} value={s.id} checked={value === s.id} disabled={!s.enabled}
              aria-describedby={s.enabled ? undefined : `${name}-${s.id}-why`} onChange={() => onChange(s.id)} />
            <span className="ds-box" aria-hidden="true">
              <svg viewBox="0 0 12 12" fill="none"><path d="M2 6.5l2.5 2.5L10 3" stroke="#fff" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" /></svg>
            </span>
            <span className="ds-label">{s.label}</span>
          </label>
        ))}
      </fieldset>
      {disabled.map((s) => <p key={s.id} id={`${name}-${s.id}-why`} className="datasource-why">{s.label}: {s.reason}</p>)}
    </div>
  );
}
