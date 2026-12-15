import { forwardRef, useId } from "react";

// Label + input + optional hint and error, tied together with aria-describedby / aria-invalid.
const TextField = forwardRef(function TextField(
  { label, error, hint, type = "text", className = "", children, id: idProp, ...input }, ref,
) {
  const auto = useId();
  const id = idProp || `f${auto.replace(/:/g, "")}`;
  const describedBy = [error ? `${id}-error` : null, hint ? `${id}-hint` : null].filter(Boolean).join(" ") || undefined;
  return (
    <div className={`field ${className}`.trim()}>
      <label className="field-label" htmlFor={id}>{label}</label>
      <div className="field-control">
        <input
          ref={ref} id={id} type={type} className="field-input"
          aria-invalid={error ? "true" : undefined} aria-describedby={describedBy} {...input}
        />
        {children}
      </div>
      {hint && !error && <p className="field-hint" id={`${id}-hint`}>{hint}</p>}
      {error && <p className="field-error" id={`${id}-error`}>{error}</p>}
    </div>
  );
});

export default TextField;
