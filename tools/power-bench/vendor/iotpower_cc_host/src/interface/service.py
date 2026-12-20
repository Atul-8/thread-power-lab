"""Application service: the single entry point presentation layers may use.

``presentation`` must not import ``core`` directly, so the CLI and
the web UI only ever talk to this facade: connect -> start -> snapshot/window -> stop.
"""

from __future__ import annotations

import pathlib
from dataclasses import dataclass
from typing import Any

import numpy as np

from ..core.calibration import Calibration, decode_gear
from ..core.recording import CsvRecorder
from ..core.session import AcquisitionSession
from ..shared import constants as C
from .usb_transport import DeviceBusy, DeviceError, DeviceNotFound, UsbTransport, list_devices

__all__ = [
    "DeviceBusy",
    "DeviceError",
    "DeviceNotFound",
    "PowerMeter",
    "list_devices",
]


@dataclass
class MeterInfo:
    name: str
    calibration: Calibration

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "sample_rate_hz": C.SAMPLE_RATE_HZ,
            "samples_per_frame": C.SAMPLE_COUNT,
            "full_scale_voltage": self.calibration.full_scale_voltage,
            "gear_full_scale_a": {
                str(g): self.calibration.estimated_full_scale_current(g) for g in (1, 2, 3)
            },
            "calibration": self.calibration.to_dict(),
        }


class PowerMeter:
    """One device session: owns the USB transport, the acquisition thread and recording."""

    def __init__(self, vid: int = C.VID, pid: int = C.PID) -> None:
        self._transport = UsbTransport(vid, pid)
        self._session: AcquisitionSession | None = None
        self._recorder: CsvRecorder | None = None
        self.info: MeterInfo | None = None

    # ------------------------------------------------------------------ setup
    def connect(self) -> MeterInfo:
        self._transport.open()
        calibration = self._transport.handshake()
        self.info = MeterInfo(name=self._transport.name, calibration=calibration)
        self._session = AcquisitionSession(self._transport, calibration)
        return self.info

    # ------------------------------------------------------------------- run
    def start(self) -> None:
        if self._session is None:
            raise DeviceError("尚未连接设备")
        self._session.start()

    def stop(self) -> None:
        if self._session is not None:
            self._session.stop()

    def close(self) -> None:
        self.stop()
        self.stop_recording()
        self._transport.close()

    def __enter__(self) -> "PowerMeter":
        self.connect()
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    # ---------------------------------------------------------------- reading
    @property
    def running(self) -> bool:
        return bool(self._session and self._session.running)

    @property
    def error(self) -> Exception | None:
        return self._session.error if self._session else None

    def snapshot(self) -> dict[str, Any]:
        if self._session is None:
            return {}
        snap = self._session.snapshot()
        snap["running"] = self._session.running
        return snap

    def window(self, seconds: float) -> tuple[np.ndarray, np.ndarray]:
        if self._session is None:
            empty = np.empty(0, dtype=np.float32)
            return empty, empty
        return self._session.window(seconds)

    def latest_packet(self, max_samples: int) -> dict[str, Any]:
        """Compact payload for the web UI: the newest N samples plus headline numbers."""
        voltage, current = self.window(max_samples / C.SAMPLE_RATE_HZ)
        return {
            "voltage": voltage.tolist(),
            "current": current.tolist(),
            "stats": self.snapshot(),
        }

    # -------------------------------------------------------------- recording
    def start_recording(self, path: str | pathlib.Path, decimate: int = 1) -> pathlib.Path:
        if self._session is None:
            raise DeviceError("尚未连接设备")
        recorder = CsvRecorder(path, decimate=decimate)
        recorder.__enter__()
        self._session.add_listener(recorder)
        self._recorder = recorder
        return recorder.path

    def stop_recording(self) -> int:
        if self._recorder is None:
            return 0
        rows = self._recorder.rows
        self._recorder.close()
        self._recorder = None
        return rows

    @property
    def recording_rows(self) -> int:
        return self._recorder.rows if self._recorder else 0


def describe_gear(raw_current: int) -> int:
    return decode_gear(raw_current)
