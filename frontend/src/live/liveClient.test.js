import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { IDLE_MS, LiveClient } from "./liveClient.js";

function harness(over = {}) {
  const log = { order: [], audio: [], toolResponses: [], texts: [], sessionsClosed: 0, tokens: 0, connects: [],
                micStopped: 0, enq: [], flushes: 0, playerClosed: 0, states: [], transcripts: [], tools: [], turns: 0, failures: [] };
  const clock = { t: 1_000_000 };
  let micCb = null;
  const sessions = [];
  const player = {
    busy: false, onIdle: null,
    enqueue: (d) => { log.enq.push(d); player.busy = true; },
    flush: () => { log.flushes++; player.busy = false; },
    close: () => { log.playerClosed++; },
  };
  const makeSession = () => {
    const s = {
      closed: false,
      sendRealtimeInput: (x) => (x.text !== undefined ? log.texts.push(x.text) : log.audio.push(x)),
      sendToolResponse: (x) => log.toolResponses.push(x),
      close: () => { s.closed = true; log.sessionsClosed++; },
    };
    sessions.push(s);
    return s;
  };
  const client = new LiveClient({
    fetchToken: over.fetchToken || (async () => { log.order.push("token"); log.tokens++; return { token: `tok${log.tokens}`, model: "live-model" }; }),
    dispatch: over.dispatch || (async (name, args) => ({ ok: true, name, args })),
    handlers: {
      onStatus: (s, d) => log.states.push([s, d]),
      onTranscript: (r, t) => log.transcripts.push([r, t]),
      onTurnComplete: () => log.turns++,
      onTool: (e) => log.tools.push(e),
      onFailure: (e) => log.failures.push(e),
    },
    connect: async (opts) => { log.order.push("connect"); log.connects.push(opts); return makeSession(); },
    micStarter: over.micStarter || (async (cb) => { log.order.push("mic"); micCb = cb; return { stop: () => log.micStopped++ }; }),
    createPlayer: () => player,
    now: () => clock.t,
  });
  const cb = () => log.connects[log.connects.length - 1].callbacks;
  const state = () => log.states[log.states.length - 1]?.[0];
  return { client, log, clock, player, sessions, cb, state, mic: (x) => micCb(x) };
}

const ready = async (h) => { await h.client.start(); h.cb().onmessage({ setupComplete: {} }); };

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

describe("start", () => {
  it("asks for the microphone before spending a token", async () => {
    const h = harness();
    await h.client.start();
    expect(h.log.order).toEqual(["mic", "token", "connect"]);
    expect(h.state()).toBe("connecting");
    h.cb().onmessage({ setupComplete: {} });
    expect(h.state()).toBe("listening");
  });

  it("connects with audio modality, transcription, compression and an empty resumption config", async () => {
    const h = harness();
    await h.client.start();
    const { token, model, config } = h.log.connects[0];
    expect(token).toBe("tok1");
    expect(model).toBe("live-model");
    expect(config.responseModalities).toEqual(["AUDIO"]);
    expect(config.sessionResumption).toEqual({});
    expect(config.contextWindowCompression).toEqual({ slidingWindow: {} });
    expect(config.inputAudioTranscription).toEqual({});
    expect(config.outputAudioTranscription).toEqual({});
  });

  it("a denied microphone ends in error without a token or a session", async () => {
    const h = harness({ micStarter: async () => { throw new Error("Microphone access was blocked."); } });
    await h.client.start();
    expect(h.state()).toBe("error");
    expect(h.log.states.at(-1)[1]).toMatch(/blocked/);
    expect(h.log.tokens).toBe(0);
    expect(h.log.connects).toHaveLength(0);
    expect(h.log.playerClosed).toBe(1);
    expect(h.client.active).toBe(false);
  });

  it("a 503 from the token endpoint surfaces as a failure and releases the mic", async () => {
    const err = Object.assign(new Error("Gemini is not configured."), { status: 503 });
    const h = harness({ fetchToken: async () => { throw err; } });
    await h.client.start();
    expect(h.state()).toBe("error");
    expect(h.log.failures[0].status).toBe(503);
    expect(h.log.micStopped).toBe(1);
  });

  it("releases a microphone that finished starting after the user already pressed stop", async () => {
    let finishMic;
    const h = harness({ micStarter: () => new Promise((r) => { finishMic = () => r({ stop: () => h.log.micStopped++ }); }) });
    const started = h.client.start();
    h.client.stop();
    finishMic();
    await started;
    expect(h.log.micStopped).toBe(1);
    expect(h.log.tokens).toBe(0);
    expect(h.state()).toBe("disconnected");
  });
});

