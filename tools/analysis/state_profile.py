"""Two-state power profile: separate the sleep/idle plateau from the wake/work bursts.

A single average hides what matters for a battery report. This tool fits the current histogram of a
normalised capture (10 Hz grid, one row per 0.1 s) with the two dominant modes and reports:

  idle  (sleep/steady state): plateau current -- median, p10/p90, and the share of time there
  work  (wake/active bursts) : burst current  -- median, peak, burst length, and the share of time there
  duty cycle, energy split, and a consistency check (avg == time-weighted blend of the two)

Threshold = midpoint between the two histogram peaks in log-current space, so it adapts to both a
62 mA always-on device and a 3 mA sleepy one without a hand-tuned constant.
"""
from __future__ import annotations

import argparse
import csv
import math
from pathlib import Path

import numpy as np


def load(series_path: Path) -> tuple[np.ndarray, np.ndarray]:
    times, currents = [], []
    with series_path.open(newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            try:
                currents.append(float(row["p_mW"]) / float(row["v_V"]))
            except (KeyError, ValueError, ZeroDivisionError):
                continue
            times.append(float(row["t_s"]))
    if not currents:
        raise SystemExit(f"{series_path}: no usable rows")
    return np.array(times), np.array(currents)


def two_state(currents: np.ndarray) -> dict[str, float]:
    logs = np.log10(np.clip(currents, 1e-3, None))
    hist, edges = np.histogram(logs, bins=160)
    centres = (edges[:-1] + edges[1:]) / 2.0
    smoothed = np.convolve(hist, np.ones(5) / 5.0, mode="same")
    order = np.argsort(smoothed)[::-1]
    peaks = []
    for index in order:
        if all(abs(centres[index] - centres[existing]) > 0.15 for existing in peaks):
            peaks.append(int(index))
        if len(peaks) == 2:
            break
    single_mode = len(peaks) < 2
    if single_mode:
        # Always-on device: the wake bursts ride only a few percent above the idle plateau, so the
        # histogram stays unimodal. Split at median + 5 % -- the same rule the old summarizer used,
        # and it is reported as such so the two report styles stay comparable.
        threshold = float(np.median(currents) * 1.05)
    else:
        low, high = sorted(peaks)
        threshold = 10 ** ((centres[low] + centres[high]) / 2.0)
    idle_mask = currents < threshold
    work_mask = ~idle_mask
    idle = currents[idle_mask]
    work = currents[work_mask]
    idle_share = float(idle_mask.mean())
    work_share = 1.0 - idle_share
    idle_mA = float(np.median(idle)) if idle.size else math.nan
    work_mA = float(np.median(work)) if work.size else math.nan
    # energy split: mean current * share (both measured on the same 0.1 s grid)
    idle_energy = float(idle.mean() * idle_share) if idle.size else 0.0
    work_energy = float(work.mean() * work_share) if work.size else 0.0
    return {
        "threshold_mA": threshold,
        "idle_mA": idle_mA,
        "idle_p10_mA": float(np.percentile(idle, 10)) if idle.size else math.nan,
        "idle_p90_mA": float(np.percentile(idle, 90)) if idle.size else math.nan,
        "work_mA": work_mA,
        "work_peak_mA": float(work.max()) if work.size else math.nan,
        "idle_share_pct": idle_share * 100.0,
        "work_share_pct": work_share * 100.0,
        "energy_idle_pct": 100.0 * idle_energy / (idle_energy + work_energy),
        "energy_work_pct": 100.0 * work_energy / (idle_energy + work_energy),
        "blend_mA": idle_mA * idle_share + work_mA * work_share,
        "avg_mA": float(currents.mean()),
    }


def bursts(times: np.ndarray, currents: np.ndarray, threshold: float, gap_s: float = 0.4) -> list[dict[str, float]]:
    runs: list[dict[str, float]] = []
    current_run = None
    for time_value, current in zip(times, currents):
        if current >= threshold:
            if current_run is None:
                current_run = {"start": time_value, "end": time_value, "peak": current}
            else:
                if time_value - current_run["end"] > gap_s:
                    runs.append(current_run)
                    current_run = {"start": time_value, "end": time_value, "peak": current}
                else:
                    current_run["end"] = time_value
                    current_run["peak"] = max(current_run["peak"], current)
            current_run["end"] = time_value
        elif current_run is not None and time_value - current_run["end"] > gap_s:
            runs.append(current_run)
            current_run = None
    if current_run is not None:
        runs.append(current_run)
    for run in runs:
        run["duration_ms"] = (run["end"] - run["start"] + 0.1) * 1000.0
    return runs


def main() -> None:
    parser = argparse.ArgumentParser(description="report idle-mode and work-mode power separately")
    parser.add_argument("csv", type=Path, help="normalised *_samples.csv")
    parser.add_argument("--period-s", type=float, default=0.0,
                        help="expected wake period; when given, burst interval stats are reported too")
    args = parser.parse_args()

    times, currents = load(args.csv)
    stats = two_state(currents)
    runs = bursts(times, currents, stats["threshold_mA"])
    durations = np.array([run["duration_ms"] for run in runs]) if runs else np.array([])

    print(f"== {args.csv.name} ==")
    print(f"  idle (sleep)  {stats['idle_mA']:.3f} mA   p10/p90 {stats['idle_p10_mA']:.3f}/{stats['idle_p90_mA']:.3f}"
          f"   time share {stats['idle_share_pct']:.2f}%   energy share {stats['energy_idle_pct']:.1f}%")
    print(f"  work (active) {stats['work_mA']:.3f} mA   peak {stats['work_peak_mA']:.3f}"
          f"   time share {stats['work_share_pct']:.2f}%   energy share {stats['energy_work_pct']:.1f}%")
    print(f"  bursts {len(runs)}   mean/p90 length "
          f"{durations.mean():.0f}/{np.percentile(durations, 90):.0f} ms   threshold {stats['threshold_mA']:.3f} mA"
          if runs else "  bursts 0")
    if args.period_s > 0 and len(runs) > 1:
        starts = np.array([run["start"] for run in runs])
        gaps = np.diff(starts)
        print(f"  burst interval median {np.median(gaps):.1f} s (expected {args.period_s:.1f} s)")
    print(f"  avg {stats['avg_mA']:.3f} mA   model blend {stats['blend_mA']:.3f} mA "
          f"({abs(stats['blend_mA'] - stats['avg_mA']) / stats['avg_mA'] * 100:.2f}% off)")


if __name__ == "__main__":
    main()
