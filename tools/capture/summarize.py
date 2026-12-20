#!/usr/bin/env python3
"""Summarise a results table into the numbers the matrix needs.

Reads results/<exp>_<ts>_samples.csv (date,clock,t_s,v_V,i_mA,p_mW) and prints:
  rows / span / avg / min / max / peak / V range / e_report / days_1600mah / idle-active split
  plus a ready-to-paste row for the results/README.md matrix table.

    python tools/capture/summarize.py results/esphome-s1_20261213-0158_samples.csv
    python tools/capture/summarize.py results/*_samples.csv --compare
"""
from __future__ import annotations

import argparse
import csv
import json
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BATTERY_MAH = 1600.0
REPORT_S = 120.0
ACTIVE_FACTOR = 1.05


def read_table(path: Path) -> list[dict]:
    with Path(path).open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def summarise(path: Path) -> dict:
    rows = read_table(path)
    if not rows:
        raise SystemExit(f"empty table: {path}")
    currents = [float(row["i_mA"]) for row in rows]
    volts = [float(row["v_V"]) for row in rows]
    powers = [float(row["p_mW"]) for row in rows]
    avg_ma = sum(currents) / len(currents)
    median = statistics.median(currents)
    threshold = median * ACTIVE_FACTOR
    active = [value for value in currents if value >= threshold]
    idle = [value for value in currents if value < threshold]
    span = float(rows[-1]["t_s"]) - float(rows[0]["t_s"])
    return {
        "exp": path.name.split("_")[0],
        "file": str(path.relative_to(ROOT)) if path.is_relative_to(ROOT) else str(path),
        "rows": len(rows),
        "span_s": round(span, 3),
        "first": f"{rows[0]['date']} {rows[0]['clock']}",
        "last": f"{rows[-1]['date']} {rows[-1]['clock']}",
        "avg_mA": round(avg_ma, 3),
        "min_mA": round(min(currents), 3),
        "max_mA": round(max(currents), 3),
        "peak_mA": round(max(currents), 3),
        "v_min": round(min(volts), 4),
        "v_max": round(max(volts), 4),
        "p_avg_mW": round(sum(powers) / len(powers), 3),
        "e_report_uAh": round(avg_ma * REPORT_S / 3600.0 * 1000.0, 1),
        "days_1600mah": round(BATTERY_MAH / avg_ma / 24.0, 2) if avg_ma else None,
        "active_threshold_mA": round(threshold, 3),
        "active_share_pct": round(100.0 * len(active) / len(currents), 2),
        "active_avg_mA": round(sum(active) / len(active), 3) if active else None,
        "idle_share_pct": round(100.0 * len(idle) / len(currents), 2),
        "idle_avg_mA": round(sum(idle) / len(idle), 3) if idle else None,
    }


def matrix_row(info: dict, app: str, stage: str, status: str, note: str) -> str:
    return ("| {exp} | {app} | {stage} | {status} | {avg_mA} | {e_report_uAh} | {days} | {note} |"
            .format(exp=info["exp"], app=app, stage=stage, status=status,
                    avg_mA=f"{info['avg_mA']:.3f}", e_report_uAh=f"{info['e_report_uAh']:.1f}",
                    days=f"{info['days_1600mah']:.1f}", note=note))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("files", nargs="+", type=Path)
    parser.add_argument("--compare", action="store_true", help="print a side-by-side table")
    parser.add_argument("--json", action="store_true", help="print JSON instead of prose")
    parser.add_argument("--app", default="esphome", choices=("esphome", "matter"))
    parser.add_argument("--stage", default="s1", choices=("s1", "s2", "s3"))
    parser.add_argument("--status", default="OK")
    parser.add_argument("--note", default="")
    args = parser.parse_args(argv)

    expanded: list[Path] = []
    for raw in args.files:
        text = str(raw)
        if any(ch in text for ch in "*?["):
            # PowerShell passes the pattern through unexpanded, so expand it ourselves.
            matches = sorted(Path().glob(text)) if not Path(text).is_absolute() \
                else sorted(Path(text).parent.glob(Path(text).name))
            expanded.extend(matches or [raw])
        else:
            expanded.append(raw)
    infos = [summarise(path) for path in expanded]
    if args.json:
        print(json.dumps(infos, indent=1, ensure_ascii=False))
        return 0
    for info in infos:
        print(f"== {info['file']} ==")
        print(f"  rows {info['rows']}  span {info['span_s']:.3f}s  {info['first']} -> {info['last']}")
        print(f"  avg {info['avg_mA']:.3f} mA  min {info['min_mA']:.3f}  max {info['max_mA']:.3f}"
              f"  V {info['v_min']:.4f}-{info['v_max']:.4f}  p_avg {info['p_avg_mW']:.3f} mW")
        print(f"  e_report {info['e_report_uAh']:.1f} uAh  days(1600mAh) {info['days_1600mah']:.2f}")
        print(f"  idle {info['idle_share_pct']:.2f}% @{info['idle_avg_mA']} mA   "
              f"active {info['active_share_pct']:.2f}% @{info['active_avg_mA']} mA "
              f"(threshold {info['active_threshold_mA']} mA)")
        print("  matrix: " + matrix_row(info, args.app, args.stage, args.status, args.note))
    if args.compare and len(infos) > 1:
        base = infos[0]
        print("\n== compare (delta vs first) ==")
        for info in infos[1:]:
            delta = info["avg_mA"] - base["avg_mA"]
            pct = 100.0 * delta / base["avg_mA"] if base["avg_mA"] else 0.0
            print(f"  {info['exp']}: {info['avg_mA']:.3f} mA  ({delta:+.3f} mA / {pct:+.1f}%)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
