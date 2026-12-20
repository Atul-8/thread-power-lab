#!/usr/bin/env python3
"""One raw table per run; analysis is computed from that table by this script.

DEPRECATED (2026-12-13): tables written here have no network-time columns.
Use `tools/capture/network_time.py build --anchor` instead (10 Hz, date/clock anchored).
The t_s grid follows the archive's own bucket size: 0.1 s for a 10 Hz session, 0.01 s for
the 100 Hz buckets of a sleepy cell.

Deliverable (the only data file):
    results/<exp>_<YYYYMMDD-HHMM>.csv
        t_s, v_V, i_mA, p_mW        (10 Hz: 1800 s = 18000 rows; 100 Hz keeps 10 ms rows)

Analysis (printed to stdout, no extra files):
    finalize_capture.py analyze results/<file>.csv
        -> summary line + 15 x 120 s groups + idle/active split

Usage:
    finalize_capture.py capture --session <session_dir> --exp th0_L0
    finalize_capture.py analyze --file results/th0_L0_20261211-1239.csv
"""
from __future__ import annotations

import argparse
import csv
import re
import statistics
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
INTERVAL_S = 120.0
BATTERY_MAH = 1600.0
FIELDS = ["t_s", "v_V", "i_mA", "p_mW"]


def run_timestamp(session: Path) -> str:
    match = re.match(r"(\d{8})-(\d{4})\d{2}", session.name)
    if not match:
        raise SystemExit(f"cannot derive timestamp from session name: {session.name}")
    return f"{match.group(1)}-{match.group(2)}"


def read_session(session: Path) -> list[dict]:
    rows: list[dict] = []
    for path in sorted(session.glob("samples-*.csv")):
        with path.open("r", encoding="utf-8", newline="") as handle:
            for raw in csv.DictReader(handle):
                try:
                    rows.append(
                        {
                            "t": float(raw["elapsed_s"]),
                            "v": float(raw["v_avg"]),
                            "i": float(raw["i_avg"]) * 1000.0,
                            "imax": float(raw["i_max"]) * 1000.0,
                            "p": float(raw["p_avg"]) * 1000.0,
                        }
                    )
                except (KeyError, ValueError):
                    continue
    rows.sort(key=lambda r: r["t"])
    return rows


def table_step(rows: list[dict]) -> float:
    """Grid of the source archive: 0.1 s for the old 10 Hz journal, 0.01 s for 100 Hz buckets."""
    steps = [b["t"] - a["t"] for a, b in zip(rows, rows[1:]) if b["t"] > a["t"]]
    step = statistics.median(steps) if steps else 0.1
    return 0.1 if step >= 0.1 else round(step, 3)


def write_table(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    base = rows[0]["t"]
    step = table_step(rows)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        for r in rows:
            writer.writerow(
                {
                    "t_s": round(round((r["t"] - base) / step) * step, 3),
                    "v_V": round(r["v"], 4),
                    "i_mA": round(r["i"], 3),
                    "p_mW": round(r["p"], 3),
                }
            )
    print(f"wrote {path.relative_to(ROOT)}  ({len(rows)} rows, {step:g} s grid)")


def read_table(path: Path) -> list[dict]:
    rows: list[dict] = []
    with path.open("r", encoding="utf-8", newline="") as handle:
        for raw in csv.DictReader(handle):
            rows.append({k: float(raw[k]) for k in FIELDS})
    return rows


def split_idle_active(rows: list[dict]) -> tuple[dict, dict, float]:
    # 10 Hz table keeps only i_mA; use per-bucket deviation as the activity proxy
    currents = [r["i_mA"] for r in rows]
    med = statistics.median(currents)
    thr = med * 1.05
    active = [r for r in rows if r["i_mA"] >= thr]
    idle = [r for r in rows if r["i_mA"] < thr]

    def stats(group: list[dict]) -> dict:
        if not group:
            return {"n": 0, "avg": float("nan"), "share": 0.0}
        vals = [r["i_mA"] for r in group]
        return {"n": len(group), "avg": sum(vals) / len(vals), "share": 100.0 * len(group) / len(rows)}

    return stats(idle), stats(active), thr


def groups_15(rows: list[dict]) -> list[dict]:
    buckets: dict[int, list[dict]] = {}
    for r in rows:
        buckets.setdefault(int(r["t_s"] // INTERVAL_S), []).append(r)
    out = []
    for idx in sorted(buckets):
        g = buckets[idx]
        vals = [r["i_mA"] for r in g]
        out.append(
            {
                "group": idx + 1,
                "start_s": round(g[0]["t_s"], 1),
                "n": len(g),
                "avg_mA": round(sum(vals) / len(vals), 3),
                "peak_mA": round(max(vals), 3),
                "min_mA": round(min(vals), 3),
            }
        )
    return out


def analyze(path: Path, raw_peak: float | None = None) -> None:
    rows = read_table(path)
    currents = [r["i_mA"] for r in rows]
    volts = [r["v_V"] for r in rows]
    avg = sum(currents) / len(currents)
    span = rows[-1]["t_s"] - rows[0]["t_s"]
    idle, active, thr = split_idle_active(rows)

    print(f"== {path.name} ==")
    print(f"rows={len(rows)}  span={span:.1f}s  v_avg={sum(volts)/len(volts):.3f}V")
    print(f"avg_mA={avg:.3f}  min={min(currents):.3f}  max={max(currents):.3f}"
          + (f"  raw_peak={raw_peak:.3f}" if raw_peak else ""))
    print(f"E_report={avg * (INTERVAL_S / 3600.0) * 1000.0:.1f} uAh"
          f"  days_1600mAh={(BATTERY_MAH / avg) / 24.0:.1f}")
    print(f"idle: n={idle['n']} ({idle['share']:.2f}%) avg={idle['avg']:.3f} mA"
          f"   active: n={active['n']} ({active['share']:.2f}%) avg={active['avg']:.3f} mA"
          f"   threshold={thr:.3f} mA")
    print("group,start_s,n,avg_mA,peak_mA,min_mA")
    for g in groups_15(rows):
        print(f"{g['group']},{g['start_s']},{g['n']},{g['avg_mA']},{g['peak_mA']},{g['min_mA']}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    cap = sub.add_parser("capture", help="session dir -> one raw table")
    cap.add_argument("--session", type=Path, required=True)
    cap.add_argument("--exp", required=True)
    cap.add_argument("--window", type=float, default=1800.0)

    ana = sub.add_parser("analyze", help="compute summary from the raw table")
    ana.add_argument("--file", type=Path, required=True)
    ana.add_argument("--raw-peak", type=float, default=None)

    args = parser.parse_args()
    if args.cmd == "capture":
        ts = run_timestamp(args.session)
        rows = read_session(args.session)
        if not rows:
            raise SystemExit(f"no samples in {args.session}")
        keep = [r for r in rows if r["t"] - rows[0]["t"] <= args.window]
        target = ROOT / "results" / f"{args.exp}_{ts}.csv"
        write_table(target, keep)
        analyze(target)
        return 0
    analyze(args.file, args.raw_peak)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())