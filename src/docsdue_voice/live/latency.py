"""Latency helpers: voiced-chunk RMS and percentiles. No hardcoded results."""

from __future__ import annotations

import math
import sys
from array import array


def rms_int16(chunk: bytes) -> float:
    """RMS of little-endian PCM16 samples. Odd trailing byte is ignored."""
    n = len(chunk) // 2
    if n == 0:
        return 0.0
    samples = array("h")
    samples.frombytes(chunk[: n * 2])
    if sys.byteorder == "big":
        samples.byteswap()
    return math.sqrt(sum(s * s for s in samples) / n)


def percentile(values: list[float], p: float) -> float | None:
    """Linear-interpolated percentile (p in 0..100); None when there is no data."""
    if not values:
        return None
    xs = sorted(values)
    if len(xs) == 1:
        return float(xs[0])
    k = (len(xs) - 1) * p / 100.0
    lo, hi = math.floor(k), math.ceil(k)
    return float(xs[lo] + (xs[hi] - xs[lo]) * (k - lo))
