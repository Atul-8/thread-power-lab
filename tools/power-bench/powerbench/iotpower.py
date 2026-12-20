"""IoT Power CC acquisition adapter (vendored host under vendor/iotpower_cc_host).

Archive rate: the vendored aggregator buckets the 10 kHz stream; the default is 1000
samples per row (10 Hz) and ``archive_hz`` asks the host for the matching integer
divisor (100 => 10 ms buckets, a real 100 Hz archive).  The rate written to
meta.json / experiment.json is measured back from the archived rows, so a session that
ignored the request cannot claim the faster rate.  Currents keep 9 decimals from the
raw samples; absolute accuracy still depends on the meter calibration.
"""

from __future__ import annotations

import csv
import json
import os
import statistics
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from .metrics import Metrics
from .store import append_summary

VENDOR_DIR = Path(__file__).resolve().parents[1] / "vendor" / "iotpower_cc_host"
HOST_COMMIT = "420326742e6de1dcbd72e2bbe3d7bb7c44568cca"
HOST_NAME = "iotpower_cc_host"
SAMPLE_RATE_HZ = 10_000.0
ARCHIVE_HZ = 10.0

SECONDS_COLUMNS = (
    "time,elapsed_s,v_avg,v_min,v_max,i_avg,i_min,i_max,p_avg,p_max,energy_mwh,total_mwh,samples"
)


def bucket_samples_for(archive_hz: float) -> int:
    """Raw 10 kHz samples per archived row for an archive rate."""
    if archive_hz <= 0:
        raise ValueError(f"archive_hz {archive_hz:g} is not positive")
    samples = int(SAMPLE_RATE_HZ / archive_hz)
    if samples < 1:
        raise ValueError(f"archive_hz {archive_hz:g} is above the {SAMPLE_RATE_HZ:g} Hz sample rate")
    return samples


def host_available() -> bool:
    return (VENDOR_DIR / "src" / "presentation" / "cli.py").is_file()


def list_devices() -> str:
    proc = subprocess.run(
        [sys.executable, "-m", "src.presentation.cli", "--list"],
        cwd=VENDOR_DIR,
        capture_output=True,
        text=True,
        timeout=60,
    )
    return (proc.stdout or proc.stderr).strip()


def _session_dirs(root: Path) -> set[Path]:
    if not root.is_dir():
        return set()
    return {path for path in root.iterdir() if path.is_dir() and (path / "meta.json").is_file()}


def run_monitor(session_root: Path, name: str, seconds: float,
                archive_hz: float = ARCHIVE_HZ) -> Path:
    if not host_available():
        raise RuntimeError(f"vendored IoT Power host missing under {VENDOR_DIR}")
    session_root = Path(session_root).resolve()
    session_root.mkdir(parents=True, exist_ok=True)
    before = _session_dirs(session_root)
    per_bucket = bucket_samples_for(archive_hz)
    cmd = [
        sys.executable,
        "-m",
        "src.presentation.cli",
        "--monitor",
        "--seconds",
        f"{seconds:.0f}",
        "--session-dir",
        str(session_root),
        "--name",
        name,
    ]
    env = dict(os.environ)
    env["IOTPOWER_BUCKET_SAMPLES"] = str(per_bucket)
    print(f"IoT Power CC: {name}, {seconds:.0f} s, {archive_hz:g} Hz archive "
          f"({per_bucket} samples/bucket), session root {session_root}")
    proc = subprocess.run(cmd, cwd=VENDOR_DIR, env=env)
    after = _session_dirs(session_root)
    new = sorted(after - before, key=lambda p: p.stat().st_mtime)
    if not new:
        if proc.returncode != 0:
            raise RuntimeError(f"IoT Power monitor exited with {proc.returncode}")
        new = sorted(after, key=lambda p: p.stat().st_mtime)
    if not new:
        raise RuntimeError("no session directory produced by IoT Power monitor")
    return new[-1]


