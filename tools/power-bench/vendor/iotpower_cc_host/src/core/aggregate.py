"""One-second aggregation.

10 kHz for a day is 864 M samples: nobody wants that as CSV.  The journal therefore
stores one row per second (mean/min/max of V, I, P plus the second's energy), which is
~40 MB/day of text at most and still keeps the peaks.  Raw 10 kHz windows can be kept
separately when a spike needs to be looked at closely.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Callable

import numpy as np

from ..shared import constants as C


@dataclass(frozen=True)
class SecondBucket:
    """Aggregates of exactly one second of samples."""

    t_end: float  # wall-clock end of the bucket
    samples: int
    v_avg: float
    v_min: float
    v_max: float
    i_avg: float
    i_min: float
    i_max: float
    p_avg: float
    p_max: float
    energy_j: float

    @property
    def energy_mwh(self) -> float:
        return self.energy_j / 3.6


class SecondAggregator:
    """Splits a sample stream into fixed-size buckets, emitting each completed bucket.

    The vendored default is 10 buckets per second (1000 samples at 10 kHz), i.e. a
    10 Hz archive.  Pass ``samples_per_bucket=C.SAMPLE_RATE_HZ`` for the upstream
    1 Hz behaviour, or ``C.SAMPLE_RATE_HZ // 100`` for 10 ms buckets (a 100 Hz
    archive that resolves a 0.1 s wake instead of averaging it into one row).
    """

    def __init__(self, on_bucket: Callable[[SecondBucket], None],
                 samples_per_bucket: int = C.SAMPLE_RATE_HZ // 10) -> None:
        self._on_bucket = on_bucket
        self._per_bucket = samples_per_bucket
        self._reset(time.time())

    def _reset(self, t0: float) -> None:
        self._t0 = t0
        self._count = 0
        self._v_sum = 0.0
        self._i_sum = 0.0
        self._p_sum = 0.0
        self._v_min = float("inf")
        self._v_max = float("-inf")
        self._i_min = float("inf")
        self._i_max = float("-inf")
        self._p_max = 0.0

    def feed(self, voltage: np.ndarray, current: np.ndarray) -> list[SecondBucket]:
        """Feed samples; returns the buckets completed by this chunk."""
        out: list[SecondBucket] = []
        if voltage.size == 0:
            return out
        power = voltage.astype(np.float64) * current.astype(np.float64)
        pos = 0
        while pos < voltage.size:
            take = min(self._per_bucket - self._count, voltage.size - pos)
            v = voltage[pos:pos + take]
            i = current[pos:pos + take]
            p = power[pos:pos + take]
            self._v_sum += float(v.sum())
            self._i_sum += float(i.sum())
            self._p_sum += float(p.sum())
            self._v_min = min(self._v_min, float(v.min()))
            self._v_max = max(self._v_max, float(v.max()))
            self._i_min = min(self._i_min, float(i.min()))
            self._i_max = max(self._i_max, float(i.max()))
            self._p_max = max(self._p_max, float(p.max()))
            self._count += take
            pos += take
            if self._count >= self._per_bucket:
                bucket = self._flush()
                out.append(bucket)
                self._on_bucket(bucket)
                self._reset(time.time())
        return out

    def flush_partial(self) -> SecondBucket | None:
        """Emit the unfinished last second (called when a session is closed)."""
        if self._count == 0:
            return None
        bucket = self._flush()
        self._reset(time.time())
        return bucket

    def _flush(self) -> SecondBucket:
        n = self._count or 1
        bucket = SecondBucket(
            t_end=time.time(),
            samples=self._count,
            v_avg=self._v_sum / n,
            v_min=self._v_min if np.isfinite(self._v_min) else 0.0,
            v_max=self._v_max if np.isfinite(self._v_max) else 0.0,
            i_avg=self._i_sum / n,
            i_min=self._i_min if np.isfinite(self._i_min) else 0.0,
            i_max=self._i_max if np.isfinite(self._i_max) else 0.0,
            p_avg=self._p_sum / n,
            p_max=self._p_max,
            energy_j=self._p_sum * (1.0 / C.SAMPLE_RATE_HZ),
        )
        return bucket
