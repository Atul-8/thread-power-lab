from __future__ import annotations

import csv
import json
from datetime import datetime, timezone
from pathlib import Path

from .metrics import Metrics

SUMMARY_COLUMNS = [
    "variant",
    "avg_mA",
    "peak_mA",
    "energy_mWh",
    "reports",
    "received",
    "measurement_s",
    "notes",
]


def ensure_summary(outdir: Path) -> Path:
    outdir.mkdir(parents=True, exist_ok=True)
    path = outdir / "summary.csv"
    if not path.exists():
        with path.open("w", encoding="utf-8", newline="") as fh:
            csv.DictWriter(fh, fieldnames=SUMMARY_COLUMNS).writeheader()
    return path


def unique_path(path: Path) -> Path:
    if not path.exists():
        return path
    stem, suffix = path.stem, path.suffix
    for index in range(2, 1000):
        candidate = path.with_name(f"{stem}_{index}{suffix}")
        if not candidate.exists():
            return candidate
    raise RuntimeError(f"cannot find a free name for {path}")


def save_session(
    outdir: Path,
    variant: str,
    metrics: Metrics,
    samples: list[tuple[float, float]],
    *,
    notes: str = "",
    reports: str = "",
    received: str = "",
    meta: dict | None = None,
) -> Path:
    outdir.mkdir(parents=True, exist_ok=True)
    target = unique_path(outdir / f"{variant}.json")
    payload = {
        "variant": variant,
        "captured_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "metrics": metrics.__dict__,
        "notes": notes,
        "meta": meta or {},
        "samples": [[round(t, 6), round(current, 6)] for t, current in samples],
    }
    target.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    append_summary(outdir, variant, metrics, notes=notes, reports=reports, received=received)
    return target


def append_summary(
    outdir: Path,
    variant: str,
    metrics: Metrics,
    *,
    notes: str = "",
    reports: str = "",
    received: str = "",
) -> Path:
    path = ensure_summary(outdir)
    with path.open("r", encoding="utf-8", newline="") as fh:
        header = next(csv.reader(fh), None) or SUMMARY_COLUMNS
    row = {column: "" for column in header}
    row.update(
        {
            "variant": variant,
            "avg_mA": f"{metrics.avg_mA:.4f}",
            "peak_mA": f"{metrics.peak_mA:.4f}",
            "energy_mWh": f"{metrics.energy_mWh:.4f}",
            "reports": reports,
            "received": received,
            "measurement_s": f"{metrics.window_s:.0f}",
            "notes": notes,
        }
    )
    with path.open("a", encoding="utf-8", newline="") as fh:
        csv.DictWriter(fh, fieldnames=header).writerow(row)
    return path