def _read_seconds(run_dir: Path) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for path in sorted(run_dir.glob("samples-*.csv")):
        with path.open("r", encoding="utf-8", newline="") as handle:
            for row in csv.DictReader(handle):
                rows.append(row)
    if not rows:
        raise RuntimeError(f"{run_dir}: no samples-*.csv rows")
    return rows


def _f(row: dict[str, str], key: str) -> float:
    try:
        return float(row[key])
    except (KeyError, TypeError, ValueError):
        return float("nan")


def archive_profile(rows: list[dict[str, str]]) -> tuple[float, int]:
    """(archive_hz, samples_per_bucket) measured back from the archived rows.

    Old sessions live at 10 Hz while sleepy cells run at 100 Hz, and one session can
    contain an irregular step across a frame gap, so the rate is derived from the data:
    the median `samples` count, else the median `elapsed_s` interval (samples are raw
    10 kHz counts, so seconds = samples / SAMPLE_RATE_HZ for every bucket size).
    """
    counts = [round(value) for value in (_f(row, "samples") for row in rows) if value > 0]
    if counts:
        per_bucket = int(statistics.median(counts))
        if per_bucket > 0:
            return SAMPLE_RATE_HZ / per_bucket, per_bucket
    times = [_f(row, "elapsed_s") for row in rows]
    steps = [b - a for a, b in zip(times, times[1:]) if b > a]
    if steps:
        step = statistics.median(steps)
        if step > 0:
            per_bucket = max(1, int(round(step * SAMPLE_RATE_HZ)))
            return 1.0 / step, per_bucket
    return ARCHIVE_HZ, bucket_samples_for(ARCHIVE_HZ)


def _window_rows(run_dir: Path, warmup_s: float, window_s: float) -> tuple[list[dict[str, str]], dict[str, float]]:
    rows = _read_seconds(run_dir)
    start = warmup_s
    end = warmup_s + window_s
    selected = [row for row in rows if _f(row, "elapsed_s") > start and _f(row, "elapsed_s") <= end]
    if not selected:
        selected = rows[-1:]
    return selected, {
        "rows_total": float(len(rows)),
        "rows_window": float(len(selected)),
        "elapsed_first_s": _f(rows[0], "elapsed_s"),
        "elapsed_last_s": _f(rows[-1], "elapsed_s"),
        "window_start_s": start,
        "window_end_s": end,
    }


def session_metrics(
    run_dir: Path,
    *,
    interval_s: float,
    battery_mAh: float,
    warmup_s: float,
    window_s: float,
    board_floor_mA: float,
) -> tuple[Metrics, dict[str, float]]:
    selected, stats = _window_rows(run_dir, warmup_s, window_s)
    samples = sum(max(0.0, _f(row, "samples")) for row in selected) or float(len(selected))
    current = sum(_f(row, "i_avg") * max(0.0, _f(row, "samples")) for row in selected) / samples
    voltage = sum(_f(row, "v_avg") * max(0.0, _f(row, "samples")) for row in selected) / samples
    peak = max(_f(row, "i_max") for row in selected)
    energy = sum(_f(row, "energy_mwh") for row in selected)
    measured_s = max(0.0, _f(selected[-1], "elapsed_s") - _f(selected[0], "elapsed_s"))
    if measured_s <= 0:
        measured_s = window_s
    avg_mA = current * 1000.0
    metrics = Metrics(
        avg_mA=avg_mA,
        peak_mA=peak * 1000.0,
        window_s=measured_s,
        voltage_v=voltage,
        interval_s=interval_s,
        board_floor_mA=board_floor_mA,
        energy_mWh=energy,
        uah_per_report=avg_mA * (interval_s / 3600.0) * 1000.0,
        net_mA=avg_mA - board_floor_mA,
        days_1600mah=(battery_mAh / avg_mA) / 24.0 if avg_mA > 0 else float("nan"),
        battery_mAh=battery_mAh,
    )
    stats["samples"] = samples
    return metrics, stats