describe("audio", () => {
  it("streams mic chunks as 16 kHz PCM", async () => {
    const h = harness();
    await ready(h);
    h.mic({ base64: "QUJD", level: 0.1 });
    expect(h.log.audio).toEqual([{ audio: { data: "QUJD", mimeType: "audio/pcm;rate=16000" } }]);
  });

  it("plays model audio, then returns to listening when the queue drains", async () => {
    const h = harness();
    await ready(h);
    h.cb().onmessage({ serverContent: { modelTurn: { parts: [{ inlineData: { data: "AAAA" } }, { text: "ignored" }] } } });
    expect(h.log.enq).toEqual(["AAAA"]);
    expect(h.state()).toBe("speaking");
    h.player.onIdle();
    expect(h.state()).toBe("listening");
  });

  it("stops playback immediately when the user barges in", async () => {
    const h = harness();
    await ready(h);
    h.cb().onmessage({ serverContent: { modelTurn: { parts: [{ inlineData: { data: "AAAA" } }] } } });
    h.cb().onmessage({ serverContent: { interrupted: true } });
    expect(h.log.flushes).toBe(1);
    expect(h.state()).toBe("listening");
  });

  it("forwards transcripts and turn completion", async () => {
    const h = harness();
    await ready(h);
    h.cb().onmessage({ serverContent: { inputTranscription: { text: "show me " } } });
    h.cb().onmessage({ serverContent: { inputTranscription: { text: "50 rows" }, outputTranscription: { text: "Sure." }, turnComplete: true } });
    expect(h.log.transcripts).toEqual([["user", "show me "], ["user", "50 rows"], ["assistant", "Sure."]]);
    expect(h.log.turns).toBe(1);
  });

  it("sends typed text", async () => {
    const h = harness();
    await ready(h);
    h.client.sendText("hello");
    h.client.sendText("   ");
    expect(h.log.texts).toEqual(["hello"]);
  });
});

describe("tool calls", () => {
  it("runs calls in order and answers once, echoing ids and names", async () => {
    const order = [];
    const h = harness({
      dispatch: async (name) => { order.push(`start ${name}`); await new Promise((r) => setTimeout(r, name === "first" ? 50 : 1)); order.push(`end ${name}`); return { ok: true, name }; },
    });
    await ready(h);
    h.cb().onmessage({ toolCall: { functionCalls: [{ id: "1", name: "first", args: { a: 1 } }, { id: "2", name: "second" }] } });
    expect(h.state()).toBe("acting");
    await vi.advanceTimersByTimeAsync(100);
    expect(order).toEqual(["start first", "end first", "start second", "end second"]);
    expect(h.log.toolResponses).toEqual([{ functionResponses: [
      { id: "1", name: "first", response: { ok: true, name: "first" } },
      { id: "2", name: "second", response: { ok: true, name: "second" } },
    ] }]);
    expect(h.log.tools.map((t) => `${t.name}:${t.status}`)).toEqual(["first:running", "first:ok", "second:running", "second:ok"]);
    expect(h.state()).toBe("listening");
  });

  it("reports failed tools to the model instead of dropping them", async () => {
    const h = harness({ dispatch: async () => ({ ok: false, error: "No widget 'x' on screen." }) });
    await ready(h);
    h.cb().onmessage({ toolCall: { functionCalls: [{ id: "7", name: "set_table_rows", args: {} }] } });
    await vi.advanceTimersByTimeAsync(10);
    expect(h.log.tools.at(-1).status).toBe("error");
    expect(h.log.toolResponses[0].functionResponses[0].response).toEqual({ ok: false, error: "No widget 'x' on screen." });
  });

  it("a throwing tool becomes an error response and later calls still work", async () => {
    let n = 0;
    const h = harness({ dispatch: async () => { if (n++ === 0) throw new Error("boom"); return { ok: true }; } });
    await ready(h);
    h.cb().onmessage({ toolCall: { functionCalls: [{ id: "1", name: "a" }] } });
    h.cb().onmessage({ toolCall: { functionCalls: [{ id: "2", name: "b" }] } });
    await vi.advanceTimersByTimeAsync(10);
    expect(h.log.toolResponses.map((r) => r.functionResponses[0].response)).toEqual([{ ok: false, error: "boom" }, { ok: true }]);
  });
});

