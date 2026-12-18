// Mic capture worklet. Runs in an AudioContext at 16 kHz.
// process() receives 128-sample quanta; we buffer them into 320-sample (20 ms) frames,
// convert to Int16 and post {buf, rms} (rms in Int16 units, compared with VOICED_RMS).
const FRAME = 320;

class MicProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this.frame = new Int16Array(FRAME);
    this.fill = 0;
  }

  process(inputs) {
    const ch = inputs[0] && inputs[0][0];
    if (!ch) return true;
    for (let i = 0; i < ch.length; i++) {
      const s = Math.max(-1, Math.min(1, ch[i]));
      this.frame[this.fill++] = s < 0 ? s * 0x8000 : s * 0x7fff;
      if (this.fill === FRAME) {
        let sum = 0;
        for (let j = 0; j < FRAME; j++) sum += this.frame[j] * this.frame[j];
        const rms = Math.sqrt(sum / FRAME);
        const buf = this.frame.buffer;
        this.port.postMessage({ buf, rms }, [buf]);
        this.frame = new Int16Array(FRAME);
        this.fill = 0;
      }
    }
    return true;
  }
}

registerProcessor("mic-processor", MicProcessor);
