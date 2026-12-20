from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterator


class MeterDriver(ABC):
    name = "base"

    @abstractmethod
    def read(self) -> Iterator[tuple[float, float]]:
        """Yield (seconds, milliamps) samples."""

    def close(self) -> None:
        return None

    @property
    def realtime(self) -> bool:
        return False

    @property
    def requires_manual_input(self) -> bool:
        return False