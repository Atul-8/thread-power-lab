#!/usr/bin/env python3
"""Analyze the per-experiment power summary and derive the Thread overhead."""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
BASE_COLUMNS = ["variant", "avg_mA", "peak_mA", "energy_mWh", "reports", "received", "measurement_s", "notes"]
DERIVED_COLUMNS = ["round", "board_floor_mA", "net_mA", "uah_per_report", "days_1600mah"]
BATTERY_MAH = 1600.0


def load_contract() -> dict:
    with (ROOT / "experiment.yaml").open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def read_summary(path: Path) -> list[dict[str, str]]:
    if not path.is_file():
        raise SystemExit(f"missing {path}; run power-bench capture/import for every experiment first")
    with path.open("r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        missing = [column for column in BASE_COLUMNS if column not in (reader.fieldnames or [])]
        if missing:
            raise SystemExit(f"{path} misses columns: {missing}")
        return [dict(row) for row in reader]


def to_float(value: str) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return float("nan")


def compute_rows(rows: list[dict[str, str]], contract: dict) -> list[dict[str, str]]:
    interval_s = float(contract["timing"]["report_s"])
    floors = [to_float(row["avg_mA"]) for row in rows if row["variant"] == "th6"]
    board_floor = sum(floors) / len(floors) if floors else float("nan")

    counters: dict[str, int] = {}
    computed: list[dict[str, str]] = []
    for row in rows:
        variant = row["variant"]
        counters[variant] = counters.get(variant, 0) + 1
        avg = to_float(row["avg_mA"])
        net = avg - board_floor if floors else float("nan")
        uah = avg * (interval_s / 3600.0) * 1000.0
        days = (BATTERY_MAH / avg) / 24.0 if avg > 0 else float("nan")
        out = dict(row)
        out["round"] = str(counters[variant])
        out["board_floor_mA"] = f"{board_floor:.4f}" if floors else ""
        out["net_mA"] = f"{net:.4f}" if floors else ""
        out["uah_per_report"] = f"{uah:.3f}"
        out["days_1600mah"] = f"{days:.2f}"
        computed.append(out)
    return computed


def aggregate(computed: list[dict[str, str]]) -> list[dict[str, str]]:
    order: list[str] = []
    grouped: dict[str, list[dict[str, str]]] = {}
    for row in computed:
        if row["variant"] not in grouped:
            order.append(row["variant"])
            grouped[row["variant"]] = []
        grouped[row["variant"]].append(row)

    result = []
    for variant in order:
        rows = grouped[variant]
        merged: dict[str, str] = {"variant": variant, "rounds": str(len(rows))}
        for key in ("avg_mA", "peak_mA", "energy_mWh", "net_mA", "uah_per_report", "days_1600mah"):
            values = [to_float(row.get(key, "")) for row in rows]
            values = [value for value in values if value == value]
            merged[key] = f"{sum(values) / len(values):.4f}" if values else ""
        merged["board_floor_mA"] = rows[0].get("board_floor_mA", "")
        merged["reports"] = ",".join(row.get("reports", "") for row in rows)
        merged["received"] = ",".join(row.get("received", "") for row in rows)
        merged["measurement_s"] = ",".join(row.get("measurement_s", "") for row in rows)
        result.append(merged)
    return result


def write_csv(path: Path, rows: list[dict[str, str]], columns: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def draw_chart(aggregated: list[dict[str, str]], target: Path) -> None:
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        print("matplotlib not installed; skip chart (pip install matplotlib)")
        return

    variants = [row["variant"] for row in aggregated]
    net = [to_float(row["net_mA"]) for row in aggregated]
    floor = to_float(aggregated[0].get("board_floor_mA", "0")) if aggregated else 0.0
    fig, ax = plt.subplots(figsize=(10, 5))
    ax.bar(variants, net, color="#2b6cb0", label="net_mA (Thread overhead)")
    ax.axhline(floor, color="#c53030", linestyle="--", label=f"board floor {floor:.3f} mA")
    ax.set_ylabel("mA")
    ax.set_title("Thread power ladder (net of board floor)")
    ax.set_xticks(range(len(variants)))
    ax.set_xticklabels(variants, rotation=20, ha="right")
    ax.legend()
    fig.tight_layout()
    fig.savefig(target, dpi=140)
    print(f"wrote {target}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--outdir", type=Path, default=ROOT / "results")
    parser.add_argument("--summary", type=Path, default=None)
    parser.add_argument("--no-chart", action="store_true")
    args = parser.parse_args(argv)

    outdir = args.outdir
    summary = args.summary or (outdir / "summary.csv")
    analysis = outdir / "analysis.csv"
    chart = outdir / "summary.png"

    contract = load_contract()
    rows = read_summary(summary)
    computed = compute_rows(rows, contract)
    if not any(row["variant"] == "th6" for row in rows):
        print("WARNING: no th6 rows, net_mA cannot be computed")

    columns = BASE_COLUMNS + [c for c in DERIVED_COLUMNS if c not in BASE_COLUMNS]
    write_csv(summary, computed, columns)
    aggregated = aggregate(computed)
    agg_columns = ["variant", "rounds", "avg_mA", "peak_mA", "net_mA", "uah_per_report",
                   "days_1600mah", "board_floor_mA", "energy_mWh", "reports", "received", "measurement_s"]
    write_csv(analysis, aggregated, agg_columns)
    print(f"wrote {summary} and {analysis}")

    print(f"{'variant':22} {'avg_mA':>8} {'net_mA':>8} {'uAh/report':>11} {'days':>6}")
    for row in aggregated:
        print(
            f"{row['variant']:22} {row['avg_mA']:>8} {row['net_mA']:>8} "
            f"{row['uah_per_report']:>11} {row['days_1600mah']:>6}"
        )
    if not args.no_chart:
        draw_chart(aggregated, chart)
    return 0


if __name__ == "__main__":
    sys.exit(main())