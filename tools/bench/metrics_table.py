#!/usr/bin/env python3
"""Compute the rigorous per-experiment metrics the README table needs.

Columns: peak, trough, active-period average, sleep-period average, per-cycle average.
Active = bucket average above 10 mA (radio on); sleep = below that.  Per-cycle average is the
charge moved in one 120 s cycle divided by the cycle length, i.e. the true duty-cycle number.
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

DELIVERY = Path(__file__).resolve().parents[2] / "results"
ACTIVE_MA = 10.0


def metrics(path: Path) -> dict:
    with path.open(encoding="utf-8", newline="") as handle:
        rows = [(float(r["elapsed_s"]), float(r["i_avg"]), float(r["i_max"]),
                 float(r.get("i_min") or 0.0), int(float(r["samples"])))
                for r in csv.DictReader(handle) if r.get("elapsed_s")]
    weights = sum(r[4] for r in rows)
    mean = sum(r[1] * r[4] for r in rows) / weights
    peak = max(r[2] for r in rows) * 1000
    # trough = 10th percentile of the bucket averages: the steady low state, robust to meter
    # noise blips (the raw per-bucket i_min is 0 on this meter).
    ordered = sorted(r[1] for r in rows)
    trough = ordered[max(0, int(len(ordered) * 0.10))] * 1000
    active = [r for r in rows if r[1] * 1000 >= ACTIVE_MA]
    sleep = [r for r in rows if r[1] * 1000 < ACTIVE_MA]
    active_avg = (sum(r[1] * r[4] for r in active) / sum(r[4] for r in active) * 1000) if active else None
    sleep_avg = (sum(r[1] * r[4] for r in sleep) / sum(r[4] for r in sleep) * 1000) if sleep else None
    span = rows[-1][0]
    cycles = span / 120.0
    per_cycle_mA = mean * 1000
    charge_uAh = mean * 1000 * span / 3600 * 1000 / 1000  # mA*s -> uAh
    return {
        "rows": len(rows),
        "span_s": round(span, 1),
        "peak_mA": round(peak, 1),
        "trough_mA": round(trough, 3),
        "active_avg_mA": round(active_avg, 2) if active_avg is not None else None,
        "sleep_avg_mA": round(sleep_avg, 3) if sleep_avg is not None else None,
        "active_share_pct": round(len(active) / len(rows) * 100, 1),
        "cycle_avg_mA": round(per_cycle_mA, 3),
        "per_cycle_uAh": round(mean * 1000 * 120 / 3.6, 1),
        "cycles": round(cycles, 1),
        "total_uAh": round(charge_uAh, 1),
    }


def main() -> None:
    out = {}
    for csv_path in sorted((DELIVERY / "csv").glob("*.csv")):
        name = csv_path.stem
        out[name] = metrics(csv_path)
        m = out[name]
        print(f"{name:16} peak={m['peak_mA']:7.1f} trough={m['trough_mA']:6.3f} "
              f"active={str(m['active_avg_mA']):>6} sleep={str(m['sleep_avg_mA']):>7} "
              f"cycle_avg={m['cycle_avg_mA']:7.3f} per_cycle={m['per_cycle_uAh']:6.1f} uAh "
              f"active_share={m['active_share_pct']:5.1f}%")
    (DELIVERY / "metrics.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print("written metrics.json")


if __name__ == "__main__":
    main()
