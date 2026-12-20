from __future__ import annotations

import re
import time
from collections.abc import Iterator

from .base import MeterDriver


class SerialStreamDriver(MeterDriver):
    name = "serial_stream"

    def __init__(self, port: str, baud: int, line_pattern: str, timeout_s: float = 1.0) -> None:
        try:
            import serial
        except ImportError as exc:
            raise RuntimeError("serial_stream needs pyserial: pip install 'powerbench[serial]'") from exc
        self.line_pattern = re.compile(line_pattern)
        if "t" not in self.line_pattern.groupindex or "ma" not in self.line_pattern.groupindex:
            raise ValueError("line_pattern must define named groups 't' and 'ma'")
        self.serial = serial.Serial(port, baud, timeout=timeout_s)
        self.name = f"serial_stream:{port}"

    @property
    def realtime(self) -> bool:
        return True

    def read(self) -> Iterator[tuple[float, float]]:
        start = time.monotonic()
        while True:
            raw = self.serial.readline()
            if not raw:
                continue
            match = self.line_pattern.search(raw.decode("utf-8", errors="replace").strip())
            if not match:
                continue
            yield (time.monotonic() - start, float(match.group("ma")))

    def close(self) -> None:
        self.serial.close()