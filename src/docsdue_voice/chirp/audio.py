"""Audio plumbing for CHIRP: Live speaks 24 kHz PCM16, CHIRP wants 16 kHz in 640-byte frames.

Resampler24to16 is a stateful 3:2 polyphase low-pass (windowed sinc, 16 taps per output).
Every 3 input samples become 2 output samples; the odd byte, the filter history and the
phase are kept between chunks, so the output does not depend on how the input was chunked.
Memory is bounded (a few dozen samples) and the work is pure arithmetic: about 16
multiply-adds per output sample, no threads and no blocking calls.

Reframer cuts the resampled stream into 640-byte (20 ms) frames and keeps the tail for the
next chunk; flush() returns the tail at the end of a turn.
"""

from __future__ import annotations

import math
import sys
from array import array
from operator import mul

from docsdue_voice.chirp.protocol import FRAME_BYTES

HALF_TAPS = 8  # 16 taps per output sample
CUTOFF = 7200 / 24000  # just under the 8 kHz Nyquist of the 16 kHz output, as cycles/input


def _kernel(phase: float) -> tuple[float, ...]:
    """Windowed-sinc weights for x[i+k], k = -HALF_TAPS+1 .. HALF_TAPS, at time i + phase."""
    weights = []
    for k in range(-HALF_TAPS + 1, HALF_TAPS + 1):
        x = k - phase
        sinc = 1.0 if x == 0 else math.sin(2 * math.pi * CUTOFF * x) / (2 * math.pi * CUTOFF * x)
        window = 0.5 * (1 + math.cos(math.pi * x / HALF_TAPS)) if abs(x) < HALF_TAPS else 0.0
        weights.append(sinc * window)
    total = sum(weights)
    return tuple(w / total for w in weights)  # unity gain at DC: silence stays silence


_PHASES = (_kernel(0.0), _kernel(0.5))


def _samples(pcm: bytes) -> array:
    a = array("h", pcm)
    if sys.byteorder == "big":
        a.byteswap()
    return a


def _pcm(samples: list[int]) -> bytes:
    a = array("h", samples)
    if sys.byteorder == "big":
        a.byteswap()
    return a.tobytes()


class Resampler24to16:
    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self._carry = b""  # a trailing odd byte, completed by the next chunk
        # HALF_TAPS zeros of history before the first real sample, which sits at index HALF_TAPS
        self._x: list[int] = [0] * HALF_TAPS
        self._t2 = 2 * HALF_TAPS  # next output time in half input samples (steps of 3 = 1.5)

    def _run(self) -> list[int]:
        x, out, t2 = self._x, [], self._t2
        while (t2 >> 1) + HALF_TAPS < len(x):
            i = t2 >> 1
            v = sum(map(mul, _PHASES[t2 & 1], x[i - HALF_TAPS + 1 : i + HALF_TAPS + 1]))
            out.append(-32768 if v < -32768 else 32767 if v > 32767 else round(v))
            t2 += 3
        drop = (t2 >> 1) - HALF_TAPS + 1  # history the next output no longer needs
        if drop > 0:
            del x[:drop]
            t2 -= 2 * drop
        self._t2 = t2
        return out

    def process(self, pcm: bytes) -> bytes:
        data = self._carry + pcm
        even = len(data) - (len(data) & 1)
        self._carry = data[even:]
        self._x.extend(_samples(data[:even]))
        return _pcm(self._run())

    def flush(self) -> bytes:
        """End of a turn: emit what the look-ahead held back, then start clean."""
        self._x.extend([0] * HALF_TAPS)
        out = self._run()
        self.reset()
        return _pcm(out)


class Reframer:
    def __init__(self, frame_bytes: int = FRAME_BYTES) -> None:
        self.frame_bytes = frame_bytes
        self._buf = bytearray()

    def push(self, pcm: bytes) -> list[bytes]:
        self._buf.extend(pcm)
        n = len(self._buf) - len(self._buf) % self.frame_bytes
        frames = [bytes(self._buf[i : i + self.frame_bytes]) for i in range(0, n, self.frame_bytes)]
        del self._buf[:n]
        return frames

    def flush(self) -> bytes:
        tail = bytes(self._buf)
        self._buf.clear()
        return tail

    def reset(self) -> None:
        self._buf.clear()
