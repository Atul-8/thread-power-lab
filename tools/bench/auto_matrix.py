#!/usr/bin/env python3
"""Run the whole ESPHome sleep matrix automatically: flash cell -> capture -> analyse -> next cell.

Each cell is one ESPHome build already sitting in ``_scratch``; the runner flashes it through the
S3 controller (BOOT/RESET), waits for the node to boot, captures with the IoT Power CC, writes the
phase/supply metadata and validates the window. A transport crash only costs one attempt: the
capture is retried up to ``--attempts`` times before the cell is marked failed and the queue moves on.

    python tools/bench/auto_matrix.py            # full queue
    python tools/bench/auto_matrix.py --only esphome-deep-sleep-120s
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRATCH = ROOT.parent / "_scratch"
POWERBENCH = ROOT / "tools" / "power-bench"
SESSIONS = POWERBENCH / "results" / "sessions"
LOG = ROOT / ".tmp" / "auto_matrix.log"
SUMMARY = ROOT / "results" / "matrix-summary.json"

CELLS = [
    ("esphome-deep-sleep-120s", SCRATCH / "esphome-ds"),
    ("esphome-d-mtd160-p1s", SCRATCH / "esphome-d"),
    ("esphome-f-mtd80-p1s", SCRATCH / "esphome-f"),
    ("esphome-g-mtd80-p1s-quiet", SCRATCH / "esphome-g"),
]

FLASH_OFFSETS = (
    ("0x2000", "bootloader/bootloader.bin"),
    ("0x8000", "partition_table/partition-table.bin"),
    ("0x9000", "ota_data_initial.bin"),
    ("0x10000", "app.bin"),
)


def log(message: str) -> None:
    line = f"{time.strftime('%H:%M:%S')} {message}"
    print(line, flush=True)
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as handle:
        handle.write(line + "\n")


def run(cmd: list[str], cwd: Path | None = None, timeout: float | None = None) -> int:
    proc = subprocess.run(cmd, cwd=str(cwd) if cwd else None, timeout=timeout,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return proc.returncode


def flash(cell: str, artifacts: Path) -> bool:
    log(f"[{cell}] enter download mode")
    run([sys.executable, str(ROOT / "tools/s3-reset/serial_cmd.py"), "--port", "COM34", "dl", "1500"])
    time.sleep(3)
    cmd = [sys.executable, "-m", "esptool", "-p", "COM56", "-b", "460800",
           "--before", "no-reset", "--after", "hard-reset", "write-flash",
           "--flash-mode", "dio", "--flash-freq", "80m", "--flash-size", "4MB"]
    for offset, rel in FLASH_OFFSETS:
        target = artifacts / rel
        if not target.is_file():
            log(f"[{cell}] FAIL missing {target}")
            return False
        cmd += [offset, str(target)]
    code = run(cmd)
    log(f"[{cell}] esptool rc={code}")
    if code != 0:
        return False
    run([sys.executable, str(ROOT / "tools/s3-reset/serial_cmd.py"), "--port", "COM34", "rel", "1"])
    run([sys.executable, str(ROOT / "tools/s3-reset/serial_cmd.py"), "--port", "COM34", "reset"])
    time.sleep(10)
    return True


def newest_session() -> Path | None:
    if not SESSIONS.is_dir():
        return None
    dirs = [p for p in SESSIONS.iterdir() if p.is_dir() and (p / "meta.json").is_file()]
    return max(dirs, key=lambda p: p.stat().st_mtime) if dirs else None


def capture(cell: str, attempts: int, archive_hz: int, warmup: float, window: float) -> Path | None:
    for attempt in range(1, attempts + 1):
        log(f"[{cell}] capture attempt {attempt}/{attempts} ({archive_hz} Hz, {warmup:.0f}+{window:.0f} s)")
        started = time.time()
        code = run([sys.executable, "-m", "powerbench.cli", "capture", "--exp", cell, "--ad-hoc",
                    "--meter", "iotpower_cc", "--archive-hz", str(archive_hz),
                    "--warmup", str(int(warmup)), "--window", str(int(window))], cwd=POWERBENCH)
        elapsed = time.time() - started
        session = newest_session()
        log(f"[{cell}] attempt {attempt} rc={code} after {elapsed:.0f}s session={session.name if session else None}")
        if code == 0 and session is not None:
            return session
        if session is not None and elapsed < 200:
            log(f"[{cell}] transport died early; retrying")
        time.sleep(5)
    return None


def analyse(cell: str, session: Path) -> dict:
    for tool, args in (
        ("supply_gate.py", ["--session", str(session)]),
        ("phase.py", ["--session", str(session), "--poll-s", "120"]),
    ):
        run([sys.executable, str(ROOT / "tools/capture" / tool), *args])
    run([sys.executable, str(ROOT / "tools/capture/validate_results.py"),
         "--check-session", str(session), "--sleepy", "--require-supply", "--require-phase",
         "--min-rate-hz", "10"], cwd=ROOT)
    profile = POWERBENCH.parent.parent / ".tmp" / f"profile-{cell}.txt"
    samples = sorted(session.glob("samples-*.csv"))
    if samples:
        with profile.open("w", encoding="utf-8") as handle:
            subprocess.run([sys.executable, str(ROOT / "tools/analysis/poll_profile.py"),
                            str(samples[0]), "--poll-s", "120"], stdout=handle, stderr=handle)
    try:
        meta = json.loads((session / "meta.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        meta = {}
    totals = meta.get("totals") or {}
    return {
        "cell": cell,
        "session": session.name,
        "measured_s": round(totals.get("measured_s", 0.0), 1) if totals else None,
        "avg_mA": round(totals["average_power_w"] / 5.0 * 1000, 3) if totals.get("average_power_w") else None,
        "i_min_mA": round(totals.get("i_min", 0.0) * 1000, 3) if totals else None,
        "i_max_mA": round(totals.get("i_max", 0.0) * 1000, 1) if totals else None,
        "archive_hz": 10,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--attempts", type=int, default=3)
    parser.add_argument("--archive-hz", type=int, default=10)
    parser.add_argument("--only", default=None)
    parser.add_argument("--warmup", type=float, default=60.0)
    parser.add_argument("--window", type=float, default=300.0)
    args = parser.parse_args(argv)

    queue = [item for item in CELLS if args.only in (None, item[0])]
    results: list[dict] = []
    if SUMMARY.is_file():
        try:
            results = json.loads(SUMMARY.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            results = []

    for cell, artifacts in queue:
        log(f"=== {cell} ===")
        if not flash(cell, artifacts):
            results.append({"cell": cell, "session": None, "error": "flash failed"})
            continue
        session = capture(cell, args.attempts, args.archive_hz, args.warmup, args.window)
        if session is None:
            results.append({"cell": cell, "session": None, "error": "capture failed"})
        else:
            results.append(analyse(cell, session))
            log(f"[{cell}] done: {results[-1]}")
        SUMMARY.write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")

    log("queue finished")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
