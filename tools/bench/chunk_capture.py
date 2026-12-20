#!/usr/bin/env python3
"""Capture one experiment as N contiguous chunks (each short enough to survive the harness cap).

Every chunk is a separate `powerbench` invocation; the device keeps its own wake cycle, so the
chunks are contiguous in wall time. Chunks are concatenated into one power table with a global
time axis; chunk boundaries are recorded in the manifest for transparency.

    python tools/bench/chunk_capture.py --exp esphome-online --chunk 300 --chunks 6
"""
from __future__ import annotations

import argparse
import csv
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
POWERBENCH = ROOT / "tools" / "power-bench"
SESSIONS = POWERBENCH / "results" / "sessions"
OUT = ROOT / "results"
LOG = ROOT / ".tmp" / "chunk_capture.log"


def log(message: str) -> None:
    line = f"{time.strftime('%H:%M:%S')} {message}"
    print(line, flush=True)
    with LOG.open("a", encoding="utf-8") as handle:
        handle.write(line + "\n")


def newest_session(seen: set[str]) -> Path | None:
    now = {p.name for p in SESSIONS.iterdir() if p.is_dir()}
    new = now - seen
    return SESSIONS / sorted(new)[-1] if new else None


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--exp", required=True)
    parser.add_argument("--chunk", type=int, default=300)
    parser.add_argument("--chunks", type=int, default=6)
    parser.add_argument("--retries", type=int, default=3)
    args = parser.parse_args()

    OUT.joinpath("csv").mkdir(parents=True, exist_ok=True)
    OUT.joinpath("state").mkdir(parents=True, exist_ok=True)
    part = OUT / "csv" / f"{args.exp}.part.csv"
    state_path = OUT / "state" / f"{args.exp}.json"
    state = {"experiment": args.exp, "chunks_done": [], "span_s": 0.0}
    if state_path.is_file():
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            pass
    header: list[str] | None = None
    if part.is_file() and part.stat().st_size > 0:
        with part.open(encoding="utf-8", newline="") as handle:
            header = next(csv.reader(handle), None)

    for index in range(1, args.chunks + 1):
        if index in state["chunks_done"]:
            log(f"[{args.exp}] chunk {index} already done, skipping")
            continue
        session = None
        code = 1
        for attempt in range(1, args.retries + 1):
            seen = {p.name for p in SESSIONS.iterdir() if p.is_dir()}
            log(f"[{args.exp}] chunk {index}/{args.chunks} attempt {attempt}/{args.retries} ({args.chunk} s)")
            code = subprocess.run([sys.executable, "-m", "powerbench.cli", "capture",
                                   "--exp", f"{args.exp}-c{index}a{attempt}", "--ad-hoc",
                                   "--meter", "iotpower_cc", "--archive-hz", "10",
                                   "--seconds", str(args.chunk)],
                                  cwd=str(POWERBENCH), stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL).returncode
            session = newest_session(seen)
            log(f"[{args.exp}] chunk {index} attempt {attempt} rc={code} session={session.name if session else None}")
            if code == 0 and session is not None:
                break
            session = None
        if session is None:
            log(f"[{args.exp}] chunk {index} failed after {args.retries} attempts; resumable, stopping here")
            state_path.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
            return 1

        samples = sorted(session.glob("samples-*.csv"))
        if not samples:
            log(f"[{args.exp}] chunk {index} has no samples")
            return 1
        with samples[0].open(encoding="utf-8", newline="") as handle:
            reader = csv.reader(handle)
            head = next(reader)
            if header is None:
                header = head
            body = [row for row in reader if row]
        offset = state.get("span_s", 0.0)
        elapsed_idx = header.index("elapsed_s")
        last = offset
        for row in body:
            row[elapsed_idx] = f"{float(row[elapsed_idx]) + offset:.2f}"
            last = float(row[elapsed_idx])
        with part.open("a", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            if part.stat().st_size == 0:
                writer.writerow(header)
            writer.writerows(body)
        state["chunks_done"].append(index)
        state["span_s"] = last
        state_path.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
        log(f"[{args.exp}] chunk {index} stored, span={last:.0f}s")

    target = OUT / "csv" / f"{args.exp}.csv"
    part.replace(target)
    log(f"[{args.exp}] finished {len(state['chunks_done'])} chunks, span {state['span_s']:.0f}s -> {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
