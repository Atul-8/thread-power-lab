from __future__ import annotations

import argparse
import csv
import os
import sys
from pathlib import Path

import yaml

from . import iotpower
from .drivers import build_driver, load_meter_config
from .marker import decode_marker, load_marker_csv, summarize_pulses, write_pulse_csv
from .session import capture, import_file, load_experiments, resolve_spec
from .store import ensure_summary

PACKAGE_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = PACKAGE_ROOT / "config"
DEFAULT_RESULTS = PACKAGE_ROOT / "results"


def board_floor(outdir: Path) -> float:
    path = outdir / "summary.csv"
    if not path.is_file():
        return 0.0
    values = []
    with path.open("r", encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            if row.get("variant") == "th6":
                try:
                    values.append(float(row["avg_mA"]))
                except (KeyError, TypeError, ValueError):
                    continue
    return sum(values) / len(values) if values else 0.0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="powerbench", description="current-meter capture harness")
    parser.add_argument("--config-dir", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--outdir", type=Path, default=DEFAULT_RESULTS)
    sub = parser.add_subparsers(dest="command", required=True)

    cap = sub.add_parser("capture", help="warm-up then capture a measured window")
    cap.add_argument("--exp", required=True)
    cap.add_argument("--warmup", type=float, default=None)
    cap.add_argument("--window", type=float, default=None)
    cap.add_argument("--meter", default="manual")
    cap.add_argument("--round", type=int, default=1)
    cap.add_argument("--seconds", type=float, default=None,
                     help="total capture seconds for iotpower_cc (default warmup+window)")
    cap.add_argument("--archive-hz", type=float, default=10.0,
                     help="iotpower_cc archive rate: 10 = 100 ms buckets (default view), "
                          "100 = 10 ms buckets (real 100 Hz for sleepy cells)")
    cap.add_argument("--idf-version", default=os.environ.get("IDF_VERSION", "unknown"))
    cap.add_argument("--reports", default="")
    cap.add_argument("--received", default="")
    cap.add_argument("--notes", default="")
    cap.add_argument("--ad-hoc", action="store_true",
                     help="accept an --exp label that is not in experiments.yaml (ESPHome/Matter cells)")

    imp = sub.add_parser("import", help="import a vendor CSV export or an iotpower_cc session")
    imp.add_argument("--exp", required=True)
    imp.add_argument("--file", type=Path, default=None)
    imp.add_argument("--session", type=Path, default=None, help="iotpower_cc session directory")
    imp.add_argument("--meter", default="csv_generic")
    imp.add_argument("--round", type=int, default=1)
    imp.add_argument("--idf-version", default=os.environ.get("IDF_VERSION", "unknown"))
    imp.add_argument("--window", type=float, default=None)
    imp.add_argument("--reports", default="")
    imp.add_argument("--received", default="")
    imp.add_argument("--notes", default="")

    rep = sub.add_parser("report", help="summarize results and draw the comparison chart")
    rep.add_argument("--no-chart", action="store_true")

    mark = sub.add_parser("marker", help="decode the GPIO wake marker channel")
    mark.add_argument("--exp", required=True)
    mark.add_argument("--file", type=Path, required=True)
    mark.add_argument("--time-col", default="time_s")
    mark.add_argument("--marker-col", default="marker")
    mark.add_argument("--current-col", default="current_mA")
    return parser


def report(outdir: Path, no_chart: bool, specs: dict) -> int:
    path = ensure_summary(outdir)
    rows = list(csv.DictReader(path.open("r", encoding="utf-8", newline="")))
    if not rows:
        print(f"{path} has no rows yet")
        return 1
    grouped: dict[str, list[float]] = {}
    for row in rows:
        try:
            avg = float(row["avg_mA"])
        except (KeyError, TypeError, ValueError):
            continue
        grouped.setdefault(row["variant"], []).append(avg)
    floor = board_floor(outdir)
    print(f"{'variant':8} {'rounds':>6} {'avg_mA':>9} {'net_mA':>9} {'uAh/report':>11} {'days':>7}")
    for variant, values in grouped.items():
        avg = sum(values) / len(values)
        interval = specs[variant].interval_s if variant in specs else 120.0
        uah = avg * (interval / 3600.0) * 1000.0
        days = 1600.0 / avg / 24.0 if avg else 0.0
        print(f"{variant:8} {len(values):>6} {avg:>9.3f} {avg - floor:>9.3f} {uah:>11.2f} {days:>7.1f}")
    if not no_chart:
        try:
            import matplotlib

            matplotlib.use("Agg")
            import matplotlib.pyplot as plt
        except ImportError:
            print("matplotlib not installed: pip install 'powerbench[plots]'", file=sys.stderr)
            return 0
        plots = PACKAGE_ROOT / "plots"
        plots.mkdir(exist_ok=True)
        names = list(grouped)
        avg = [sum(grouped[n]) / len(grouped[n]) for n in names]
        fig, ax = plt.subplots(figsize=(10, 5))
        ax.bar(names, avg, color="#2f855a")
        ax.set_ylabel("average mA")
        ax.set_title("Thread power bench: average current per variant")
        ax.set_xticks(range(len(names)))
        ax.set_xticklabels(names, rotation=20, ha="right")
        fig.tight_layout()
        target = plots / "comparison.png"
        fig.savefig(target, dpi=140)
        print(f"wrote {target}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    meters = load_meter_config(args.config_dir / "meters.yaml")
    specs = load_experiments(args.config_dir / "experiments.yaml")

    if args.command == "capture":
        try:
            spec = resolve_spec(specs, args.exp)
        except ValueError:
            if not getattr(args, "ad_hoc", False):
                raise
            from .session import ExperimentSpec  # noqa: PLC0415 - ad-hoc path only

            spec = ExperimentSpec(
                variant=args.exp,
                name=args.exp,
                interval_s=120.0,
                window_s=args.window or 1800.0,
                warmup_s=args.warmup or 60.0,
                voltage_v=5.0,
                battery_mAh=1600.0,
            )
            print(f"ad-hoc cell {args.exp!r}: 5.0 V / 120 s / {spec.warmup_s:.0f}+{spec.window_s:.0f} s")
        if args.meter == "iotpower_cc":
            metrics, run_dir = iotpower.capture(
                spec,
                args.outdir,
                round_index=args.round,
                warmup_s=args.warmup,
                window_s=args.window,
                seconds=args.seconds,
                idf_version=args.idf_version,
                board_floor_mA=board_floor(args.outdir),
                archive_hz=args.archive_hz,
            )
            print(f"session {run_dir}")
            print(f"avg {metrics.avg_mA:.3f} mA, peak {metrics.peak_mA:.3f} mA, "
                  f"{metrics.energy_mWh:.3f} mWh, {metrics.uah_per_report:.2f} uAh/report")
            return 0
        driver = build_driver(meters, args.meter)
        capture(driver, spec, args.outdir, warmup_s=args.warmup, window_s=args.window,
                board_floor_mA=board_floor(args.outdir), reports=args.reports,
                received=args.received, notes=args.notes)
        return 0
    if args.command == "import":
        spec = resolve_spec(specs, args.exp)
        if args.meter == "iotpower_cc":
            if args.session is None:
                parser.error("iotpower_cc import needs --session <run_dir>")
            metrics = iotpower.import_session(
                args.session,
                spec,
                args.outdir,
                round_index=args.round,
                window_s=args.window,
                idf_version=args.idf_version,
                board_floor_mA=board_floor(args.outdir),
            )
            print(f"avg {metrics.avg_mA:.3f} mA, peak {metrics.peak_mA:.3f} mA, "
                  f"{metrics.energy_mWh:.3f} mWh")
            return 0
        if args.file is None:
            parser.error("import needs --file")
        driver = build_driver(meters, args.meter, file_path=args.file)
        import_file(driver, spec, args.outdir, window_s=args.window,
                    board_floor_mA=board_floor(args.outdir), reports=args.reports,
                    received=args.received, notes=args.notes)
        return 0
    if args.command == "report":
        return report(args.outdir, args.no_chart, specs)
    if args.command == "marker":
        samples = load_marker_csv(args.file, args.time_col, args.marker_col, args.current_col)
        pulses = decode_marker(samples)
        target = args.outdir / f"{args.exp}_pulse.csv"
        write_pulse_csv(target, args.exp, pulses)
        summary = summarize_pulses(pulses)
        print(f"{summary['count']} pulses, mean width {summary['mean_width_ms']:.1f} ms, "
              f"mean peak {summary['mean_peak_mA']:.1f} mA -> {target}")
        return 0
    parser.error("unknown command")
    return 2


if __name__ == "__main__":
    sys.exit(main())