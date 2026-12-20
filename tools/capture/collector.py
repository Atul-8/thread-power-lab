#!/usr/bin/env python3
"""UDP collector for the Thread power-lab experiment."""

from __future__ import annotations

import argparse
import csv
import json
import socket
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
FIELDS = ["received_at", "exp", "seq", "temp", "hum", "press", "src"]


def load_contract() -> dict:
    with (ROOT / "experiment.yaml").open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


class ExperimentLog:
    def __init__(self, exp: str, outdir: Path) -> None:
        self.exp = exp
        self.path = outdir / f"{exp}.csv"
        self.new_file = not self.path.exists()
        self.file = self.path.open("a", encoding="utf-8", newline="")
        self.writer = csv.DictWriter(self.file, fieldnames=FIELDS)
        if self.new_file:
            self.writer.writeheader()
        self.seqs: set[int] = set()
        self.reports = 0
        self.packets = 0
        self.malformed = 0

    def add(self, seq: int, row: dict) -> None:
        self.seqs.add(seq)
        self.reports += 1
        self.writer.writerow(row)
        self.file.flush()

    def close(self) -> dict:
        self.file.close()
        expected = (max(self.seqs) + 1) if self.seqs else 0
        lost = expected - len(self.seqs)
        return {
            "exp": self.exp,
            "packets": self.packets,
            "reports": self.reports,
            "expected_by_seq": expected,
            "lost": lost,
            "loss_pct": round(100.0 * lost / expected, 2) if expected else 0.0,
            "malformed": self.malformed,
        }


def main(argv: list[str] | None = None) -> int:
    contract = load_contract()
    report = contract["report"]
    timing = contract["timing"]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=int(report["collector_port"]))
    parser.add_argument("--outdir", type=Path, default=ROOT / "results")
    parser.add_argument("--duration", type=float, default=0.0, help="stop after N seconds (0 = forever)")
    args = parser.parse_args(argv)

    args.outdir.mkdir(parents=True, exist_ok=True)
    known = {str(spec["name"]) for spec in contract["variants"].values()}
    logs: dict[str, ExperimentLog] = {}

    sock = socket.socket(socket.AF_INET6, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
    sock.bind(("::", args.port))
    sock.settimeout(0.5)
    print(f"listening on [::]:{args.port}, window {timing['window_s']} s, interval {timing['report_s']} s")

    started = time.monotonic()
    try:
        while True:
            if args.duration and time.monotonic() - started >= args.duration:
                break
            try:
                data, addr = sock.recvfrom(2048)
            except socket.timeout:
                continue
            now = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
            text = data.decode("utf-8", errors="replace")
            for line in text.splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    payload = json.loads(line)
                    exp = str(payload["exp"])
                    seq = int(payload["seq"])
                except (ValueError, KeyError, TypeError):
                    print(f"malformed from {addr[0]}: {line[:120]}")
                    continue
                if exp not in known:
                    print(f"unknown experiment {exp!r} from {addr[0]}")
                    continue
                log = logs.get(exp)
                if log is None:
                    log = ExperimentLog(exp, args.outdir)
                    logs[exp] = log
                log.packets += 1
                row = {
                    "received_at": now,
                    "exp": exp,
                    "seq": seq,
                    "temp": payload.get("temp", ""),
                    "hum": payload.get("hum", ""),
                    "press": payload.get("press", ""),
                    "src": addr[0],
                }
                log.add(seq, row)
                print(f"{exp} seq={seq} temp={row['temp']} hum={row['hum']} press={row['press']} from {addr[0]}")
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        sock.close()
        summaries = []
        for log in logs.values():
            summary = log.close()
            summaries.append(summary)
            print(
                f"{summary['exp']}: packets={summary['packets']} reports={summary['reports']} "
                f"lost={summary['lost']} ({summary['loss_pct']}%)"
            )
        if summaries:
            target = args.outdir / "receive_stats.json"
            target.write_text(json.dumps(summaries, indent=2), encoding="utf-8")
            print(f"wrote {target}")
    return 0


if __name__ == "__main__":
    sys.exit(main())