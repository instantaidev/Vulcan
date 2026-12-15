import { api } from "../api/client.js";
import { useAgentWidget } from "../agent/AgentRegistry.jsx";
import { useFetch } from "../hooks/useApi.js";
import { useViewParams } from "../hooks/useViewParams.js";

const RECORD_TYPES = ["order", "billing-document", "production-order"];
const label = (k) => k.replace(/([A-Z])/g, " $1").replace(/^./, (c) => c.toUpperCase());

// Always mounted (so the assistant can open it); renders the panel only when a record is open.
export default function RecordDrawer() {
  const { record, openRecord, closeRecord } = useViewParams();
  const { data, error, loading } = useFetch(
    () => (record ? api(`/api/records/${record.type}/${encodeURIComponent(record.id)}`) : Promise.resolve(null)),
    [record?.type, record?.id],
  );

  const agent = useAgentWidget({
    id: "record-drawer", kind: "drawer", description: "Detail drawer for a single record",
    getState: () => ({ open: Boolean(record), ...(record || {}), loading: Boolean(record) && loading,
                       error: error || undefined, record: record ? data?.record : undefined }),
    actions: {
      open: {
        description: "Open a record {type, id}",
        validate: (a) => (!RECORD_TYPES.includes(a.type) ? `type must be one of: ${RECORD_TYPES.join(", ")}` : !a.id ? "id is required" : null),
        target: (a) => `tr[data-row-key="${CSS.escape(String(a.id))}"]`,
        run: (a) => openRecord(a.type, String(a.id)),
      },
      close: { description: "Close the drawer", run: () => closeRecord() },
    },
  });

  return (
    <div {...agent}>
      {record && (
        <aside className="drawer">
          <div className="drawer-head">
            <h2>{label(record.type.replace("-", " "))} {record.id}</h2>
            <button className="ghost" onClick={closeRecord} aria-label="Close">×</button>
          </div>
          {loading && !data && <p>Loading…</p>}
          {error && <div className="error">{error}</div>}
          {data && !error && (
            <dl>
              {Object.entries(data.record).map(([k, v]) => (
                <div key={k}><dt>{label(k)}</dt><dd>{String(v ?? "–")}</dd></div>
              ))}
            </dl>
          )}
        </aside>
      )}
    </div>
  );
}
