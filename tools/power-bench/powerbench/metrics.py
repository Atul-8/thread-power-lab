from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Metrics:
    avg_mA: float
    peak_mA: float
    window_s: float
    voltage_v: float
    interval_s: float
    board_floor_mA: float
    energy_mWh: float
    uah_per_report: float
    net_mA: float
    days_1600mah: float
    battery_mAh: float = 1600.0

    def as_row(self) -> dict[str, str]:
        return {
            "avg_mA": f"{self.avg_mA:.4f}",
            "peak_mA": f"{self.peak_mA:.4f}",
            "energy_mWh": f"{self.energy_mWh:.4f}",
            "uah_per_report": f"{self.uah_per_report:.3f}",
            "net_mA": f"{self.net_mA:.4f}",
            "days_1600mah": f"{self.days_1600mah:.2f}",
        }


def summarize(
    samples: list[tuple[float, float]],
    *,
    window_s: float,
    interval_s: float,
    voltage_v: float,
    board_floor_mA: float,
    battery_mAh: float = 1600.0,
) -> Metrics:
    if not samples:
        raise ValueError("no current samples")
    currents = [value for _, value in samples]
    avg = sum(currents) / len(currents)
    peak = max(currents)
    return finish(avg, peak, window_s=window_s, interval_s=interval_s, voltage_v=voltage_v,
                  board_floor_mA=board_floor_mA, battery_mAh=battery_mAh)


def finish(
    avg_mA: float,
    peak_mA: float,
    *,
    window_s: float,
    interval_s: float,
    voltage_v: float,
    board_floor_mA: float,
    battery_mAh: float = 1600.0,
) -> Metrics:
    if avg_mA <= 0:
        raise ValueError("average current must be positive")
    energy = avg_mA * voltage_v * (window_s / 3600.0)
    uah = avg_mA * (interval_s / 3600.0) * 1000.0
    net = avg_mA - board_floor_mA
    days = (battery_mAh / avg_mA) / 24.0
    return Metrics(
        avg_mA=avg_mA,
        peak_mA=peak_mA,
        window_s=window_s,
        voltage_v=voltage_v,
        interval_s=interval_s,
        board_floor_mA=board_floor_mA,
        energy_mWh=energy,
        uah_per_report=uah,
        net_mA=net,
        days_1600mah=days,
        battery_mAh=battery_mAh,
    )