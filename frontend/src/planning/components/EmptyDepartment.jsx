/** A neutral empty state for a department that has no lines (not an error, not a blank table). */
export default function EmptyDepartment({ note, label, className = "pcard" }) {
  return (
    <section className={`${className} pempty`.trim()} role="status" aria-label={label ? `${label}: no data` : "No data"}>
      {label && <h2 className="pempty-title">{label}</h2>}
      <p className="pempty-note">{note}</p>
    </section>
  );
}
