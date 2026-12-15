import { int16ToBase64, rms } from "./pcm.js";

export class MicError extends Error {}

/** Start the microphone. Calls onChunk({ base64, level }) for every 100 ms of 16 kHz PCM16 audio. */
export async function startMic(onChunk) {
  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    });
  } catch (e) {
    throw new MicError(
      e.name === "NotAllowedError"
        ? "Microphone access was blocked. Allow the microphone for this site in your browser settings, then try again."
        : `Could not open the microphone: ${e.message}`);
  }

  const ctx = new AudioContext();
  await ctx.resume();
  await ctx.audioWorklet.addModule(new URL("./mic-worklet.js", import.meta.url));
  const source = ctx.createMediaStreamSource(stream);
  const node = new AudioWorkletNode(ctx, "mic-processor");
  node.port.onmessage = (e) => onChunk({ base64: int16ToBase64(e.data), level: rms(e.data) });
  source.connect(node); // not connected to the speakers: no echo of our own voice

  return {
    stop() {
      node.port.onmessage = null;
      source.disconnect();
      node.disconnect();
      stream.getTracks().forEach((t) => t.stop()); // releases the microphone indicator
      ctx.close().catch(() => {});
    },
  };
}
