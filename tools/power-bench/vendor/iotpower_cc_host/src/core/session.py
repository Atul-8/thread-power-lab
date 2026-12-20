"""Acquisition session: turns a byte stream into live sample windows + statistics.

Deliberately transport-agnostic (``FrameSource`` protocol): the USB layer implements
``read``; tests feed recorded bytes.  All conversion happens here so both the CLI and
the web UI consume identical numbers.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Protocol

import numpy as np

from ..shared import constants as C
from .calibration import Calibration
from .frames import FrameParser, SampleFrame, StatusFrame


class FrameSource(Protocol):
    """Minimal transport interface the session needs."""

    def read(self, max_bytes: int = 65536, timeout_ms: int = C.READ_TIMEOUT_MS) -> bytes: ...


@dataclass
class SessionStats:
    frames: int = 0
    samples: int = 0
    dropped_packets: int = 0
    desync_bytes: int = 0
    v_min: float = float("inf")
    v_max: float = float("-inf")
    i_min: float = float("inf")
    i_max: float = float("-inf")
    v_last: float = 0.0
    i_last: float = 0.0
    p_last: float = 0.0
    energy_ws: float = 0.0  # watt-seconds (J)
    started_at: float = field(default_factory=time.time)

    # ------------------------------------------------------------------ math
    def to_dict(self) -> dict[str, float | int]:
        return {
            "frames": self.frames,
            "samples": self.samples,
            "dropped_packets": self.dropped_packets,
            "desync_bytes": self.desync_bytes,
            "v_min": self.v_min if self.frames else 0.0,
            "v_max": self.v_max if self.frames else 0.0,
            "v_last": self.v_last,
            "i_min": self.i_min if self.frames else 0.0,
            "i_max": self.i_max if self.frames else 0.0,
            "i_last": self.i_last,
            "p_last": self.p_last,
            "energy_mwh": self.energy_ws / 3.6,
            "elapsed_s": time.time() - self.started_at,
            "sample_rate_hz": self.sample_rate,
        }

    @property
    def sample_rate(self) -> float:
        elapsed = time.time() - self.started_at
        return self.samples / elapsed if elapsed > 0 else 0.0


class SampleRing:
    """Fixed-size ring of (voltage, current) pairs, read out as a contiguous window."""

    def __init__(self, capacity: int = 200_000) -> None:
        self.capacity = capacity
        self._v = np.zeros(capacity, dtype=np.float32)
        self._i = np.zeros(capacity, dtype=np.float32)
        self._head = 0  # next write position
        self.total = 0  # samples ever written

    def extend(self, voltage: np.ndarray, current: np.ndarray) -> None:
        n = voltage.size
        if n >= self.capacity:
            self._v[:] = voltage[-self.capacity:]
            self._i[:] = current[-self.capacity:]
            self._head = 0
            self.total += n
            return
        end = self._head + n
        if end <= self.capacity:
            self._v[self._head:end] = voltage
            self._i[self._head:end] = current
        else:
            split = self.capacity - self._head
            self._v[self._head:] = voltage[:split]
            self._i[self._head:] = current[:split]
            self._v[:n - split] = voltage[split:]
            self._i[:n - split] = current[split:]
        self._head = end % self.capacity
        self.total += n

    def window(self, count: int) -> tuple[np.ndarray, np.ndarray]:
        available = min(count, min(self.total, self.capacity))
        if available <= 0:
            return np.empty(0, dtype=np.float32), np.empty(0, dtype=np.float32)
        start = (self._head - available) % self.capacity
        if start + available <= self.capacity:
            return self._v[start:start + available].copy(), self._i[start:start + available].copy()
        first = self.capacity - start
        v = np.concatenate((self._v[start:], self._v[:available - first]))
        i = np.concatenate((self._i[start:], self._i[:available - first]))
        return v, i


class AcquisitionSession:
    """Reads frames in a background thread and keeps a rolling window + statistics."""

    def __init__(
        self,
        source: FrameSource,
        calibration: Calibration,
        window_samples: int = 200_000,
        on_status: StatusFrame | None = None,
        on_error: Callable[[Exception], None] | None = None,
    ) -> None:
        self._source = source
        self.calibration = calibration
        self.ring = SampleRing(window_samples)
        self.stats = SessionStats()
        self._parser = FrameParser()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._last_packet_id: int | None = None
        self._error: Exception | None = None
        self._on_error = on_error
        self._listeners: list[Callable[[float, np.ndarray, np.ndarray], None]] = []
        self.last_frame_at: float = time.time()
        self.dt = 1.0 / C.SAMPLE_RATE_HZ

    def add_listener(self, callback: Callable[[float, np.ndarray, np.ndarray], None]) -> None:
        """Register ``callback(t_seconds, voltage, current)`` for every incoming frame."""
        self._listeners.append(callback)

    # ------------------------------------------------------------------ ctl
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="iotpower-session", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout)

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive() and not self._stop.is_set())

    @property
    def error(self) -> Exception | None:
        return self._error

    @property
    def stale_seconds(self) -> float:
        """Seconds since the last sample frame arrived (0 while data flows)."""
        return max(0.0, time.time() - self.last_frame_at)

    # ----------------------------------------------------------------- io
    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                chunk = self._source.read()
            except Exception as exc:  # noqa: BLE001 - transport failures end the session
                self._error = exc
                if self._on_error:
                    self._on_error(exc)
                break
            if not chunk:
                continue
            for frame in self._parser.feed(chunk):
                if isinstance(frame, SampleFrame):
                    self._ingest(frame)
                elif isinstance(frame, StatusFrame):
                    self.calibration = Calibration.from_coefficients(frame.coefficients)

    def _ingest(self, frame: SampleFrame) -> None:
        v = self.calibration.voltage(frame.voltage_raw)
        i = self.calibration.current_a(frame.voltage_raw, frame.current_raw)
        p = v * i
        self.last_frame_at = time.time()
        with self._lock:
            self.ring.extend(v, i)
            st = self.stats
            st.frames += 1
            st.samples += v.size
            st.desync_bytes = self._parser.dropped_bytes
            st.v_min = min(st.v_min, float(v.min()))
            st.v_max = max(st.v_max, float(v.max()))
            st.i_min = min(st.i_min, float(i.min()))
            st.i_max = max(st.i_max, float(i.max()))
            st.v_last = float(v[-1])
            st.i_last = float(i[-1])
            st.p_last = float(p[-1])
            st.energy_ws += float(p.sum()) * self.dt
            if self._last_packet_id is not None:
                delta = (frame.packet_id - self._last_packet_id) & 0xFFFFFFFF
                if 1 < delta < 10_000:
                    st.dropped_packets += delta - 1
            self._last_packet_id = frame.packet_id
            t_start = st.samples - v.size
        for listener in self._listeners:
            try:
                listener(t_start / C.SAMPLE_RATE_HZ, v, i)
            except Exception:  # noqa: BLE001 - a bad listener must not kill acquisition
                continue

    # -------------------------------------------------------------- reading
    def snapshot(self) -> dict[str, object]:
        with self._lock:
            return self.stats.to_dict()

    def window(self, seconds: float) -> tuple[np.ndarray, np.ndarray]:
        return self.ring.window(int(seconds * C.SAMPLE_RATE_HZ))
