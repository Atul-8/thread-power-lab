"""Raw -> physical conversion for the IoT Power CC.

Calibration is fetched from the device at connect time (status frame, kind 0x0404) and
must never be hard-coded: coefficients differ per unit (measured unit had zero offsets,
the vendor's own example had non-zero ones).

Voltage:  V = raw_v * c_v_slope * 100 + c_v_offset
Current:  the two high bits of the raw current word select a gain gear,
          the low 12 bits are the ADC code.

              gear 1 ~ 0.5 mA full scale (code LSB ~ 0.12 µA)
              gear 2 ~  50 mA full scale (code LSB ~ 12 µA)
              gear 3 ~   5 A full scale (code LSB ~ 1.2 mA)

          I_µA = code * i_slope(gear) * 100 + i_offset(gear)
          gear 0 is not a valid gain and yields 0 A (matches the vendor DLL behaviour).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from ..shared import constants as C


@dataclass(frozen=True, slots=True)
class Calibration:
    v_slope: float
    v_offset: float
    i_slope: tuple[float, float, float, float]  # indexed by gear
    i_offset: tuple[float, float, float, float]

    # ------------------------------------------------------------------ build
    @classmethod
    def from_coefficients(cls, coefficients: tuple[float, ...]) -> "Calibration":
        if len(coefficients) != 8:
            raise ValueError(f"expected 8 calibration floats, got {len(coefficients)}")
        c = tuple(float(x) for x in coefficients)
        # c[0..1] voltage slope/offset, then gear 1..3 slope/offset pairs
        i_slope = (0.0, c[2], c[4], c[6])
        i_offset = (0.0, c[3], c[5], c[7])
        return cls(v_slope=c[0], v_offset=c[1], i_slope=i_slope, i_offset=i_offset)

    def to_dict(self) -> dict[str, object]:
        return {
            "v_slope": self.v_slope,
            "v_offset": self.v_offset,
            "i_slope": list(self.i_slope),
            "i_offset": list(self.i_offset),
        }

    # -------------------------------------------------------------- convert
    def voltage(self, raw: np.ndarray | int) -> np.ndarray:
        """Raw voltage word -> volts."""
        arr = np.asarray(raw, dtype=np.float64)
        return arr * self.v_slope * 100.0 + self.v_offset

    def current_a(self, voltage_raw: np.ndarray, current_raw: np.ndarray) -> np.ndarray:
        """Raw voltage/current words -> amperes (vectorised)."""
        v_raw = np.asarray(voltage_raw, dtype=np.uint16)
        i_raw = np.asarray(current_raw, dtype=np.uint16)
        gear = (i_raw >> C.GEAR_SHIFT) & C.GEAR_MASK
        code = (i_raw & C.CODE_MASK).astype(np.float64)
        slope = np.asarray(self.i_slope, dtype=np.float64)[gear]
        offset = np.asarray(self.i_offset, dtype=np.float64)[gear]
        microamps = code * slope * 100.0 + offset
        # gear 0 is invalid: report exactly zero instead of a bogus reading
        microamps = np.where(gear == 0, 0.0, microamps)
        return microamps / 1e6

    def power_w(self, voltage_raw: np.ndarray, current_raw: np.ndarray) -> np.ndarray:
        return self.voltage(voltage_raw) * self.current_a(voltage_raw, current_raw)

    # -------------------------------------------------------------- helpers
    @property
    def full_scale_voltage(self) -> float:
        return (2 ** 12 - 1) * self.v_slope * 100.0

    def estimated_full_scale_current(self, gear: int) -> float:
        return (2 ** 12 - 1) * self.i_slope[gear] * 100.0 / 1e6


def decode_gear(raw: int) -> int:
    return (int(raw) >> C.GEAR_SHIFT) & C.GEAR_MASK
