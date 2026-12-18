"""24 -> 16 kHz resampler and 640-byte reframer for CHIRP."""

import math
import random
import struct
from itertools import pairwise

from docsdue_voice.chirp.audio import Reframer, Resampler24to16


def _tone(hz: float, n: int, rate: int = 24000, amp: int = 10000) -> bytes:
    return b"".join(
        struct.pack("<h", round(amp * math.sin(2 * math.pi * hz * i / rate))) for i in range(n)
    )


def _samples(pcm: bytes) -> tuple[int, ...]:
    return struct.unpack(f"<{len(pcm) // 2}h", pcm)


def _all(pcm: bytes, sizes) -> bytes:
    r, out, i = Resampler24to16(), b"", 0
    for k in sizes:
        out += r.process(pcm[i : i + k])
        i += k
    return out + r.flush()


def test_three_samples_become_two():
    pcm = _tone(440, 24000)
    assert len(_all(pcm, [len(pcm)])) == len(pcm) * 2 // 3  # 1 s in, 1 s of 16 kHz out


def test_output_does_not_depend_on_chunk_sizes():
    pcm = _tone(700, 6000)
    whole = _all(pcm, [len(pcm)])
    rng = random.Random(7)
    odd = []
    while sum(odd) < len(pcm):
        odd.append(rng.choice([1, 3, 5, 7, 641, 959, 1]))
    assert _all(pcm, odd) == whole
    assert _all(pcm, [1] * len(pcm)) == whole  # byte by byte


def test_odd_trailing_byte_is_carried_to_the_next_chunk():
    pcm = _tone(500, 300)
    r = Resampler24to16()
    first = r.process(pcm[:101])  # ends mid-sample
    assert len(first) % 2 == 0
    assert first + r.process(pcm[101:]) + r.flush() == _all(pcm, [len(pcm)])


def test_silence_stays_silence():
    assert set(_all(b"\0\0" * 4800, [997, 3803, 4800])) == {0}


def test_1khz_tone_stays_near_1khz():
    out = _samples(_all(_tone(1000, 24000), [480] * 100))
    crossings = sum(1 for a, b in pairwise(out) if a < 0 <= b)
    assert abs(crossings * 16000 / len(out) - 1000) < 10
    assert max(out[200:-200]) > 9000  # passband gain close to 1


def test_state_is_bounded():
    r = Resampler24to16()
    for _ in range(50):
        r.process(_tone(300, 4800))
    assert len(r._x) < 40


def test_reframer_emits_640_byte_frames_and_flushes_the_tail():
    rf = Reframer()
    assert rf.push(b"\1" * 600) == []
    frames = rf.push(b"\2" * 1000)  # 1600 bytes so far: two frames, 320 held
    assert [len(f) for f in frames] == [640, 640]
    assert frames[0] == b"\1" * 600 + b"\2" * 40
    assert rf.flush() == b"\2" * 320
    assert rf.flush() == b""
