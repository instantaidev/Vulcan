// Runs on the audio thread: downsamples the mic to 16 kHz mono and posts 100 ms PCM16 chunks.
class MicProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this.ratio = sampleRate / 16000; // input samples per output sample
    this.phase = 0;
    this.sum = 0;
    this.count = 0;
    this.chunk = new Int16Array(1600);
    this.filled = 0;
  }

  process(inputs) {
    const input = inputs[0][0];
    if (!input) return true;
    for (let i = 0; i < input.length; i++) {
      this.sum += input[i];
      this.count += 1;
      this.phase += 1;
      if (this.phase >= this.ratio) { // box-filter decimation to 16 kHz
        const s = Math.max(-1, Math.min(1, this.sum / this.count));
        this.chunk[this.filled++] = s < 0 ? s * 0x8000 : s * 0x7fff;
        this.phase -= this.ratio;
        this.sum = 0;
        this.count = 0;
        if (this.filled === this.chunk.length) {
          this.port.postMessage(this.chunk, [this.chunk.buffer]);
          this.chunk = new Int16Array(1600);
          this.filled = 0;
        }
      }
    }
    return true;
  }
}
registerProcessor("mic-processor", MicProcessor);
