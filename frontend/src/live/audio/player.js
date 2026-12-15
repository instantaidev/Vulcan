import { base64ToFloat32 } from "./pcm.js";

const SAMPLE_RATE = 24000; // Gemini Live returns 24 kHz PCM16

/** Gapless playback queue for streamed audio, with an instant flush for barge-in. */
export class PcmPlayer {
  constructor() {
    this.ctx = new AudioContext({ sampleRate: SAMPLE_RATE });
    this.ctx.resume?.();
    this.nextStart = 0;
    this.sources = new Set();
    this.onIdle = null;
  }

  get busy() { return this.sources.size > 0; }

  enqueue(base64) {
    const samples = base64ToFloat32(base64);
    if (!samples.length) return;
    const buffer = this.ctx.createBuffer(1, samples.length, SAMPLE_RATE);
    buffer.copyToChannel(samples, 0);
    const src = this.ctx.createBufferSource();
    src.buffer = buffer;
    src.connect(this.ctx.destination);
    const startAt = Math.max(this.ctx.currentTime + 0.02, this.nextStart);
    src.start(startAt);
    this.nextStart = startAt + buffer.duration;
    this.sources.add(src);
    src.onended = () => {
      this.sources.delete(src);
      if (!this.sources.size) this.onIdle?.();
    };
  }

  /** Stop everything that is queued or playing right now. */
  flush() {
    for (const s of this.sources) { s.onended = null; try { s.stop(); } catch { /* already stopped */ } }
    this.sources.clear();
    this.nextStart = 0;
  }

  close() {
    this.flush();
    this.ctx.close().catch(() => {});
  }
}