def _repo_commit(root: Path) -> str:
    try:
        return subprocess.run(
            ["git", "-C", str(root), "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        ).stdout.strip() or "unknown"
    except OSError:
        return "unknown"


def _contract_schema(repo_root: Path) -> int:
    import yaml

    data = yaml.safe_load((repo_root / "experiment.yaml").read_text(encoding="utf-8"))
    return int(data.get("schema_version", 0))


def write_experiment_block(
    run_dir: Path,
    *,
    exp_name: str,
    variant: str,
    round_index: int,
    warmup_s: float,
    window_s: float,
    contract_path: Path,
    contract_schema: int,
    repo_root: Path,
    idf_version: str,
    firmware_variant: str,
    archive_hz: float = ARCHIVE_HZ,
    samples_per_bucket: int = int(SAMPLE_RATE_HZ / ARCHIVE_HZ),
) -> dict:
    meta_path = run_dir / "meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    block = {
        "name": exp_name,
        "variant": variant,
        "round": round_index,
        "meter": "iotpower_cc",
        "archive_hz": round(float(archive_hz), 6),
        "samples_per_bucket": int(samples_per_bucket),
        "archive_grid_s": round(int(samples_per_bucket) / SAMPLE_RATE_HZ, 6),
        "sampling_hz": SAMPLE_RATE_HZ,
        "host": {"name": HOST_NAME, "commit": HOST_COMMIT},
        "contract": {
            "path": contract_path.name,
            "schema_version": contract_schema,
            "repo_commit": _repo_commit(repo_root),
        },
        "firmware": {"variant": firmware_variant, "idf_version": idf_version},
        "window": {"warmup_s": warmup_s, "measurement_s": window_s},
        "captured_at": datetime.fromtimestamp(meta["started_at"], timezone.utc).isoformat(timespec="seconds"),
        "ended_at": datetime.fromtimestamp(meta["ended_at"], timezone.utc).isoformat(timespec="seconds"),
    }
    meta["experiment"] = block
    tmp = meta_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(meta, indent=1, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, meta_path)
    (run_dir / "experiment.json").write_text(json.dumps(block, indent=2, ensure_ascii=False), encoding="utf-8")
    return meta


def write_canonical(run_dir: Path) -> Path:
    rows = _read_seconds(run_dir)
    target = run_dir / "samples.csv"
    with target.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["time_s", "voltage_v", "current_a"])
        for row in rows:
            writer.writerow([row["elapsed_s"], row["v_avg"], row["i_avg"]])
    return target


def idle_active(
    rows: list[dict[str, str]],
    threshold_a: float | None = None,
    samples_per_bucket: int | None = None,
) -> dict[str, float]:
    """Split the window into idle/active; the weights are raw 10 kHz sample counts.

    `samples` is the number of raw samples behind each row (1000 at 10 Hz, 100 at
    100 Hz), so seconds = weighted samples / SAMPLE_RATE_HZ for either bucket size.
    A row missing the column falls back to the session's actual bucket size (derived
    from the archive when not given) -- the old fallback counted it as one sample,
    which made a 100 Hz archive look ten times shorter than a 10 Hz one.
    """
    currents = [_f(row, "i_avg") for row in rows]
    if not currents:
        return {}
    if samples_per_bucket is None:
        _, samples_per_bucket = archive_profile(rows)
    per_bucket = max(1, int(samples_per_bucket))

    def samples_of(row: dict[str, str]) -> float:
        value = _f(row, "samples")
        return value if value > 0 else float(per_bucket)

    if threshold_a is None:
        ordered = sorted(currents)
        p10 = ordered[max(0, int(len(ordered) * 0.1) - 1)]
        p50 = statistics.median(ordered)
        top = max(ordered)
        span = top - p10
        steady = span <= max(1e-12, 0.05 * abs(top)) or (p50 - p10) <= 0.2 * max(p50, 1e-12)
        threshold_a = max(min(p10, p50) * 0.5, 1e-9) if steady else p10 + span * 0.5

    idle = [(row, _f(row, "i_avg")) for row in rows if _f(row, "i_avg") < threshold_a]
    active = [(row, _f(row, "i_avg")) for row in rows if _f(row, "i_avg") >= threshold_a]

    def weighted_mean(pairs: list[tuple[dict[str, str], float]]) -> tuple[float, float, float]:
        if not pairs:
            return 0.0, 0.0, 0.0
        weight = sum(samples_of(row) for row, _ in pairs)
        current = sum(value * samples_of(row) for row, value in pairs) / weight
        power = sum(_f(row, "p_avg") * samples_of(row) for row, _ in pairs) / weight
        energy = sum(_f(row, "energy_mwh") for row, _ in pairs)
        return current, power, energy

    idle_current, idle_power, idle_energy = weighted_mean(idle)
    active_current, active_power, active_energy = weighted_mean(active)
    total_samples = sum(samples_of(row) for row in rows)
    idle_samples = sum(samples_of(row) for row, _ in idle)
    active_samples = total_samples - idle_samples
    return {
        "threshold_mA": threshold_a * 1000.0,
        "idle_avg_mA": idle_current * 1000.0,
        "active_avg_mA": active_current * 1000.0,
        "idle_power_mW": idle_power * 1000.0,
        "active_power_mW": active_power * 1000.0,
        "idle_energy_mWh": idle_energy,
        "active_energy_mWh": active_energy,
        "idle_seconds": idle_samples / SAMPLE_RATE_HZ,
        "active_seconds": active_samples / SAMPLE_RATE_HZ,
        "duty_pct": 100.0 * active_samples / total_samples if total_samples else 0.0,
        "samples_per_bucket": per_bucket,
        "archive_hz": SAMPLE_RATE_HZ / per_bucket,
    }


