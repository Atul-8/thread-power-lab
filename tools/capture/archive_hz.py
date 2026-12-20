#!/usr/bin/env python3
"""Sleepy-cell gate 1: build the >=100 Hz archive and prove the resolution in points.

The meter streams at 10 kHz. A session captured with `powerbench capture --archive-hz 100`
(the default of capture_chain.py) stores 10 ms buckets (`samples-YYYYMMDD.csv`, one row per
0.01 s with the 100 raw samples behind it); older sessions store 10 Hz buckets (0.1 s / 1000
samples). results/README.md gate 1 asks a sleeping cell for a >=100 Hz archive (or the raw
10 kHz stream) and judges it by two counts: >=100 points per poll period and >=3 points per
wake. This tool produces that archive from the session's own buckets and prints both counts.

Two files land next to the session (override with `--outdir`):

    samples-100hz.csv                     t_s, v_V, i_mA   (10 ms grid, zero-order hold)
    <exp>_<YYYYMMDD-HHMM>_samples.csv     date, clock, t_s, v_V, i_mA, p_mW (contract 6 columns)
    archive-100hz.json                    the evidence below, so it travels with the data

The 10 ms grid is built by `network_time.samples_table`, i.e. exactly the anchoring path the 10 Hz
results view already uses: each grid slot takes the most recent archived bucket (zero-order hold,
no interpolation) and `date`/`clock` = that bucket's wall clock corrected by the NTP offset. No
anchor information -> the tool exits with an error instead of inventing timestamps.

Resolution is a property of the meter's bucket size, not of this tool. A session captured with
`powerbench capture --archive-hz 100` (the default of `capture_chain.py`) already stores 10 ms
buckets; `build` detects that from the archive's own `elapsed_s` spacing and copies those rows
through instead of upsampling them onto a synthetic grid (`passthrough: true` in the sidecar).
Only a 10 Hz session is upsampled, and then the note says the information stays 100 ms wide --
that view satisfies the row count, not the resolution, so gate 1 wants the 100 Hz capture.

    python tools/capture/archive_hz.py --session <dir> --offset-s -2.54 --poll-s 10
    python tools/capture/archive_hz.py --session <dir> --hz 10 --outdir <dir>   # 10 Hz control
    python tools/capture/validate_results.py <exp>_<stamp>_samples.csv --min-rate-hz 100
"""
from __future__ import annotations

import argparse
import csv
import json
import statistics
import sys
from bisect import bisect_left, bisect_right
from datetime import datetime
from pathlib import Path

import network_time
import phase as phase_meta

DEFAULT_HZ = 100.0
TARGET_HZ = 100.0
POINTS_PER_POLL_MIN = 100
POINTS_PER_WAKE_MIN = 3
COMPACT_FIELDS = ["t_s", "v_V", "i_mA"]
ANCHOR_FILES = ("network_time.json", "anchor.json")
ZOH_SAMPLES = 200


class ArchiveError(RuntimeError):
    pass


def session_meta(session: Path) -> dict:
    meta = phase_meta.load_json(session / "meta.json")
    if meta is None:
        raise ArchiveError(f"{session / 'meta.json'} is missing or not readable JSON")
    return meta


def exp_name(session: Path, meta: dict) -> str:
    experiment = meta.get("experiment")
    name = experiment.get("name") if isinstance(experiment, dict) else None
    if isinstance(name, str) and name:
        return name
    return session.name


def session_stamp(session: Path, meta: dict) -> str:
    """`YYYYMMDD-HHMM` of the capture start, in the local clock (contract naming)."""
    started = meta.get("started_at")
    try:
        return datetime.fromtimestamp(float(started)).strftime("%Y%m%d-%H%M")
    except (TypeError, ValueError):
        head = session.name.split("-")
        if len(head) >= 2 and len(head[0]) == 8 and len(head[1]) >= 4:
            return f"{head[0]}-{head[1][:4]}"
    raise ArchiveError(f"{session.name}: cannot derive the capture timestamp (meta.json started_at)")


def anchor_offset(session: Path, meta: dict, cli_offset: float | None) -> tuple[float, str]:
    """NTP offset (network - local) or a refusal -- no fabricated timestamps."""
    if cli_offset is not None:
        return float(cli_offset), "cli --offset-s"
    for name in ANCHOR_FILES:
        payload = phase_meta.load_json(session / name)
        if isinstance(payload, dict) and payload.get("offset_s") is not None:
            return float(payload["offset_s"]), name
    stored = meta.get("network_time")
    if isinstance(stored, dict) and stored.get("offset_s") is not None:
        return float(stored["offset_s"]), "meta.json network_time.offset_s"
    raise ArchiveError(
        f"{session.name}: no network-time anchor (no network_time.json / anchor.json / "
        f"meta.json network_time.offset_s); run `python tools/capture/network_time.py offset` "
        f"and pass --offset-s <value> - date/clock are not fabricated")


