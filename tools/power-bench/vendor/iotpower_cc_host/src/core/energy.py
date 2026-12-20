"""Energy accounting for long-run measurements.

Everything is integrated in SI units (joules / watt-seconds) and exposed as mWh / Wh.
The accumulator can checkpoint itself to JSON atomically, so a run that lasts days can
survive a crash, a reboot or a USB unplug: load the checkpoint and keep accumulating.

Rounding is deliberately not applied to the running total — a 5 W load over three days
is ~360 Wh, and truncating every second would lose whole Wh by the end.
"""

from __future__ import annotations

import json
import os
import pathlib
import time
from dataclasses import dataclass, field

import numpy as np

from ..shared import constants as C

J_PER_MWH = 3.6  # 1 mWh = 3.6 J
J_PER_WH = 3600.0


@dataclass
class EnergyTotals:
    """Running totals for one measurement session."""

    energy_j: float = 0.0
    samples: int = 0
    started_at: float = field(default_factory=time.time)
    last_sample_at: float = field(default_factory=time.time)
    v_min: float = float("inf")
    v_max: float = float("-inf")
    i_min: float = float("inf")
    i_max: float = float("-inf")
    p_max: float = 0.0
    gaps: int = 0  # acquisition interruptions (device reconnects)

    # ------------------------------------------------------------- derived
    @property
    def energy_mwh(self) -> float:
        return self.energy_j / J_PER_MWH

    @property
    def energy_wh(self) -> float:
        return self.energy_j / J_PER_WH

    @property
    def elapsed_s(self) -> float:
        """Wall-clock time since the session started (includes downtime)."""
        return max(0.0, self.last_sample_at - self.started_at)

    @property
    def measured_s(self) -> float:
        """Time actually covered by samples (10 kHz)."""
        return self.samples / C.SAMPLE_RATE_HZ

    @property
    def average_power_w(self) -> float:
        measured = self.measured_s
        return self.energy_j / measured if measured > 0 else 0.0

    def to_dict(self) -> dict[str, float | int]:
        return {
            "energy_j": self.energy_j,
            "energy_mwh": self.energy_mwh,
            "energy_wh": self.energy_wh,
            "samples": self.samples,
            "started_at": self.started_at,
            "last_sample_at": self.last_sample_at,
            "elapsed_s": self.elapsed_s,
            "measured_s": self.measured_s,
            "average_power_w": self.average_power_w,
            "v_min": self.v_min if self.samples else 0.0,
            "v_max": self.v_max if self.samples else 0.0,
            "i_min": self.i_min if self.samples else 0.0,
            "i_max": self.i_max if self.samples else 0.0,
            "p_max": self.p_max,
            "gaps": self.gaps,
        }


class EnergyAccumulator:
    """Integrates power over samples and can persist/restore its totals."""

    def __init__(self, totals: EnergyTotals | None = None) -> None:
        self.totals = totals or EnergyTotals()

    # ---------------------------------------------------------------- math
    def add(self, voltage: np.ndarray, current: np.ndarray) -> float:
        """Add one frame worth of samples; returns the energy added (joules)."""
        if voltage.size == 0:
            return 0.0
        power = voltage.astype(np.float64) * current.astype(np.float64)
        delta_j = float(power.sum()) * (1.0 / C.SAMPLE_RATE_HZ)
        self.totals.energy_j += delta_j
        self.totals.samples += int(voltage.size)
        self.totals.last_sample_at = time.time()
        self.totals.v_min = min(self.totals.v_min, float(voltage.min()))
        self.totals.v_max = max(self.totals.v_max, float(voltage.max()))
        self.totals.i_min = min(self.totals.i_min, float(current.min()))
        self.totals.i_max = max(self.totals.i_max, float(current.max()))
        self.totals.p_max = max(self.totals.p_max, float(power.max()))
        return delta_j

    def note_gap(self, reason: str = "") -> None:
        self.totals.gaps += 1
        self.totals.last_gap_reason = reason  # type: ignore[attr-defined]

    # ---------------------------------------------------------- persistence
    def save(self, path: str | pathlib.Path) -> None:
        """Atomic checkpoint: write temp file, fsync, replace."""
        path = pathlib.Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": 1,
            "saved_at": time.time(),
            "totals": self.totals.to_dict(),
            "raw": {
                "energy_j": self.totals.energy_j,
                "samples": self.totals.samples,
                "started_at": self.totals.started_at,
                "last_sample_at": self.totals.last_sample_at,
                "v_min": self.totals.v_min,
                "v_max": self.totals.v_max,
                "i_min": self.totals.i_min,
                "i_max": self.totals.i_max,
                "p_max": self.totals.p_max,
                "gaps": self.totals.gaps,
            },
        }
        tmp = path.with_suffix(path.suffix + ".tmp")
        with tmp.open("w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=1)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)

    @classmethod
    def load(cls, path: str | pathlib.Path) -> "EnergyAccumulator | None":
        path = pathlib.Path(path)
        if not path.exists():
            return None
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            raw = payload.get("raw") or payload.get("totals", {})
            totals = EnergyTotals(
                energy_j=float(raw["energy_j"]),
                samples=int(raw["samples"]),
                started_at=float(raw["started_at"]),
                last_sample_at=float(raw.get("last_sample_at", time.time())),
                v_min=float(raw.get("v_min", float("inf"))),
                v_max=float(raw.get("v_max", float("-inf"))),
                i_min=float(raw.get("i_min", float("inf"))),
                i_max=float(raw.get("i_max", float("-inf"))),
                p_max=float(raw.get("p_max", 0.0)),
                gaps=int(raw.get("gaps", 0)),
            )
            return cls(totals)
        except (KeyError, ValueError, TypeError, json.JSONDecodeError):
            return None