describe("resilience", () => {
  it("reconnects on goAway with a fresh token and the resumption handle", async () => {
    const h = harness();
    await ready(h);
    h.cb().onmessage({ sessionResumptionUpdate: { newHandle: "h-1", resumable: true } });
    const oldCallbacks = h.cb();
    h.cb().onmessage({ goAway: { timeLeft: "10s" } });
    expect(h.state()).toBe("reconnecting");
    await vi.advanceTimersByTimeAsync(1);
    expect(h.log.tokens).toBe(2);
    expect(h.log.connects[1].token).toBe("tok2");
    expect(h.log.connects[1].config.sessionResumption).toEqual({ handle: "h-1" });
    expect(h.sessions[0].closed).toBe(true);
    h.cb().onmessage({ setupComplete: {} });
    expect(h.state()).toBe("listening");
    oldCallbacks.onclose({ code: 1000 }); // late event from the old connection must be ignored
    expect(h.state()).toBe("listening");
    expect(h.log.tokens).toBe(2);
  });

  it("does not store a handle the server says is not resumable", async () => {
    const h = harness();
    await ready(h);
    h.cb().onmessage({ sessionResumptionUpdate: { newHandle: "stale", resumable: false } });
    h.cb().onmessage({ goAway: {} });
    await vi.advanceTimersByTimeAsync(1);
    expect(h.log.connects[1].config.sessionResumption).toEqual({});
  });

  it("reconnects after an unexpected close when a handle exists", async () => {
    const h = harness();
    await ready(h);
    h.cb().onmessage({ sessionResumptionUpdate: { newHandle: "h-2", resumable: true } });
    h.cb().onclose({ code: 1006, reason: "network" });
    await vi.advanceTimersByTimeAsync(1);
    expect(h.log.connects).toHaveLength(2);
    expect(h.log.connects[1].config.sessionResumption).toEqual({ handle: "h-2" });
  });

  it("fails with the server's reason when it closes before any resumable state", async () => {
    const h = harness();
    await ready(h);
    h.cb().onclose({ code: 1008, reason: "API key expired" });
    expect(h.state()).toBe("error");
    expect(h.log.states.at(-1)[1]).toMatch(/API key expired/);
    expect(h.log.micStopped).toBe(1);
    expect(h.client.active).toBe(false);
  });

  it("gives up after 3 failed reconnects", async () => {
    const h = harness();
    await ready(h);
    h.cb().onmessage({ sessionResumptionUpdate: { newHandle: "h", resumable: true } });
    for (let i = 0; i < 3; i++) { h.cb().onmessage({ goAway: {} }); await vi.advanceTimersByTimeAsync(1); }
    expect(h.log.connects).toHaveLength(4);
    h.cb().onmessage({ goAway: {} });
    expect(h.state()).toBe("error");
    expect(h.log.failures.at(-1).message).toMatch(/Could not reconnect/);
  });

  it("keeps the connection while the user is speaking, and ends the session after 2 idle minutes", async () => {
    const h = harness();
    await ready(h);
    h.clock.t += IDLE_MS - 1000;
    h.mic({ base64: "x", level: 0.2 }); // speech resets the idle clock
    h.clock.t += IDLE_MS - 1000;
    await vi.advanceTimersByTimeAsync(5000);
    expect(h.state()).toBe("listening");

    h.clock.t += 2000; // now a full idle period since the last speech
    await vi.advanceTimersByTimeAsync(5000);
    expect(h.state()).toBe("disconnected");
    expect(h.log.states.at(-1)[1]).toBe("Session ended (idle)");
    expect(h.sessions[0].closed).toBe(true);
    expect(h.log.micStopped).toBe(1);
    expect(h.log.playerClosed).toBe(1);
  });

  it("never idles out while the assistant is still talking", async () => {
    const h = harness();
    await ready(h);
    h.cb().onmessage({ serverContent: { modelTurn: { parts: [{ inlineData: { data: "AAAA" } }] } } });
    h.clock.t += IDLE_MS * 2;
    await vi.advanceTimersByTimeAsync(5000);
    expect(h.state()).toBe("speaking");
  });

  it("quiet background noise does not count as speech", async () => {
    const h = harness();
    await ready(h);
    h.clock.t += IDLE_MS - 1000;
    h.mic({ base64: "x", level: 0.005 });
    h.clock.t += 2000;
    await vi.advanceTimersByTimeAsync(5000);
    expect(h.state()).toBe("disconnected");
  });
});

describe("stop", () => {
  it("closes the session, microphone and player, and ignores later messages", async () => {
    const h = harness();
    await ready(h);
    const cbs = h.cb();
    h.client.stop();
    expect(h.state()).toBe("disconnected");
    expect([h.sessions[0].closed, h.log.micStopped, h.log.playerClosed]).toEqual([true, 1, 1]);
    cbs.onmessage({ serverContent: { modelTurn: { parts: [{ inlineData: { data: "AAAA" } }] } } });
    expect(h.log.enq).toHaveLength(0);
    h.client.stop(); // idempotent
    expect(h.log.micStopped).toBe(1);
    expect(h.client.active).toBe(false);
  });

  it("can start a fresh session afterwards", async () => {
    const h = harness();
    await ready(h);
    h.client.stop();
    await h.client.start();
    expect(h.log.tokens).toBe(2);
    expect(h.client.active).toBe(true);
  });
});
