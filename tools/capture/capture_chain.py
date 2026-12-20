#!/usr/bin/env python3
"""One power-capture command per cell: default is a single 30 min window.

Mirrors experiment.yaml `timing: warmup 60 / window 1800 / repeats 1` and drives
tools/power-bench (`python -m powerbench.cli capture`), which owns the meter and the session
archive. The archive rate defaults to 100 Hz (10 ms buckets) because this chain exists for
sleep/hibernate cells: gate 1 wants an archive that can resolve a 0.1 s wake instead of
averaging it into one 0.1 s row (pass `--archive-hz 10` for the old bucket view).
After the capture and before the supply gate, tools/capture/phase.py records the poll
phase relation in the session metadata (results/README.md gate 2): the meter sees current only, so
the default is `multi-poll-average` unless the operator passes `--phase-offset`. A round whose
phase block cannot be written is refused (exit 4) -- an S3 sleeping cell without a phase record
would fail `validate_results.py --require-phase` anyway. Each round is then gated by
tools/capture/supply_gate.py: a session whose measured rail voltage disagrees with
`supply.voltage_v` (±0.2 V) is refused, not stored.
The results table is produced afterwards by `tools/capture/network_time.py build --anchor`.

    python tools/capture/capture_chain.py --exp esphome-s2 --notes "MTD poll 10s"
    python tools/capture/capture_chain.py --exp matter-s2 --poll-s 10 --phase-offset 0.35
    python tools/capture/capture_chain.py --exp matter-s2 --rounds 2 --gap 600   # only if asked
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
POWERBENCH = ROOT / "tools" / "power-bench"
SUPPLY_GATE = ROOT / "tools" / "capture" / "supply_gate.py"
PHASE_TOOL = ROOT / "tools" / "capture" / "phase.py"
DEFAULT_OUTDIR = POWERBENCH / "results"


def newest_session(outdir: Path) -> Path | None:
    sessions = outdir / "sessions"
    if not sessions.is_dir():
        return None
    dirs = [path for path in sessions.iterdir() if path.is_dir()]
    return max(dirs, key=lambda path: path.stat().st_mtime) if dirs else None


def _run_tool(command: list[str], log: Path, label: str) -> int:
    completed = subprocess.run(command, capture_output=True, text=True, encoding="utf-8",
                               errors="replace")
    with log.open("a", encoding="utf-8") as handle:
        handle.write(f"=== {label} rc={completed.returncode}\n")
        handle.write((completed.stdout or "") + (completed.stderr or "") + "\n")
    print(((completed.stdout or "") + (completed.stderr or "")).strip(), flush=True)
    return completed.returncode


def run_phase(session: Path, poll_s: float | None, phase_offset: float | None,
              log: Path) -> int:
    command = [sys.executable, str(PHASE_TOOL), "--session", str(session)]
    if poll_s is not None:
        command += ["--poll-s", f"{poll_s:g}"]
    if phase_offset is not None:
        command += ["--phase-offset", f"{phase_offset:g}"]
    return _run_tool(command, log, f"phase {session.name}")


def run_supply_gate(session: Path, log: Path) -> int:
    return _run_tool([sys.executable, str(SUPPLY_GATE), "--session", str(session)], log,
                     f"supply gate {session.name}")


def run_round(exp: str, index: int, warmup_s: float, window_s: float, notes: str,
              meter: str, outdir: Path, log: Path, poll_s: float | None = None,
              phase_offset: float | None = None, archive_hz: float = 100.0) -> int:
    command = [sys.executable, "-m", "powerbench.cli", "--outdir", str(outdir), "capture",
               "--exp", exp, "--meter", meter, "--warmup", f"{warmup_s:g}",
               "--window", f"{window_s:g}", "--round", str(index), "--notes", notes,
               "--archive-hz", f"{archive_hz:g}"]
    print(f"[{datetime.now():%H:%M:%S}] round {index} start ({exp})", flush=True)
    completed = subprocess.run(command, cwd=str(POWERBENCH), capture_output=True, text=True,
                               encoding="utf-8", errors="replace")
    with log.open("a", encoding="utf-8") as handle:
        handle.write(f"=== {exp} round {index} @ {datetime.now():%Y-%m-%d %H:%M:%S} "
                     f"rc={completed.returncode}\n")
        handle.write((completed.stdout or "")[-4000:] + "\n")
        handle.write((completed.stderr or "")[-2000:] + "\n")
    print(f"[{datetime.now():%H:%M:%S}] round {index} rc={completed.returncode}", flush=True)
    if completed.returncode != 0:
        return completed.returncode

    session = newest_session(outdir)
    if session is None:
        print("no session directory found after capture; refusing the round", file=sys.stderr)
        return 3
    phase = run_phase(session, poll_s, phase_offset, log)
    if phase != 0:
        print(f"phase metadata refused {session} (rc={phase}); pass --poll-s (th2 = 10, "
              f"th3 = 60) or --phase-offset; capture is not accepted", file=sys.stderr)
        return 4
    gate = run_supply_gate(session, log)
    if gate != 0:
        print(f"supply gate refused {session} (rc={gate}); capture is not accepted", file=sys.stderr)
    return 0 if gate == 0 else gate


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--exp", required=True, help="power-bench experiment token (experiments.yaml)")
    parser.add_argument("--rounds", type=int, default=1, help="contract: one 30 min window per cell")
    parser.add_argument("--warmup", type=float, default=60.0)
    parser.add_argument("--window", type=float, default=1800.0)
    parser.add_argument("--gap", type=float, default=0.0)
    parser.add_argument("--meter", default="iotpower_cc")
    parser.add_argument("--outdir", type=Path, default=DEFAULT_OUTDIR)
    parser.add_argument("--notes", default="")
    parser.add_argument("--poll-s", type=float, default=None,
                        help="poll period for the phase block (default: experiment.yaml variant)")
    parser.add_argument("--phase-offset", type=float, default=None,
                        help="seconds from a poll boundary to the first sample (=> poll-aligned)")
    parser.add_argument("--archive-hz", type=float, default=100.0,
                        help="iotpower_cc archive rate: 100 = 10 ms buckets (default, sleepy "
                             "cells), 10 = 100 ms bucket view")
    parser.add_argument("--log", type=Path, default=None)
    args = parser.parse_args(argv)

    log = args.log or (ROOT / ".tmp" / f"capture_{args.exp}.log")
    log.parent.mkdir(parents=True, exist_ok=True)
    codes = []
    for index in range(1, args.rounds + 1):
        codes.append(run_round(args.exp, index, args.warmup, args.window, args.notes,
                               args.meter, args.outdir, log, args.poll_s, args.phase_offset,
                               args.archive_hz))
        if codes[-1] != 0:
            print(f"round {index} failed; stopping", file=sys.stderr)
            return 1
        if index < args.rounds and args.gap > 0:
            print(f"[{datetime.now():%H:%M:%S}] gap {args.gap:g}s", flush=True)
            time.sleep(args.gap)
    print(f"[{datetime.now():%H:%M:%S}] done rc={codes}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

