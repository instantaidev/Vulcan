// Gemini Live session: token -> direct browser connection, audio in/out, tool calls, resilience.
import { GoogleGenAI, Modality } from "@google/genai";
import { startMic } from "./audio/micCapture.js";
import { PcmPlayer } from "./audio/player.js";

export const IDLE_MS = 2 * 60 * 1000;
const IDLE_CHECK_MS = 5000;
const SPEECH_LEVEL = 0.015; // mic loudness (0..1) that counts as the user speaking
const MAX_RECONNECTS = 3;

// Default connector: the real SDK. Tests inject a fake.
async function sdkConnect({ token, model, config, callbacks }) {
  const ai = new GoogleGenAI({ apiKey: token, httpOptions: { apiVersion: "v1alpha" } });
  return ai.live.connect({ model, config, callbacks });
}

/**
 * States: disconnected | connecting | listening | speaking | acting | reconnecting | error
 * handlers: onStatus(state, detail), onTranscript(role, text), onTurnComplete(), onTool(entry)
 */
export class LiveClient {
  constructor({ fetchToken, dispatch, handlers, connect = sdkConnect, micStarter = startMic, createPlayer = () => new PcmPlayer(), now = () => Date.now() }) {
    Object.assign(this, { fetchToken, dispatch, handlers, connect, micStarter, createPlayer, now });
    this.state = "disconnected";
    this.session = null;
    this.mic = null;
    this.player = null;
    this.handle = null; // latest session resumption handle
    this.gen = 0; // identifies the current connection so callbacks from old ones are ignored
    this.stopped = true;
    this.reconnecting = false;
    this.reconnects = 0;
    this.lastActivity = 0;
    this.toolQueue = Promise.resolve();
    this.idleTimer = null;
  }

  get active() { return !this.stopped; }

  setState(state, detail = "") {
    this.state = state;
    this.handlers.onStatus?.(state, detail);
  }

  /** Call from a click handler: audio contexts need a user gesture. */
  async start() {
    if (!this.stopped) return;
    this.stopped = false;
    this.reconnects = 0;
    this.handle = null;
    this.toolQueue = Promise.resolve();
    this.setState("connecting");
    this.player = this.createPlayer();
    this.player.onIdle = () => { if (this.state === "speaking") this.setState("listening"); };
    try {
      // Microphone first: if it is denied we never spend a token or open a session.
      const mic = await this.micStarter((chunk) => this.onMic(chunk));
      if (this.stopped) { mic.stop(); return; } // user hit stop while the permission prompt was open
      this.mic = mic;
      await this.openSession();
      this.lastActivity = this.now();
      this.idleTimer = setInterval(() => this.checkIdle(), IDLE_CHECK_MS);
    } catch (e) {
      this.fail(e);
    }
  }

  async openSession() {
    const gen = ++this.gen;
    const { token, model } = await this.fetchToken();
    const config = {
      responseModalities: [Modality.AUDIO],
      sessionResumption: this.handle ? { handle: this.handle } : {},
      contextWindowCompression: { slidingWindow: {} },
      inputAudioTranscription: {},
      outputAudioTranscription: {},
    };
    const mine = (fn) => (arg) => { if (gen === this.gen) fn(arg); };
    const session = await this.connect({
      token, model, config,
      callbacks: { onopen: () => {}, onmessage: mine((m) => this.onMessage(m)), onerror: mine((e) => this.onError(e)), onclose: mine((e) => this.onClose(e)) },
    });
    if (gen !== this.gen || this.stopped) { session.close(); return; }
    this.session = session;
  }

  // ------------------------------------------------------------------ audio in
  onMic({ base64, level }) {
    if (level > SPEECH_LEVEL) this.lastActivity = this.now();
    if (!this.session || this.state === "reconnecting") return;
    try {
      this.session.sendRealtimeInput({ audio: { data: base64, mimeType: "audio/pcm;rate=16000" } });
    } catch { /* socket closing; onClose handles it */ }
  }

  /** Typed input, for when speaking isn't an option. */
  sendText(text) {
    if (!this.session || !text.trim()) return;
    this.lastActivity = this.now();
    this.session.sendRealtimeInput({ text });
  }

