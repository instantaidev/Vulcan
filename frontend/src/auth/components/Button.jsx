import Spinner from "./Spinner.jsx";

// Primary button. While `loading` it is disabled, shows a spinner and keeps its label (for assistive technology).
export default function Button({ loading = false, disabled = false, children, type = "submit", ...rest }) {
  return (
    <button type={type} className="btn" disabled={disabled || loading} aria-busy={loading || undefined} {...rest}>
      {loading && <Spinner />}
      <span>{children}</span>
    </button>
  );
}
