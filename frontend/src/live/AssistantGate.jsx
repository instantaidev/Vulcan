import { lazy, Suspense, useEffect, useState } from "react";
import { api } from "../api/client.js";

// The assistant code (Gemini SDK, audio) is only downloaded when the backend switches it on.
const AssistantPanel = lazy(() => import("./AssistantPanel.jsx"));

/**
 * Phase 1 runs with ASSISTANT_ENABLED=false in backend/.env: this renders nothing at all,
 * so there is no button, no pill and no extra code in the page. Phase 2: set it to true.
 */
export default function AssistantGate() {
  const [status, setStatus] = useState(null); // null until the backend answers

  useEffect(() => {
    api("/api/live/status").then(setStatus).catch(() => setStatus({ enabled: false }));
  }, []);

  if (!status?.enabled) return null;
  return (
    <Suspense fallback={null}>
      <AssistantPanel configured={Boolean(status.configured)} />
    </Suspense>
  );
}
