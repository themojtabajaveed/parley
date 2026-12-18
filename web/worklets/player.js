// Playback worklet. Runs in an AudioContext at 24 kHz.
// Ring buffer of Float32 samples. Playback starts once 60 ms is buffered.
// {type:"pcm", buf} appends Int16 PCM; {type:"flush"} empties the buffer at once.
// Posts {type:"started", t} each time playback starts from idle (once per turn).
const RATE = 24000;
const START_AFTER = Math.round(0.06 * RATE); // 60 ms jitter buffer
const CAPACITY = RATE * 60; // 60 s ring

class PlayerProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this.ring = new Float32Array(CAPACITY);
    this.read = 0;
    this.write = 0;
    this.size = 0;
    this.playing = false;
    this.port.onmessage = (e) => {
      const m = e.data;
      if (m.type === "flush") {
        this.read = this.write = this.size = 0;
        this.playing = false;
      } else if (m.type === "pcm") {
        const pcm = new Int16Array(m.buf);
        for (let i = 0; i < pcm.length; i++) {
          if (this.size === CAPACITY) { // overrun: drop the oldest sample
            this.read = (this.read + 1) % CAPACITY;
            this.size--;
          }
          this.ring[this.write] = pcm[i] / 0x8000;
          this.write = (this.write + 1) % CAPACITY;
          this.size++;
        }
      }
    };
  }

  process(_inputs, outputs) {
    const out = outputs[0][0];
    if (!this.playing && this.size >= START_AFTER) {
      this.playing = true;
      this.port.postMessage({ type: "started", t: currentTime });
    }
    for (let i = 0; i < out.length; i++) {
      if (this.playing && this.size > 0) {
        out[i] = this.ring[this.read];
        this.read = (this.read + 1) % CAPACITY;
        this.size--;
      } else {
        out[i] = 0;
      }
    }
    if (this.playing && this.size === 0) this.playing = false; // drained: turn over
    for (let c = 1; c < outputs[0].length; c++) outputs[0][c].set(out);
    return true;
  }
}

registerProcessor("player-processor", PlayerProcessor);
