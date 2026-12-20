#!/usr/bin/env python3
"""Per-poll energy profile of a sleepy-cell capture.

The analysis unit is the data poll, not the whole window: a sleepy Thread/MTD cell spends most of its
time at the sleep floor and pays a short wake (radio poll) every poll period, plus a large report
burst every 120 s. This tool reports, for one capture:

  1 baseline      I_min and the baseline median (median of the lowest 10 % samples)
  2 wake duration per poll: median + p10/p90 in ms
  3 wake peak     the highest current inside a poll wake (report bursts excluded)
  4 energy per poll: baseline term + wake term in uAh (and mWh)
  5 120 s report bursts are separate events (count, energy, period) and are excluded from the
    sleep overhead (results/README.md gate 5). A burst train is only accepted as "report events"
    when its median spacing matches --report-s (default 120 s); otherwise the bursts stay in the
    wake accounting and the run says why (a 60 s capture with 5.5 s bursts is not a sleepy window).

Input columns are auto-detected so both the results table (`date,clock,t_s,v_V,i_mA,p_mW`) and the
meter archive (`time,elapsed_s,v_avg,i_avg,...`) or session samples (`time_s,voltage_v,current_a`) work.
Async meter buckets are integrated with their real dt (trapezoid), so 10 Hz bucket jitter does not bias
the energy; the printed rate and points-per-poll use the mean interval.

Self-check: baseline term + wake term must agree with the whole-window average energy within 5 %;
the deviation is printed on every run.

Sampling is a hard limit, not a nuisance: a 10 Hz archive gives one sample per 0.1 s wake, so wake
durations/energies are reported as bounds and the tool says `need >=100 Hz archive or the raw 10 kHz
stream` instead of quoting a number it cannot resolve. Poll energies are also expected to rise
monotonically with --poll-s (a longer window holds more poll wakes); if they do not, the tool prints
the lock-in / sampling reasons instead of just handing over numbers.

    python tools/analysis/poll_profile.py results/<cell>_<stamp>_samples.csv --poll-s 10
    python tools/analysis/poll_profile.py <csv> --poll-s 1 10 60          # monotonicity check
    python tools/analysis/poll_profile.py <csv> --poll-s 10 --json         # machine-readable
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import statistics
import sys
from pathlib import Path

SELF_CHECK_TOLERANCE_PCT = 5.0
TARGET_RATE_HZ = 100.0
POINTS_PER_POLL_MIN = 100
TIME_COLUMNS = ("t_s", "time_s", "elapsed_s", "time")
CURRENT_COLUMNS = (("i_mA", 1.0), ("current_a", 1000.0), ("i_avg", 1000.0))
VOLTAGE_COLUMNS = ("v_V", "voltage_v", "v_avg")


def percentile(values: list[float], q: float) -> float:
    if not values:
        return float("nan")
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    position = (len(ordered) - 1) * q
    low = math.floor(position)
    high = math.ceil(position)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def median(values: list[float]) -> float:
    return statistics.median(values) if values else float("nan")


def runs(mask: list[bool], gap: int = 1) -> list[tuple[int, int]]:
    """Contiguous True runs; `gap` samples may be bridged inside one run."""
    found: list[tuple[int, int]] = []
    start: int | None = None
    last = -1
    for index, flag in enumerate(mask):
        if not flag:
            continue
        if start is None:
            start = index
        elif index - last > gap:
            found.append((start, last))
            start = index
        last = index
    if start is not None:
        found.append((start, last))
    return found


def load_series(path: Path) -> tuple[list[float], list[float], list[float], int]:
    if not path.is_file():
        raise SystemExit(f"no such CSV: {path}")
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        fields = list(reader.fieldnames or [])
        table = list(reader)
    time_column = next((name for name in TIME_COLUMNS if name in fields), None)
    voltage_column = next((name for name in VOLTAGE_COLUMNS if name in fields), None)
    current_column = next(((name, scale) for name, scale in CURRENT_COLUMNS if name in fields), None)
    missing = [label for label, found in (("time", time_column), ("voltage", voltage_column),
                                          ("current", current_column)) if found is None]
    if missing:
        raise SystemExit(f"{path.name}: missing {', '.join(missing)} column (columns: {fields})")
    scale = current_column[1]
    parsed: list[tuple[float, float, float]] = []
    dropped = 0
    for row in table:
        try:
            t_s = float(row[time_column])
            current = float(row[current_column[0]]) * scale
            volts = float(row[voltage_column])
        except (TypeError, ValueError):
            dropped += 1
            continue
        if not all(math.isfinite(value) for value in (t_s, current, volts)):
            dropped += 1
            continue
        parsed.append((t_s, current, volts))
    parsed.sort()
    series: list[tuple[float, float, float]] = []
    for item in parsed:
        if series and item[0] <= series[-1][0]:
            dropped += 1
            continue
        series.append(item)
    if len(series) < 3:
        raise SystemExit(f"{path.name}: {len(series)} usable rows, need at least 3")
    return ([item[0] for item in series], [item[1] for item in series],
            [item[2] for item in series], dropped)


def analyse(times: list[float], currents: list[float], volts: list[float], poll_s: float,
            event_min_ma: float | None = None, report_s: float = 120.0) -> dict:
    n = len(times)
    steps = [b - a for a, b in zip(times, times[1:]) if b > a]
    span = times[-1] - times[0]
    dt = span / (n - 1) if n > 1 and span > 0 else statistics.median(steps)
    rate = 1.0 / dt
    v_mean = statistics.fmean(volts)

    i_min = min(currents)
    low = sorted(currents)[:max(1, int(0.10 * n))]
    floor = statistics.median(low)
    spread = 1.4826 * statistics.median([abs(value - floor) for value in low])
    wake_threshold = floor + max(0.02, 5.0 * spread)
    above = [value for value in currents if value > wake_threshold]
    wake_level = percentile(above, 0.10) if above else floor
    burst_threshold = event_min_ma if event_min_ma is not None else max(2.0, 4.0 * wake_level,
                                                                       wake_level + 1.0)
    burst_runs = runs([value > burst_threshold for value in currents])
    burst_starts = [times[start] for start, _ in burst_runs]
    burst_spacing = (statistics.median([b - a for a, b in zip(burst_starts, burst_starts[1:])])
                     if len(burst_starts) > 1 else None)
    if len(burst_runs) > 1:
        is_report_train = abs(burst_spacing - report_s) <= max(5.0, 0.25 * report_s)
    else:
        is_report_train = len(burst_runs) == 1
    event_runs = burst_runs if is_report_train else []
    event_mask = ([value > burst_threshold for value in currents] if is_report_train
                  else [False] * n)
    event_note = None
    if burst_runs and not is_report_train:
        event_note = (f"{len(burst_runs)} bursts detected, median spacing {burst_spacing:.3f} s "
                      f"!= report period {report_s:g} s: NOT classified as report events (kept as "
                      f"wake); the capture does not look like a sleepy poll window.")
    elif len(burst_runs) == 1:
        event_note = (f"single burst at {burst_starts[0] - times[0]:.3f} s; the report period is "
                      f"not verifiable in this span.")
    wake_mask = [value > wake_threshold and not event for value, event in zip(currents, event_mask)]
    wake_runs = runs(wake_mask)
    widths = [dt] * len(wake_runs)
    wake_durations = [(times[end] - times[start]) + width
                      for (start, end), width in zip(wake_runs, widths)]
    wake_peaks = [max(currents[start:end + 1]) for start, end in wake_runs]
    wake_samples = [end - start + 1 for start, end in wake_runs]
    wake_starts = [times[start] for start, _ in wake_runs]
    wake_period = (statistics.median([b - a for a, b in zip(wake_starts, wake_starts[1:])])
                   if len(wake_starts) > 1 else None)

    windows = int(span // poll_s)
    partial = windows < 1
    if partial:
        windows = 1
    tail_s = span - windows * poll_s
    window_energy = [0.0] * windows

    energy_total = 0.0
    energy_event = 0.0
    energy_sleep = 0.0
    energy_wake = 0.0
    sleep_span = 0.0
    for index in range(n - 1):
        interval = times[index + 1] - times[index]
        if interval <= 0:
            continue
        power_start = volts[index] * currents[index]
        power_end = volts[index + 1] * currents[index + 1]
        energy = 0.5 * (power_start + power_end) * interval
        energy_total += energy
        is_event = event_mask[index] or event_mask[index + 1]
        if is_event:
            energy_event += energy
        else:
            energy_sleep += energy
            sleep_span += interval
            if wake_mask[index] or wake_mask[index + 1]:
                energy_wake += 0.5 * ((currents[index] - floor) * volts[index]
                                      + (currents[index + 1] - floor) * volts[index + 1]) * interval
        midpoint = 0.5 * (times[index] + times[index + 1]) - times[0]
        slot = int(midpoint // poll_s)
        if slot < windows:
            window_energy[slot] += energy

    energy_floor = floor * v_mean * sleep_span
    sleep_currents = [value for value, event in zip(currents, event_mask) if not event]
    i_mean_sleep = statistics.fmean(sleep_currents) if sleep_currents else 0.0
    energy_average = i_mean_sleep * v_mean * sleep_span
    deviation_pct = (100.0 * (energy_floor + energy_wake - energy_average) / energy_average
                     if energy_average > 0 else 0.0)
    per_poll_sleep = energy_sleep / windows
    energy_event_runs = []
    for start, end in event_runs:
        energy_event_runs.append({
            "start_s": round(times[start] - times[0], 3),
            "duration_ms": round(((times[end] - times[start]) + dt) * 1000.0, 1),
            "peak_mA": round(max(currents[start:end + 1]), 3),
        })
    event_starts = [times[start] for start, _ in event_runs]
    event_period = (statistics.median([b - a for a, b in zip(event_starts, event_starts[1:])])
                    if len(event_starts) > 1 else None)

    points_per_poll = poll_s / dt
    warnings = []
    if rate < TARGET_RATE_HZ:
        warnings.append(f"{rate:.2f} Hz archive < {TARGET_RATE_HZ:.0f} Hz: a 0.1 s wake is only "
                        f"{0.1 / dt:.1f} sample(s) wide; need >=100 Hz archive or the raw 10 kHz "
                        f"stream. Wake duration/peak/energy below are sampling bounds, not "
                        f"measurements.")
    if points_per_poll < POINTS_PER_POLL_MIN:
        warnings.append(f"{points_per_poll:.0f} samples per {poll_s:g} s poll < "
                        f"{POINTS_PER_POLL_MIN} (contract gate 1).")
    if wake_samples and statistics.median(wake_samples) <= 2:
        warnings.append("wake bursts hold <=2 samples; durations are lower bounds.")

    return {
        "poll_s": poll_s,
        "rows": n,
        "span_s": round(span, 3),
        "dt_s": round(dt, 6),
        "rate_hz": round(rate, 3),
        "windows": windows,
        "tail_s": round(tail_s, 3),
        "partial": partial,
        "i_min_mA": round(i_min, 4),
        "floor_mA": round(floor, 4),
        "floor_band_mA": [round(percentile(low, 0.1), 4), round(percentile(low, 0.9), 4)],
        "wake_threshold_mA": round(wake_threshold, 4),
        "burst_threshold_mA": round(burst_threshold, 4),
        "burst_count": len(burst_runs),
        "burst_spacing_s": round(burst_spacing, 3) if burst_spacing else None,
        "wake_count": len(wake_runs),
        "wake_duration_ms": {
            "median": round(median(wake_durations) * 1000.0, 1),
            "p10": round(percentile(wake_durations, 0.10) * 1000.0, 1),
            "p90": round(percentile(wake_durations, 0.90) * 1000.0, 1),
        },
        "wake_peak_mA": round(max(wake_peaks), 3) if wake_peaks else 0.0,
        "wake_peak_p95_mA": round(percentile(wake_peaks, 0.95), 3) if wake_peaks else 0.0,
        "wake_period_s": round(wake_period, 3) if wake_period else None,
        "wake_samples_median": statistics.median(wake_samples) if wake_samples else 0,
        "energy_total_mJ": round(energy_total, 4),
        "energy_sleep_mJ": round(energy_sleep, 4),
        "energy_event_mJ": round(energy_event, 4),
        "energy_floor_mJ": round(energy_floor, 4),
        "energy_wake_mJ": round(energy_wake, 4),
        "energy_average_mJ": round(energy_average, 4),
        "energy_per_poll": {
            "uAh": round(per_poll_sleep / v_mean / 3.6, 4),
            "mWh": round(per_poll_sleep / 3600.0, 7),
            "floor_uAh": round(energy_floor / windows / v_mean / 3.6, 4),
            "wake_uAh": round(energy_wake / windows / v_mean / 3.6, 4),
        },
        "event_count": len(event_runs),
        "event_energy_uAh": round(energy_event / v_mean / 3.6, 4),
        "event_period_s": round(event_period, 3) if event_period else None,
        "event_runs": energy_event_runs,
        "event_note": event_note,
        "report_period_s": report_s,
        "self_check": {
            "tolerance_pct": SELF_CHECK_TOLERANCE_PCT,
            "deviation_pct": round(deviation_pct, 3),
            "pass": abs(deviation_pct) <= SELF_CHECK_TOLERANCE_PCT,
        },
        "resolution": {
            "points_per_poll": round(points_per_poll, 1),
            "warning": bool(warnings),
            "messages": warnings,
        },
    }


def format_report(path: Path, dropped: int, result: dict) -> list[str]:
    lines = [f"file        : {path}",
             f"series      : {result['rows']} rows ({dropped} dropped)  span {result['span_s']:.3f} s"
             f"  dt {result['dt_s']:.4f} s  rate {result['rate_hz']:.2f} Hz"]
    for message in result["resolution"]["messages"]:
        lines.append(f"RESOLUTION  : WARNING {message}")
    if not result["resolution"]["messages"]:
        lines.append(f"RESOLUTION  : OK  {result['resolution']['points_per_poll']:.0f} samples per "
                     f"{result['poll_s']:g} s poll")
    window_note = "partial window: span shorter than poll_s" if result["partial"] else \
        (f"tail {result['tail_s']:.1f} s excluded" if result["tail_s"] > 1e-9 else "no tail")
    covered = result["span_s"] if result["partial"] else result["windows"] * result["poll_s"]
    lines.append(f"poll        : {result['poll_s']:g} s -> {result['windows']} windows, "
                 f"{covered:g} s covered, {window_note}")
    lines.append(f"baseline    : I_min {result['i_min_mA']:.3f} mA | baseline median "
                 f"{result['floor_mA']:.3f} mA | floor band p10/p90 "
                 f"{result['floor_band_mA'][0]:.3f}/{result['floor_band_mA'][1]:.3f} mA")
    if result["wake_count"]:
        limited = " (sampling-limited lower bound)" if result["wake_samples_median"] <= 2 else ""
        lines.append(f"wake        : {result['wake_count']} wakes | duration median "
                     f"{result['wake_duration_ms']['median']:.1f} ms (p10 "
                     f"{result['wake_duration_ms']['p10']:.1f} / p90 "
                     f"{result['wake_duration_ms']['p90']:.1f}){limited} | peak "
                     f"{result['wake_peak_mA']:.3f} mA (p95 {result['wake_peak_p95_mA']:.3f})"
                     + (f" | period {result['wake_period_s']:.3f} s" if result["wake_period_s"] else ""))
    else:
        lines.append(f"wake        : 0 wakes (no sample above baseline + "
                     f"{result['wake_threshold_mA'] - result['floor_mA']:.3f} mA)")
    per_poll = result["energy_per_poll"]
    lines.append(f"per poll    : {per_poll['uAh']:.4f} uAh ({per_poll['mWh']:.6f} mWh) = baseline "
                 f"{per_poll['floor_uAh']:.4f} + wake {per_poll['wake_uAh']:.4f} uAh")
    check = result["self_check"]
    lines.append(f"self-check  : baseline + wake vs whole-window average {check['deviation_pct']:+.3f} % "
                 f"(<= {check['tolerance_pct']:.0f} % {'PASS' if check['pass'] else 'FAIL'})")
    events = f"events(120s): {result['event_count']} events | {result['event_energy_uAh']:.4f} uAh"
    if result["event_period_s"]:
        events += f" | period {result['event_period_s']:.3f} s"
    lines.append(events + " | excluded from the sleep overhead")
    if result["event_note"]:
        lines.append(f"events note : {result['event_note']}")
    return lines


def monotonic_reasons(polls: list[float], rate: float, wake_period: float | None,
                      partial: bool) -> list[str]:
    reasons: list[str] = []
    if rate < TARGET_RATE_HZ:
        reasons.append(f"sampling {rate:.2f} Hz < {TARGET_RATE_HZ:.0f} Hz: a 0.1 s wake cannot be "
                       f"resolved, so per-poll energy is an aggregate, not a wake cost")
    if wake_period:
        for value in polls:
            ratio = value / wake_period
            if ratio >= 1 and abs(ratio - round(ratio)) < 0.02:
                reasons.append(f"lock-in: poll_s={value:g} is an integer multiple of the measured "
                               f"wake period {wake_period:.3f} s, windows can clip wakes")
    if partial:
        reasons.append("a window shorter than poll_s was normalised by its real span")
    reasons.append("per-poll energy is not monotonic in poll_s: fix phase alignment / archive rate "
                   "before quoting the number (results/README.md gates 1-2)")
    return reasons


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("csv", type=Path)
    parser.add_argument("--poll-s", type=float, nargs="+", default=[10.0],
                        help="poll period(s) in seconds (1 10 60 = monotonicity check)")
    parser.add_argument("--event-min-ma", type=float, default=None,
                        help="current threshold for a 120 s report burst (default: auto)")
    parser.add_argument("--report-s", type=float, default=120.0,
                        help="expected report period, used to accept/reject the burst train (120)")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    args = parser.parse_args(argv)

    times, currents, volts, dropped = load_series(args.csv)
    results = [analyse(times, currents, volts, poll, args.event_min_ma, args.report_s)
               for poll in args.poll_s]

    if args.json:
        print(json.dumps({"file": str(args.csv), "dropped": dropped, "profiles": results},
                         indent=1, ensure_ascii=False))
    else:
        for result in results:
            for line in format_report(args.csv, dropped, result):
                print(line)
            print()

    failures: list[str] = []
    for result in results:
        if not result["self_check"]["pass"]:
            failures.append(f"self-check {result['self_check']['deviation_pct']:+.3f} % > "
                            f"{SELF_CHECK_TOLERANCE_PCT:.0f} % at poll_s={result['poll_s']:g}")

    if len(results) > 1:
        polls = [result["poll_s"] for result in results]
        energies = [result["energy_per_poll"]["uAh"] for result in results]
        increasing = all(b > a for a, b in zip(energies, energies[1:]))
        if not args.json:
            print(f"{'poll_s':>8} {'per-poll uAh':>14} {'baseline':>10} {'wake':>8} {'wakes':>6}")
            for result in results:
                per_poll = result["energy_per_poll"]
                print(f"{result['poll_s']:>8g} {per_poll['uAh']:>14.4f} {per_poll['floor_uAh']:>10.4f} "
                      f"{per_poll['wake_uAh']:>8.4f} {result['wake_count']:>6}")
            trail = " -> ".join(f"{value:.4f}" for value in energies)
            if increasing:
                print(f"monotonic   : PASS ({trail} uAh)")
            else:
                print(f"monotonic   : FAIL ({trail} uAh) - not a silent number:")
                for reason in monotonic_reasons(polls, results[0]["rate_hz"],
                                                results[0]["wake_period_s"], results[0]["partial"]):
                    print(f"  - {reason}")
                failures.append("per-poll energy is not monotonic in poll_s")

    if failures:
        if not args.json:
            print("\nANALYSIS NOT QUOTABLE:")
            for failure in failures:
                print(f"  - {failure}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
