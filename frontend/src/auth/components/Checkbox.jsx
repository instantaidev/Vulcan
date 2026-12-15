import { useId } from "react";

export default function Checkbox({ label, checked, onChange, ...rest }) {
  const id = `c${useId().replace(/:/g, "")}`;
  return (
    <label className="check" htmlFor={id}>
      <input id={id} type="checkbox" className="sr-only" checked={checked} onChange={(e) => onChange(e.target.checked)} {...rest} />
      <span className="check-box" aria-hidden="true">
        <svg viewBox="0 0 12 12" fill="none"><path d="M2 6.5l2.5 2.5L10 3" stroke="#fff" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" /></svg>
      </span>
      <span>{label}</span>
    </label>
  );
}