def _append_idle_active_csv(outdir: Path, row: dict[str, str]) -> Path:
    path = outdir / "idle_active.csv"
    fields = [
        "session", "name", "variant", "round", "threshold_mA", "idle_avg_mA", "active_avg_mA",
        "idle_power_mW", "active_power_mW", "idle_energy_mWh", "active_energy_mWh",
        "idle_seconds", "active_seconds", "duty_pct", "window_start_s", "window_end_s",
        "archive_hz", "samples_per_bucket", "sampling_hz", "captured_at",
    ]
    new = not path.exists()
    with path.open("a", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        if new:
            writer.writeheader()
        writer.writerow(row)
    return path


def process_session(
    run_dir: Path,
    spec,
    outdir: Path,
    *,
    round_index: int,
    warmup_s: float,
    window_s: float,
    board_floor_mA: float,
    idf_version: str = "unknown",
    archive_hz: float | None = None,
) -> Metrics:
    repo_root = Path(__file__).resolve().parents[3]
    rows = _read_seconds(run_dir)
    measured_hz, per_bucket = archive_profile(rows)
    if archive_hz is not None and abs(measured_hz - archive_hz) > 0.01 * max(archive_hz, 1e-9):
        print(f"warning: requested {archive_hz:g} Hz archive but {run_dir.name} archives "
              f"{measured_hz:g} Hz ({per_bucket} samples/bucket)", file=sys.stderr)
    meta = write_experiment_block(
        run_dir,
        exp_name=spec.name,
        variant=spec.variant,
        round_index=round_index,
        warmup_s=warmup_s,
        window_s=window_s,
        contract_path=repo_root / "experiment.yaml",
        contract_schema=_contract_schema(repo_root),
        repo_root=repo_root,
        idf_version=idf_version,
        firmware_variant=spec.variant,
        archive_hz=measured_hz,
        samples_per_bucket=per_bucket,
    )
    write_canonical(run_dir)
    metrics, stats = session_metrics(
        run_dir,
        interval_s=spec.interval_s,
        battery_mAh=spec.battery_mAh,
        warmup_s=warmup_s,
        window_s=window_s,
        board_floor_mA=board_floor_mA,
    )
    selected, _ = _window_rows(run_dir, warmup_s, window_s)
    split = idle_active(selected, samples_per_bucket=per_bucket)
    (run_dir / "idle_active.json").write_text(
        json.dumps({"metrics": metrics.__dict__, "split": split, "stats": stats}, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    captured = meta.get("experiment", {}).get("captured_at", "")
    _append_idle_active_csv(
        outdir,
        {
            "session": run_dir.name,
            "name": spec.name,
            "variant": spec.variant,
            "round": str(round_index),
            "threshold_mA": f"{split.get('threshold_mA', 0.0):.6f}",
            "idle_avg_mA": f"{split.get('idle_avg_mA', 0.0):.6f}",
            "active_avg_mA": f"{split.get('active_avg_mA', 0.0):.6f}",
            "idle_power_mW": f"{split.get('idle_power_mW', 0.0):.6f}",
            "active_power_mW": f"{split.get('active_power_mW', 0.0):.6f}",
            "idle_energy_mWh": f"{split.get('idle_energy_mWh', 0.0):.9f}",
            "active_energy_mWh": f"{split.get('active_energy_mWh', 0.0):.9f}",
            "idle_seconds": f"{split.get('idle_seconds', 0.0):.3f}",
            "active_seconds": f"{split.get('active_seconds', 0.0):.3f}",
            "duty_pct": f"{split.get('duty_pct', 0.0):.3f}",
            "window_start_s": f"{stats['window_start_s']:.3f}",
            "window_end_s": f"{stats['window_end_s']:.3f}",
            "archive_hz": f"{measured_hz:g}",
            "samples_per_bucket": str(per_bucket),
            "sampling_hz": f"{SAMPLE_RATE_HZ:.0f}",
            "captured_at": captured,
        },
    )
    note = (
        f"iotpower_cc session={run_dir.name} round={round_index} "
        f"window={warmup_s:.0f}-{warmup_s + window_s:.0f}s "
        f"host={HOST_COMMIT[:7]} idf={idf_version} "
        f"rows={stats['rows_window']:.0f}/{stats['rows_total']:.0f} "
        f"archive={measured_hz:g}Hz/{per_bucket}samples "
        f"idle={split.get('idle_avg_mA', 0.0):.3f}mA "
        f"active={split.get('active_avg_mA', 0.0):.3f}mA "
        f"duty={split.get('duty_pct', 0.0):.1f}%"
    )
    append_summary(outdir, spec.variant, metrics, notes=note, reports="", received="")
    return metrics


def capture(
    spec,
    outdir: Path,
    *,
    round_index: int = 1,
    warmup_s: float | None = None,
    window_s: float | None = None,
    seconds: float | None = None,
    idf_version: str = "unknown",
    board_floor_mA: float = 0.0,
    archive_hz: float = ARCHIVE_HZ,
) -> tuple[Metrics, Path]:
    warmup = spec.warmup_s if warmup_s is None else warmup_s
    window = spec.window_s if window_s is None else window_s
    total = seconds if seconds is not None else warmup + window
    sessions = Path(outdir).resolve() / "sessions"
    run_dir = run_monitor(sessions, f"{spec.variant}-r{round_index}", total, archive_hz)
    metrics = process_session(
        run_dir,
        spec,
        outdir,
        round_index=round_index,
        warmup_s=warmup,
        window_s=window,
        board_floor_mA=board_floor_mA,
        idf_version=idf_version,
        archive_hz=archive_hz,
    )
    return metrics, run_dir


def import_session(
    run_dir: Path,
    spec,
    outdir: Path,
    *,
    round_index: int = 1,
    warmup_s: float | None = None,
    window_s: float | None = None,
    idf_version: str = "unknown",
    board_floor_mA: float = 0.0,
) -> Metrics:
    warmup = spec.warmup_s if warmup_s is None else warmup_s
    window = spec.window_s if window_s is None else window_s
    return process_session(
        run_dir,
        spec,
        outdir,
        round_index=round_index,
        warmup_s=warmup,
        window_s=window,
        board_floor_mA=board_floor_mA,
        idf_version=idf_version,
    )


def latest_session(session_root: Path) -> Path | None:
    dirs = sorted(_session_dirs(session_root), key=lambda p: p.stat().st_mtime)
    return dirs[-1] if dirs else None