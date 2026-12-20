#!/usr/bin/env python3
"""Run a power capture to completion, resuming the same session after transport crashes.

The vendored IoT Power monitor resumes the last unfinished session when it is started
without --name/--reset, so repeated attempts accumulate into ONE session instead of
restarting the window. Defaults match the experiment contract: 5 V, 60 s warm-up,
1800 s window, 10 Hz archive (the 100 Hz path is currently unstable).

    python tools/bench/run_capture.py esphome-deep-sleep-120s
"""
from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WORK = ROOT / "tools" / "power-bench"


def main(argv: list[str]) -> int:
    if not argv:
        print("usage: run_capture.py <exp> [--archive-hz N] [--attempts N]", file=sys.stderr)
        return 2
    exp = argv[0]
    archive_hz = "10"
    attempts = 20
    if "--archive-hz" in argv:
        archive_hz = argv[argv.index("--archive-hz") + 1]
    if "--attempts" in argv:
        attempts = int(argv[argv.index("--attempts") + 1])

    log_path = ROOT / ".tmp" / f"capture-{exp}.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [sys.executable, "-m", "powerbench.cli", "capture", "--exp", exp, "--ad-hoc",
           "--meter", "iotpower_cc", "--archive-hz", archive_hz, "--warmup", "60", "--window", "1800"]

    with log_path.open("a", encoding="utf-8") as log:
        for attempt in range(1, attempts + 1):
            log.write(f"=== attempt {attempt} {time.strftime('%H:%M:%S')} ===\n")
            log.flush()
            code = subprocess.call(cmd, cwd=str(WORK), stdout=log, stderr=log)
            log.write(f"=== attempt {attempt} rc={code} {time.strftime('%H:%M:%S')} ===\n")
            log.flush()
            if code == 0:
                print(f"capture finished on attempt {attempt}")
                return 0
            time.sleep(3)
    print(f"capture did not finish after {attempts} attempts", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
