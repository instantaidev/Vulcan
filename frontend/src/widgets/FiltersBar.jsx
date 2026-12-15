import { useState } from "react";
import { useAgentWidget } from "../agent/AgentRegistry.jsx";
import { ENTITIES, OPS_BY_TYPE, OP_LABELS, normalizeFilter } from "../entities.jsx";

export default function FiltersBar({ entity, filters, onAdd, onRemove, onClear }) {
  const fields = ENTITIES[entity].filterFields;
  const [field, setField] = useState(fields[0].field);
  const def = fields.find((f) => f.field === field);
  const [op, setOp] = useState(OPS_BY_TYPE[def.type][0]);
  const [value, setValue] = useState("");
  const [value2, setValue2] = useState("");
  const [error, setError] = useState("");

  const changeField = (f) => {
    const d = fields.find((x) => x.field === f);
    setField(f); setOp(OPS_BY_TYPE[d.type][0]); setValue(""); setValue2(""); setError("");
  };

  const submit = () => {
    const res = normalizeFilter(entity, { field, op, value: op === "between" ? [value, value2] : value });
    if (res.error) return setError(res.error);
    setError(""); onAdd(res.filter); setValue(""); setValue2("");
  };

  const agent = useAgentWidget({
    id: "filters", kind: "filters", description: "Filters bar for the table below",
    getState: () => ({ filters, availableFields: fields.map((f) => ({ field: f.field, type: f.type, ops: OPS_BY_TYPE[f.type], values: f.values })) }),
    actions: {
      apply: {
        description: "Add a filter {field, op, value}",
        validate: (a) => normalizeFilter(entity, a).error || null,
        target: () => 'button[data-role="add-filter"]',
        run: (a) => onAdd(normalizeFilter(entity, a).filter),
      },
      clear: {
        description: "Remove all filters",
        target: () => 'button[data-role="clear-filters"]',
        run: () => onClear(),
      },
    },
  });

  const input = (v, set, placeholder) => {
    if (def.type === "enum") {
      return <select value={v} onChange={(e) => set(e.target.value)}><option value="">Select…</option>{def.values.map((x) => <option key={x}>{x}</option>)}</select>;
    }
    if (def.type === "bool") {
      return <select value={v} onChange={(e) => set(e.target.value)}><option value="">Select…</option><option>true</option><option>false</option></select>;
    }
    return <input type={def.type === "date" ? "date" : def.type === "num" ? "number" : "text"} value={v} placeholder={placeholder} onChange={(e) => set(e.target.value)}
                  onKeyDown={(e) => e.key === "Enter" && submit()} />;
  };

  return (
    <section className="filters" {...agent}>
      <div className="filter-row">
        <select value={field} onChange={(e) => changeField(e.target.value)}>
          {fields.map((f) => <option key={f.field} value={f.field}>{f.label}</option>)}
        </select>
        <select value={op} onChange={(e) => setOp(e.target.value)}>
          {OPS_BY_TYPE[def.type].map((o) => <option key={o} value={o}>{OP_LABELS[o]}</option>)}
        </select>
        {input(value, setValue, op === "between" ? "from" : "value")}
        {op === "between" && input(value2, setValue2, "to")}
        <button data-role="add-filter" onClick={submit}>Add filter</button>
        {filters.length > 0 && <button data-role="clear-filters" className="ghost" onClick={onClear}>Clear all</button>}
      </div>
      {error && <div className="filter-error">{error}</div>}
      {filters.length > 0 && (
        <div className="chips">
          {filters.map((f, i) => (
            <span key={`${f.field}-${f.op}-${i}`} className="chip">
              {fields.find((x) => x.field === f.field)?.label || f.field} {OP_LABELS[f.op]} {Array.isArray(f.value) ? f.value.join(" – ") : String(f.value)}
              <button aria-label="Remove filter" onClick={() => onRemove(i)}>×</button>
            </span>
          ))}
        </div>
      )}
    </section>
  );
}
