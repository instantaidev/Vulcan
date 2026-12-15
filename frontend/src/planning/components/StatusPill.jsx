// A status is always text plus colour, never colour alone.
export default function StatusPill({ status, label, tone }) {
  const t = tone || status?.tone || "slate";
  const text = label || status?.label || "";
  return <span className={`pp pp--${t}`}>{text}</span>;
}