  // ----------------------------------------------------------- server messages
  onMessage(msg) {
    if (msg.setupComplete) {
      this.reconnects = 0;
      this.setState("listening");
    }
    const update = msg.sessionResumptionUpdate;
    if (update?.newHandle && update.resumable !== false) this.handle = update.newHandle;
    if (msg.goAway) { this.reconnect("The server asked for a new connection."); return; }

    const sc = msg.serverContent;
    if (sc) {
      if (sc.interrupted) { // barge-in: stop talking immediately
        this.player.flush();
        if (this.state === "speaking") this.setState("listening");
      }
      for (const part of sc.modelTurn?.parts ?? []) {
        if (part.inlineData?.data) {
          this.lastActivity = this.now();
          this.player.enqueue(part.inlineData.data);
          if (this.state !== "acting") this.setState("speaking");
        }
      }
      if (sc.inputTranscription?.text) { this.lastActivity = this.now(); this.handlers.onTranscript?.("user", sc.inputTranscription.text); }
      if (sc.outputTranscription?.text) this.handlers.onTranscript?.("assistant", sc.outputTranscription.text);
      if (sc.turnComplete) this.handlers.onTurnComplete?.();
    }
    if (msg.toolCall?.functionCalls?.length) this.runTools(msg.toolCall.functionCalls);
  }

  // Tool calls run one at a time, in order, so the ghost cursor never races itself.
  runTools(calls) {
    const gen = this.gen;
    this.setState("acting"); // immediately, not when the queue gets to it
    this.toolQueue = this.toolQueue.then(async () => {
      this.lastActivity = this.now();
      const functionResponses = [];
      for (const fc of calls) {
        const entry = { id: fc.id, name: fc.name, args: fc.args || {} };
        this.handlers.onTool?.({ ...entry, status: "running" });
        let result;
        try { result = await this.dispatch(fc.name, entry.args); } catch (e) { result = { ok: false, error: String(e?.message || e) }; }
        this.handlers.onTool?.({ ...entry, status: result?.ok === false ? "error" : "ok", result });
        functionResponses.push({ id: fc.id, name: fc.name, response: result });
      }
      if (gen === this.gen && this.session && !this.stopped) {
        try { this.session.sendToolResponse({ functionResponses }); } catch { /* closing */ }
      }
      this.lastActivity = this.now();
      if (!this.stopped && this.state === "acting") this.setState(this.player?.busy ? "speaking" : "listening");
    });
  }

  // ---------------------------------------------------------------- resilience
  onError(e) {
    this.lastError = e?.message || "connection error";
  }

  onClose(e) {
    if (this.stopped || this.reconnecting) return;
    const why = e?.reason || this.lastError || `connection closed (code ${e?.code ?? "unknown"})`;
    if (this.handle) this.reconnect(why);
    else this.fail(new Error(`The assistant disconnected: ${why}`));
  }

  async reconnect(reason) {
    if (this.stopped || this.reconnecting) return;
    if (this.reconnects >= MAX_RECONNECTS) { this.fail(new Error(`Could not reconnect: ${reason}`)); return; }
    this.reconnecting = true;
    this.reconnects += 1;
    this.setState("reconnecting", this.handle ? "Reconnecting…" : "Reconnecting (earlier context may be lost)…");
    const old = this.session;
    this.session = null;
    this.gen += 1; // ignore anything the old connection still says
    try { old?.close(); } catch { /* already closed */ }
    try {
      await this.openSession(); // fresh token + the resumption handle
      this.lastActivity = this.now();
    } catch (e) {
      this.fail(e);
    } finally {
      this.reconnecting = false;
    }
  }

  checkIdle() {
    if (this.stopped || this.state === "acting" || this.player?.busy) return;
    if (this.now() - this.lastActivity >= IDLE_MS) this.stop("Session ended (idle)");
  }

  // ------------------------------------------------------------------ teardown
  fail(error) {
    const err = error instanceof Error ? error : new Error(String(error));
    this.teardown();
    this.setState("error", err.message);
    this.handlers.onFailure?.(err);
  }

  stop(detail = "") {
    if (this.stopped) return;
    this.teardown();
    this.setState("disconnected", detail);
  }

  teardown() {
    this.stopped = true;
    this.gen += 1;
    clearInterval(this.idleTimer);
    try { this.session?.close(); } catch { /* already closed */ }
    this.session = null;
    this.mic?.stop();
    this.mic = null;
    this.player?.close();
    this.player = null;
  }
}
