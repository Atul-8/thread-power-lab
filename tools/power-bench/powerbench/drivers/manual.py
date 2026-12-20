from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass

from .base import MeterDriver


@dataclass
class ManualDriver(MeterDriver):
    avg_mA: float | None = None
    peak_mA: float | None = None
    name: str = "manual"

    @property
    def realtime(self) -> bool:
        return True

    @property
    def requires_manual_input(self) -> bool:
        return True

    def read(self) -> Iterator[tuple[float, float]]:
        return iter(())