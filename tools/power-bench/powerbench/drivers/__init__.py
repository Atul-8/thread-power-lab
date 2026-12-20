from __future__ import annotations

import yaml
from pathlib import Path

from .base import MeterDriver
from .file_csv import FileCsvDriver
from .manual import ManualDriver
from .serial_stream import SerialStreamDriver


def load_meter_config(config_path: Path) -> dict:
    with Path(config_path).open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def build_driver(config: dict, name: str, file_path: Path | None = None) -> MeterDriver:
    meters = config.get("meters", {})
    if name not in meters:
        raise ValueError(f"meter {name!r} not in meters.yaml (known: {sorted(meters)})")
    spec = meters[name]
    kind = spec["type"]
    if kind == "manual":
        return ManualDriver(name=name)
    if kind == "file_csv":
        if file_path is None:
            raise ValueError("file_csv driver needs --file")
        return FileCsvDriver(
            file_path,
            time_column=spec["time_column"],
            current_column=spec["current_column"],
            time_unit=spec.get("time_unit", "s"),
            current_unit=spec.get("current_unit", "mA"),
        )
    if kind == "serial_stream":
        return SerialStreamDriver(
            port=spec["port"],
            baud=int(spec["baud"]),
            line_pattern=spec["line_pattern"],
        )
    raise ValueError(f"unknown driver type {kind!r}")