"""Journal writer for multi-day measurements.

One CSV row per second, one file per day (``journal-YYYYMMDD.csv``).  Every row is
flushed immediately, so a crash or power loss costs at most the current second; no
data is held in memory buffers that could be lost.

Row format::

    time,elapsed_s,v_avg,v_min,v_max,i_avg,i_min,i_max,p_avg,p_max,energy_mwh,total_mwh,samples
"""

from __future__ import annotations

import csv
import pathlib
import time
from typing import TextIO

from .aggregate import SecondBucket

HEADER = ("time", "elapsed_s", "v_avg", "v_min", "v_max", "i_avg", "i_min", "i_max",
          "p_avg", "p_max", "energy_mwh", "total_mwh", "samples")


class DailyCsvJournal:
    """Appends 1-second aggregate rows, rotating the file at midnight."""

    def __init__(self, directory: str | pathlib.Path, prefix: str = "journal") -> None:
        self.directory = pathlib.Path(directory)
        self.prefix = prefix
        self.rows = 0
        self._file: TextIO | None = None
        self._writer: csv.writer | None = None
        self._day: str | None = None
        self.path: pathlib.Path | None = None

    # ------------------------------------------------------------------ open
    def _open_for(self, when: float) -> None:
        day = time.strftime("%Y%m%d", time.localtime(when))
        if day == self._day and self._writer is not None:
            return
        self.close()
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path = self.directory / f"{self.prefix}-{day}.csv"
        new_file = not self.path.exists() or self.path.stat().st_size == 0
        self._file = self.path.open("a", newline="", encoding="utf-8")
        self._writer = csv.writer(self._file)
        if new_file:
            self._writer.writerow(HEADER)
            self._file.flush()
        self._day = day

    # --------------------------------------------------------------- writing
    def write(self, bucket: SecondBucket, elapsed_s: float, total_mwh: float) -> None:
        self._open_for(bucket.t_end)
        assert self._writer is not None
        self._writer.writerow((
            time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(bucket.t_end))
            + f".{int((bucket.t_end % 1) * 1000):03d}",
            f"{elapsed_s:.3f}",
            f"{bucket.v_avg:.6f}",
            f"{bucket.v_min:.6f}",
            f"{bucket.v_max:.6f}",
            f"{bucket.i_avg:.9f}",
            f"{bucket.i_min:.9f}",
            f"{bucket.i_max:.9f}",
            f"{bucket.p_avg:.9f}",
            f"{bucket.p_max:.9f}",
            f"{bucket.energy_mwh:.9f}",
            f"{total_mwh:.9f}",
            bucket.samples,
        ))
        self.rows += 1
        if self._file is not None:
            self._file.flush()  # one row per second: flushing is cheap and crash-safe

    def close(self) -> None:
        if self._file is not None:
            try:
                self._file.flush()
            finally:
                self._file.close()
        self._file = None
        self._writer = None
        self._day = None

    def __enter__(self) -> "DailyCsvJournal":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()
