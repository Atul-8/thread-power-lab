#!/usr/bin/env python3
"""Supply gate: the measured rail voltage must match the declared supply block.

experiment.yaml carries the supply contract:

    supply:
      voltage_v: 5.0
      entry: "USB 5V (IoT Power CC pass-through)"
      usb_connected: true

Every capture session must agree with it, otherwise the energy numbers silently absorb a
supply change (3.8 V BAT declared while the meter sees 4.9-5.0 V = 24 % bias). The gate reads
the session's archived voltage column and compares the median (robust against burst sag) with
the declared value.

    python tools/capture/supply_gate.py --session <session-dir>      # or --csv <samples.csv>
    exit 0 PASS | 1 deviation > tolerance | 2 cannot verify

PASS also writes `<session>/supply.json` so the supply path travels with the data.
"""
from __future__ import annotations

import argparse
import csv
import json
import statistics
import sys
from datetime import datetime, timezone
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
SUPPLY_TOLERANCE_V = 0.2
VOLTAGE_COLUMNS = ("voltage_v", "v_avg")


class GateError(RuntimeError):
    pass


def load_supply(contract_path: Path | None = None) -> dict:
    path = contract_path or (ROOT / "experiment.yaml")
    if not path.is_file():
        raise GateError(f"missing contract {path}")
    with path.open("r", encoding="utf-8") as handle:
        contract = yaml.safe_load(handle) or {}
    supply = contract.get("supply")
    if not isinstance(supply, dict) or "voltage_v" not in supply:
        raise GateError(f"{path.name} carries no supply block (supply.voltage_v)")
    return supply


def find_voltage_csv(target: Path) -> Path:
    if target.is_file():
        return target
    if not target.is_dir():
        raise GateError(f"no session directory or CSV at {target}")
    for name in ("samples.csv", "samples-*.csv"):
        matches = sorted(target.glob(name))
        if matches:
            return matches[0]
    raise GateError(f"no samples.csv / samples-*.csv in {target}")


def read_voltages(path: Path) -> list[float]:
    values: list[float] = []
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        column = next((name for name in VOLTAGE_COLUMNS if name in (reader.fieldnames or [])), None)
        if column is None:
            raise GateError(f"{path.name} has no voltage column (looked for {', '.join(VOLTAGE_COLUMNS)})")
        for row in reader:
            try:
                values.append(float(row[column]))
            except (TypeError, ValueError):
                continue
    if not values:
        raise GateError(f"{path.name} carries no readable voltage samples")
    return values


def evaluate(values: list[float], declared_v: float, entry: str = "", usb_connected: bool | None = None,
             tolerance_v: float = SUPPLY_TOLERANCE_V) -> dict:
    ordered = sorted(values)
    median = statistics.median(ordered)
    deviation = median - declared_v
    result = {
        "declared_voltage_v": declared_v,
        "entry": entry,
        "usb_connected": usb_connected,
        "tolerance_v": tolerance_v,
        "measured_median_v": round(median, 4),
        "measured_mean_v": round(statistics.fmean(ordered), 4),
        "measured_p10_v": round(ordered[max(0, int(len(ordered) * 0.1) - 1)], 4),
        "measured_p90_v": round(ordered[min(len(ordered) - 1, int(len(ordered) * 0.9))], 4),
        "measured_min_v": round(ordered[0], 4),
        "measured_max_v": round(ordered[-1], 4),
        "samples": len(ordered),
        "deviation_v": round(deviation, 4),
    }
    result["verdict"] = "PASS" if abs(deviation) <= tolerance_v + 1e-9 else "FAIL"
    return result


def gate(target: Path, contract_path: Path | None = None, *, write: bool = True) -> dict:
    supply = load_supply(contract_path)
    values = read_voltages(find_voltage_csv(target))
    result = evaluate(values, float(supply["voltage_v"]), str(supply.get("entry", "")),
                      supply.get("usb_connected"), SUPPLY_TOLERANCE_V)
    result["checked_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    result["voltage_csv"] = str(find_voltage_csv(target))
    if write and target.is_dir():
        (target / "supply.json").write_text(json.dumps(result, indent=1, ensure_ascii=False), encoding="utf-8")
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--session", type=Path, help="power-bench session directory")
    target.add_argument("--csv", type=Path, help="a samples CSV with voltage_v / v_avg")
    parser.add_argument("--contract", type=Path, default=None, help="experiment.yaml (default: repo root)")
    parser.add_argument("--no-write", action="store_true", help="do not write supply.json next to the data")
    args = parser.parse_args(argv)

    try:
        result = gate(args.session or args.csv, args.contract, write=not args.no_write)
    except GateError as exc:
        print(f"FAIL cannot verify supply: {exc}")
        return 2

    print(f"supply   declared {result['declared_voltage_v']:.2f} V ({result['entry']}), "
          f"tolerance ±{result['tolerance_v']:.2f} V")
    print(f"measured median {result['measured_median_v']:.3f} V over {result['samples']} samples "
          f"(p10 {result['measured_p10_v']:.3f} / p90 {result['measured_p90_v']:.3f} / "
          f"min {result['measured_min_v']:.3f} / max {result['measured_max_v']:.3f})")
    print(f"deviation {result['deviation_v']:+.3f} V -> {result['verdict']}")
    return 0 if result["verdict"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