def write_compact(contract_path: Path, target: Path) -> tuple[list[str], list[dict]]:
    with contract_path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        rows = list(reader)
    payload = [{"t_s": row["t_s"], "v_V": row["v_V"], "i_mA": row["i_mA"]} for row in rows]
    tmp = target.with_suffix(target.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=COMPACT_FIELDS)
        writer.writeheader()
        writer.writerows(payload)
    tmp.replace(target)
    return COMPACT_FIELDS, payload


def points_per_poll(times: list[float], poll_s: float) -> dict:
    """Points of the archive inside each poll window; the gate wants >= 100 for every window.

    Only fully covered windows count: the trailing partial poll (a run never ends on a poll
    boundary) would otherwise show near-zero points and look like a resolution failure.
    """
    if len(times) < 2:
        return {"windows": 0, "min": None, "median": None, "max": None, "expected": poll_s}
    grid = statistics.median([b - a for a, b in zip(times, times[1:])])
    limit = times[-1] + 0.5 * grid
    base = times[0]
    windows = 0
    while base + (windows + 1) * poll_s <= limit:
        windows += 1
    if windows < 1:
        return {"windows": 0, "min": None, "median": None, "max": None, "expected": poll_s}
    edges = [bisect_left(times, base + index * poll_s) for index in range(windows + 1)]
    counts = [edges[index + 1] - edges[index] for index in range(windows)]
    return {
        "windows": windows,
        "min": min(counts),
        "median": statistics.median(counts),
        "max": max(counts),
        "expected": poll_s,
    }


def wake_evidence(times: list[float], currents: list[float]) -> dict:
    """Runs above the sleep baseline: how many archive points does one wake hold?"""
    n = len(currents)
    if n == 0:
        return {"count": 0, "points": [], "threshold_mA": None, "baseline_mA": None}
    low = sorted(currents)[:max(1, int(0.10 * n))]
    baseline = statistics.median(low)
    spread = 1.4826 * statistics.median([abs(value - baseline) for value in low])
    threshold = baseline + max(0.02, 5.0 * spread)
    runs: list[tuple[int, int]] = []
    start: int | None = None
    for index, value in enumerate(currents):
        if value > threshold:
            if start is None:
                start = index
        elif start is not None:
            runs.append((start, index - 1))
            start = None
    if start is not None:
        runs.append((start, n - 1))
    points = [end - first + 1 for first, end in runs]
    return {
        "count": len(runs),
        "points": points,
        "median_points": statistics.median(points) if points else None,
        "min_points": min(points) if points else None,
        "peak_mA": max((max(currents[first:end + 1]) for first, end in runs), default=None),
        "threshold_mA": round(threshold, 6),
        "baseline_mA": round(baseline, 6),
    }


