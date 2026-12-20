from __future__ import annotations

import csv
from collections.abc import Iterator
from pathlib import Path

from .base import MeterDriver


class FileCsvDriver(MeterDriver):
    name = "file_csv"

    def __init__(self, path: Path, time_column: str, current_column: str,
                 time_unit: str = "s", current_unit: str = "mA") -> None:
        self.path = Path(path)
        self.time_column = time_column
        self.current_column = current_column
        self.time_scale = {"s": 1.0, "ms": 0.001, "us": 1e-6}.get(time_unit)
        self.current_scale = {"mA": 1.0, "A": 1000.0, "uA": 0.001}.get(current_unit)
        if self.time_scale is None:
            raise ValueError(f"unsupported time unit {time_unit}")
        if self.current_scale is None:
            raise ValueError(f"unsupported current unit {current_unit}")

    def read(self) -> Iterator[tuple[float, float]]:
        with self.path.open("r", encoding="utf-8-sig", newline="") as fh:
            reader = csv.DictReader(fh)
            missing = [c for c in (self.time_column, self.current_column) if c not in (reader.fieldnames or [])]
            if missing:
                raise ValueError(f"{self.path} misses columns {missing}; available: {reader.fieldnames}")
            first: float | None = None
            for row in reader:
                try:
                    t = float(row[self.time_column]) * self.time_scale
                    current = float(row[self.current_column]) * self.current_scale
                except (TypeError, ValueError):
                    continue
                if first is None:
                    first = t
                yield (t - first, current)