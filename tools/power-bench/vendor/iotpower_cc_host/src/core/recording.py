"""Recorders: stream live frames to CSV (analysis friendly) or raw frames (lossless)."""

from __future__ import annotations

import csv
import pathlib
import time
from typing import TextIO

import numpy as np


class CsvRecorder:
    """Writes ``t_s, voltage_v, current_a, power_w`` rows for every sample.

    At 10 kHz a full-resolution recording grows by ~10k rows per second, so
    ``decimate`` lets callers thin the stream (keep every Nth sample).
    """

    HEADER = ("t_s", "voltage_v", "current_a", "power_w")

    def __init__(self, path: str | pathlib.Path, decimate: int = 1) -> None:
        self.path = pathlib.Path(path)
        self.decimate = max(1, int(decimate))
        self.rows = 0
        self._file: TextIO | None = None
        self._writer: csv.writer | None = None
        self._t0 = time.time()

    def __enter__(self) -> "CsvRecorder":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._file = self.path.open("w", newline="", encoding="utf-8")
        self._writer = csv.writer(self._file)
        self._writer.writerow(self.HEADER)
        self._t0 = time.time()
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    # ---------------------------------------------------------------- writing
    def write_frame(self, t_start: float, voltage: np.ndarray, current: np.ndarray) -> None:
        if self._writer is None:
            raise RuntimeError("recorder is not open; use it as a context manager")
        step = 1.0 / 10_000.0
        for idx in range(0, voltage.size, self.decimate):
            t = t_start + idx * step
            v = float(voltage[idx])
            i = float(current[idx])
            self._writer.writerow((f"{t:.6f}", f"{v:.6f}", f"{i:.9f}", f"{v * i:.9f}"))
            self.rows += 1

    def close(self) -> None:
        if self._file is not None:
            self._file.close()
            self._file = None
            self._writer = None

    def __call__(self, t_start: float, voltage: np.ndarray, current: np.ndarray) -> None:
        """Usable directly as a session listener."""
        self.write_frame(t_start, voltage, current)


class RawFrameRecorder:
    """Appends the raw wire bytes (whatever the transport read) to a .bin file."""

    def __init__(self, path: str | pathlib.Path) -> None:
        self.path = pathlib.Path(path)
        self._file = None
        self.bytes_written = 0

    def __enter__(self) -> "RawFrameRecorder":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._file = self.path.open("wb")
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def write(self, chunk: bytes) -> None:
        if self._file is None:
            raise RuntimeError("raw recorder is not open")
        self._file.write(chunk)
        self.bytes_written += len(chunk)

    def close(self) -> None:
        if self._file is not None:
            self._file.close()
            self._file = None