def zoh_check(session: Path, rows: list[dict], warmup_s: float, window_s: float | None,
              grid_s: float) -> dict:
    """Sample of grid points must equal the holding bucket -- proves zero-order hold, no fill-in."""
    archive = network_time.archive_rows(session)
    base_row = next(row for row in archive if row["elapsed"] - archive[0]["elapsed"] >= warmup_s)
    base = base_row["elapsed"]
    kept = [row for row in archive if row["elapsed"] >= base]
    if window_s is not None:
        kept = [row for row in kept if row["elapsed"] - base <= window_s]
    elapsed = [row["elapsed"] for row in kept]
    step = max(1, len(rows) // ZOH_SAMPLES)
    checked = 0
    bad: list[str] = []
    for index in range(0, len(rows), step):
        t_s = float(rows[index]["t_s"])
        bucket = kept[max(0, bisect_right(elapsed, base + t_s + 1e-9) - 1)]
        expected = (round(bucket["v"], 4), round(bucket["i"], 3))
        actual = (float(rows[index]["v_V"]), float(rows[index]["i_mA"]))
        checked += 1
        if actual != expected:
            bad.append(f"t_s={t_s}: {actual} != bucket {expected}")
    return {"grid_s": round(grid_s, 6) if grid_s else None, "checked": checked,
            "mismatch": len(bad), "examples": bad[:3]}


def measure_rate(times: list[float]) -> float | None:
    span = times[-1] - times[0]
    return (len(times) - 1) / span if span > 0 else None


def source_rate(session: Path) -> float | None:
    """Native bucket rate of the session archive (Hz), from its own elapsed_s spacing.

    A session captured with `--archive-hz 100` already stores 10 ms buckets, so there is
    nothing to upsample: build() passes those rows through instead of inventing a grid.
    """
    rows = network_time.archive_rows(session)
    times = [row["elapsed"] for row in rows]
    steps = [b - a for a, b in zip(times, times[1:]) if b > a]
    if not steps:
        return None
    step = statistics.median(steps)
    return 1.0 / step if step > 0 else None


def build(session: Path, *, hz: float = DEFAULT_HZ, outdir: Path | None = None,
          warmup_s: float = 0.0, window_s: float | None = None,
          offset_s: float | None = None, poll_s: float | None = None,
          contract_path: Path | None = None) -> dict:
    session = Path(session)
    if not session.is_dir():
        raise ArchiveError(f"no such session directory: {session}")
    if hz <= 0:
        raise ArchiveError(f"--hz {hz:g} is not positive")
    meta = session_meta(session)
    anchor, anchor_source = anchor_offset(session, meta, offset_s)
    native_hz = source_rate(session)
    same_rate = (native_hz is not None
                 and abs(native_hz - hz) <= 0.01 * max(native_hz, hz))
    passthrough = same_rate
    grid_s = None if passthrough else 1.0 / hz
    outdir = Path(outdir) if outdir is not None else session
    outdir.mkdir(parents=True, exist_ok=True)

    table = outdir / f"{exp_name(session, meta)}_{session_stamp(session, meta)}_samples.csv"
    table_info = network_time.samples_table(session, table, anchor, warmup_s=warmup_s,
                                            window_s=window_s, grid_s=grid_s)
    _, rows = write_compact(table, outdir / f"samples-{hz:g}hz.csv")
    times = [float(row["t_s"]) for row in rows]
    currents = [float(row["i_mA"]) for row in rows]
    rate = measure_rate(times)

    resolved_poll: float | None = poll_s
    poll_source = "cli --poll-s" if poll_s is not None else None
    stored = phase_meta.load_json(session / "meta.json") or {}
    stored_phase = stored.get("phase")
    if resolved_poll is None and isinstance(stored_phase, dict):
        try:
            resolved_poll = float(stored_phase.get("poll_s"))
            poll_source = "session meta.json phase.poll_s"
        except (TypeError, ValueError):
            resolved_poll = None
    if resolved_poll is None:
        resolved_poll, poll_source = phase_meta.resolve_poll_s(session, None, contract_path)

    span = times[-1] - times[0]
    per_poll = points_per_poll(times, resolved_poll) if times else {"windows": 0}
    wakes = wake_evidence(times, currents)
    zoh = zoh_check(session, rows, warmup_s, window_s, grid_s)
    if passthrough:
        native_ms = 1000.0 / native_hz
        note = (f"source archive already runs at {native_hz:.2f} Hz = {hz:g} Hz target: the native "
                f"buckets are copied as-is, no synthetic grid and no zero-order-hold "
                f"upsampling; one row is the meter's own {native_ms:.0f} ms bucket")
    elif native_hz is not None and native_hz > hz:
        native_ms = 1000.0 / native_hz
        note = (f"{grid_s * 1000:.0f} ms grid decimated from {native_ms:.0f} ms meter buckets "
                f"(latest bucket held per slot): the grid rate is {hz:g} Hz, the source "
                f"information stays {native_ms:.0f} ms wide -- no upsampling involved")
    else:
        source_ms = 1000.0 / native_hz if native_hz else 100.0
        note = (f"{grid_s * 1000:.0f} ms grid built by zero-order hold on {source_ms:.0f} ms meter "
                f"buckets: the grid rate is {hz:g} Hz but the underlying information stays "
                f"{source_ms:.0f} ms wide")

    checks = {
        "rate": {
            "measured_hz": round(rate, 4) if rate else None,
            "target_hz": TARGET_HZ,
            "ok": bool(rate and rate >= TARGET_HZ * 0.99),
        },
        "points_per_poll": {
            **{key: value for key, value in per_poll.items() if key != "expected"},
            "expected_min": POINTS_PER_POLL_MIN,
            "ok": None if per_poll.get("min") is None else per_poll["min"] >= POINTS_PER_POLL_MIN,
        },
        "points_per_wake": {
            "wakes": wakes["count"],
            "median_points": wakes.get("median_points"),
            "min_points": wakes.get("min_points"),
            "expected_min": POINTS_PER_WAKE_MIN,
            "ok": None if not wakes["count"] else wakes["min_points"] >= POINTS_PER_WAKE_MIN,
        },
        "zero_order_hold": {"checked": zoh["checked"], "mismatch": zoh["mismatch"],
                            "ok": zoh["mismatch"] == 0},
    }
    verdict = all(value["ok"] for value in checks.values() if value["ok"] is not None)
    result = {
        "session": str(session),
        "session_id": session.name,
        "exp": exp_name(session, meta),
        "archive": str(outdir / f"samples-{hz:g}hz.csv"),
        "contract_table": str(table),
        "hz": hz,
        "grid_s": round(grid_s, 6) if grid_s else None,
        "native_hz": round(native_hz, 4) if native_hz else None,
        "passthrough": passthrough,
        "rows": len(rows),
        "expected_rows": len(rows) if grid_s is None else int(span / grid_s + 1e-9) + 1,
        "span_s": round(span, 3),
        "native_buckets": table_info.get("native_buckets"),
        "max_hold_s": table_info.get("max_hold_s"),
        "poll_s": resolved_poll,
        "poll_source": poll_source,
        "anchor": {"offset_s": round(anchor, 6), "source": anchor_source},
        "wake": wakes,
        "zoh_check": zoh,
        "checks": checks,
        "verdict": "PASS" if verdict else "FAIL",
        "note": note,
    }
    sidecar = outdir / f"archive-{hz:g}hz.json"
    sidecar.write_text(json.dumps(result, indent=1, ensure_ascii=False), encoding="utf-8")
    return result


def format_report(result: dict) -> list[str]:
    checks = result["checks"]
    rate = checks["rate"]
    per_poll = checks["points_per_poll"]
    per_wake = checks["points_per_wake"]
    lines = [
        f"archive   : {result['archive']}",
        f"contract  : {result['contract_table']}",
        f"grid      : {result['hz']:g} Hz "
        + (f"({result['grid_s']:.4f} s)" if result["grid_s"] else "native (pass-through)")
        + f" -> {result['rows']} rows (expected {result['expected_rows']}) span "
        f"{result['span_s']:.3f} s from {result['native_buckets']} meter buckets "
        f"(native {result['native_hz']} Hz), max_hold {result['max_hold_s']} s",
        f"rate      : measured {rate['measured_hz']} Hz vs {rate['target_hz']:g} Hz -> "
        f"{'PASS' if rate['ok'] else 'FAIL'}",
        f"poll      : {result['poll_s']:g} s ({result['poll_source']}) -> "
        + (f"{per_poll['windows']} windows, points per poll min {per_poll['min']} / median "
           f"{per_poll['median']} / max {per_poll['max']} (gate >= {per_poll['expected_min']}) -> "
           f"{'PASS' if per_poll['ok'] else 'FAIL'}" if per_poll["ok"] is not None else
           "window shorter than one poll (no points-per-poll verdict)"),
        f"wake      : {per_wake['wakes']} wake runs above baseline "
        f"{result['wake']['baseline_mA']} + threshold {result['wake']['threshold_mA']} mA -> "
        + (f"points per wake min {per_wake['min_points']} / median {per_wake['median_points']} "
           f"(gate >= {per_wake['expected_min']}) -> {'PASS' if per_wake['ok'] else 'FAIL'}"
           if per_wake["wakes"] else
           f"no wake above the threshold: the >= {per_wake['expected_min']} points/wake gate is "
           f"not applicable to this cell"),
        f"zoh       : {result['zoh_check']['checked']} sampled grid points vs their holding "
        f"bucket -> {result['zoh_check']['mismatch']} mismatch",
        f"anchor    : offset {result['anchor']['offset_s']:+.6f} s ({result['anchor']['source']})",
        f"note      : {result['note']}",
        f"verdict   : {result['verdict']}",
    ]
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--session", type=Path, required=True, help="power-bench session directory")
    parser.add_argument("--hz", type=float, default=DEFAULT_HZ, help="archive rate (100)")
    parser.add_argument("--outdir", type=Path, default=None,
                        help="where the archive + contract table go (default: the session dir)")
    parser.add_argument("--warmup", type=float, default=0.0,
                        help="drop this many leading seconds (contract tables: 60)")
    parser.add_argument("--window", type=float, default=None,
                        help="keep at most this many seconds after the warmup (contract: 1800)")
    parser.add_argument("--offset-s", type=float, default=None,
                        help="NTP offset in seconds (network - local); omit it to use a stored anchor")
    parser.add_argument("--poll-s", type=float, default=None,
                        help="poll period; default: session phase.poll_s, else experiment.yaml")
    parser.add_argument("--contract", type=Path, default=None, help="experiment.yaml")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    args = parser.parse_args(argv)

    try:
        result = build(args.session, hz=args.hz, outdir=args.outdir, warmup_s=args.warmup,
                       window_s=args.window, offset_s=args.offset_s, poll_s=args.poll_s,
                       contract_path=args.contract)
    except (ArchiveError, phase_meta.PhaseError) as exc:
        print(f"FAIL archive: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(result, indent=1, ensure_ascii=False))
    else:
        for line in format_report(result):
            print(line)
    return 0 if result["verdict"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
