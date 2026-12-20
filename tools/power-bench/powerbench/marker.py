from __future__ import annotations

import csv
from pathlib import Path


def decode_marker(samples: list[tuple[float, float, float]]) -> list[dict[str, float]]:
    pulses: list[dict[str, float]] = []
    start: float | None = None
    peak = 0.0
    for t, marker, current in samples:
        high = marker >= 0.5
        if high:
            if start is None:
                start = t
                peak = current
            else:
                peak = max(peak, current)
        elif start is not None:
            pulses.append(
                {
                    "start_s": round(start, 6),
                    "end_s": round(t, 6),
                    "width_ms": round((t - start) * 1000.0, 3),
                    "peak_mA": round(peak, 4),
                }
            )
            start = None
            peak = 0.0
    if start is not None:
        last_t = samples[-1][0]
        pulses.append(
            {
                "start_s": round(start, 6),
                "end_s": round(last_t, 6),
                "width_ms": round((last_t - start) * 1000.0, 3),
                "peak_mA": round(peak, 4),
            }
        )
    return pulses


def load_marker_csv(path: Path, time_column: str, marker_column: str, current_column: str) -> list[tuple[float, float, float]]:
    rows: list[tuple[float, float, float]] = []
    with Path(path).open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        missing = [c for c in (time_column, marker_column, current_column) if c not in (reader.fieldnames or [])]
        if missing:
            raise ValueError(f"{path} misses columns {missing}; available: {reader.fieldnames}")
        for row in reader:
            try:
                rows.append((float(row[time_column]), float(row[marker_column]), float(row[current_column])))
            except (TypeError, ValueError):
                continue
    return rows


def write_pulse_csv(path: Path, exp: str, pulses: list[dict[str, float]]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=["exp", "start_s", "end_s", "width_ms", "peak_mA"])
        writer.writeheader()
        for pulse in pulses:
            writer.writerow({"exp": exp, **pulse})
    return path


def summarize_pulses(pulses: list[dict[str, float]]) -> dict[str, float]:
    if not pulses:
        return {"count": 0, "mean_width_ms": 0.0, "mean_peak_mA": 0.0}
    return {
        "count": len(pulses),
        "mean_width_ms": sum(p["width_ms"] for p in pulses) / len(pulses),
        "mean_peak_mA": sum(p["peak_mA"] for p in pulses) / len(pulses),
    }