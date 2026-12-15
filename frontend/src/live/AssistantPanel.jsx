import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api } from "../api/client.js";
import { createDispatcher } from "../agent/dispatcher.js";
import { useAgentRegistry } from "../agent/AgentRegistry.jsx";
import { usePersona } from "../auth/AuthContext.jsx";
import { IDLE_MS, LiveClient } from "./liveClient.js";

const UNAVAILABLE = "Gemini is not configured. Set GEMINI_API_KEY in backend/.env and restart the backend.";
const STATUS_TEXT = {
  connecting: "Connecting…", listening: "Listening", speaking: "Speaking", acting: "Working on it…",
  reconnecting: "Reconnecting…",
};

const argSummary = (args) => {
  const s = Object.entries(args || {}).map(([k, v]) => `${k}=${typeof v === "object" ? JSON.stringify(v) : v}`).join(", ");
  return s.length > 60 ? `${s.slice(0, 57)}…` : s;
};

export default function AssistantPanel({ configured }) {
  const registry = useAgentRegistry();
  const navigate = useNavigate();
  const { profile } = usePersona();
  // Refs keep the dispatcher stable: a live session keeps the one it started with, and `navigate`
  // changes identity on every route change.
  const profileRef = useRef(profile);
  profileRef.current = profile;
  const navigateRef = useRef(navigate);
  navigateRef.current = navigate;
  const debug = useRef(new URLSearchParams(window.location.search).get("agentDebug") === "1");

  const [available, setAvailable] = useState(configured);
  const [status, setStatus] = useState({ state: "disconnected", detail: "" });
  const [messages, setMessages] = useState([]);
  const [tools, setTools] = useState([]);
  const [open, setOpen] = useState(true);
  const [draft, setDraft] = useState("");
  const clientRef = useRef(null);
  const logRef = useRef(null);
  const seq = useRef(0);

  // Leaving the shell (switch persona / logout) ends the session and releases the microphone.
  useEffect(() => () => clientRef.current?.stop(), []);

  useEffect(() => { logRef.current?.scrollTo({ top: logRef.current.scrollHeight }); }, [messages, tools]);

  const dispatch = useMemo(
    () => createDispatcher({ registry, navigate: (path) => navigateRef.current(path), getProfile: () => profileRef.current }),
    [registry],
  );

  // Debug only (?agentDebug=1): lets browser tests send the tool calls the model would send.
  useEffect(() => {
    if (!debug.current) return undefined;
    window.__dispatch = dispatch;
    return () => { delete window.__dispatch; };
  }, [dispatch]);

  const handlers = {
    onStatus: (state, detail) => setStatus({ state, detail }),
    onTranscript: (role, text) => setMessages((prev) => {
      const last = prev[prev.length - 1];
      if (last && last.role === role && !last.done) return [...prev.slice(0, -1), { ...last, text: last.text + text }];
      return [...prev, { id: ++seq.current, role, text, done: false }];
    }),
    onTurnComplete: () => setMessages((prev) => prev.map((m, i) => (i === prev.length - 1 ? { ...m, done: true } : m))),
    onTool: (entry) => setTools((prev) => {
      const i = prev.findIndex((t) => t.id === entry.id);
      return i === -1 ? [...prev.slice(-7), entry] : prev.map((t, j) => (j === i ? entry : t));
    }),
    onFailure: (err) => { if (err.status === 503) setAvailable(false); },
  };

  const toggle = () => {
    const live = clientRef.current;
    if (live?.active) { live.stop(); return; }
    setMessages([]);
    setTools([]);
    const client = new LiveClient({
      fetchToken: () => api("/api/live/token", { method: "POST" }),
      dispatch,
      handlers,
    });
    clientRef.current = client;
    client.start(); // synchronous up to the first await: keeps the user gesture for audio
  };

  const send = (e) => {
    e.preventDefault();
    clientRef.current?.sendText(draft);
    if (draft.trim()) setMessages((prev) => [...prev, { id: ++seq.current, role: "user", text: draft, done: true }]);
    setDraft("");
  };

  if (!available) {
    return <div className="assistant assistant-off" title={UNAVAILABLE}>Assistant unavailable</div>;
  }

  const live = ["connecting", "listening", "speaking", "acting", "reconnecting"].includes(status.state);
  const label = status.state === "error" ? status.detail
    : status.state === "disconnected" ? (status.detail || "Tap the mic and ask for anything")
    : STATUS_TEXT[status.state];

  return (
    <div className={`assistant ${open ? "open" : ""}`}>
      {open && (
        <div className="assistant-body">
          <div className="assistant-head">
            <strong>Assistant</strong>
            <span className={`assistant-status ${status.state}`}>{label}</span>
            <button className="ghost" aria-label="Minimize" onClick={() => setOpen(false)}>–</button>
          </div>
          <div className="assistant-log" ref={logRef}>
            {!messages.length && !tools.length && (
              <p className="assistant-hint">Try: “show me 50 rows”, “sort by net value”, or “what’s on screen?”</p>
            )}
            {messages.map((m) => <p key={m.id} className={`msg ${m.role}`}>{m.text}</p>)}
            {tools.map((t) => (
              <div key={t.id} className={`tool ${t.status}`} title={t.result?.error || ""}>
                <span className="tool-dot" />
                <code>{t.name}</code> <span>{argSummary(t.args)}</span>
                {t.status === "error" && <span className="tool-err"> — {t.result?.error}</span>}
              </div>
            ))}
          </div>
          {live && (
            <form className="assistant-type" onSubmit={send}>
              <input value={draft} onChange={(e) => setDraft(e.target.value)} placeholder="…or type a request" />
            </form>
          )}
          <div className="assistant-foot">Ends after {IDLE_MS / 60000} min without speech</div>
        </div>
      )}
      <button
        className={`mic ${status.state}`}
        onClick={() => { if (!open) { setOpen(true); if (live) return; } toggle(); }}
        aria-label={live ? "Stop assistant" : "Start assistant"}
        title={live ? "Stop" : "Talk to the assistant"}
      >
        {live ? "■" : "🎙"}
      </button>
    </div>
  );
}
