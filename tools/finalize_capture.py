#!/usr/bin/env python3
"""Finalize one capture: idle/active split, 15-report groups, results JSON + summary row.

Non-blocking by design: reads an existing session directory, never opens the meter.
"""
from __future__ import annotations

import argparse
import csv
import json
import statistics
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INTERVAL_S = 120.0
BATTERY_MAH = 1600.0


def load_samples(session: Path) -> list[dict]:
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
                            "p": float(raw["p_avg"]) * 1000.0,
                        }
                    )
                except (KeyError, ValueError):
                    continue
    rows.sort(key=lambda r: r["t"])
    return rows


def split_idle_active(rows: list[dict]) -> dict:
    currents = [r["i"] for r in rows]
    median = statistics.median(currents)
    threshold = median * 1.15
    active = [r for r in rows if r["i"] >= threshold]
    idle = [r for r in rows if r["i"] < threshold]

    def stats(group: list[dict]) -> dict:
        if not group:
            return {"samples": 0}
        i = [r["i"] for r in group]
        return {
            "samples": len(group),
            "avg_mA": round(sum(i) / len(i), 3),
            "min_mA": round(min(i), 3),
            "max_mA": round(max(i), 3),
            "share_pct": round(100.0 * len(group) / len(rows), 2),
        }

    return {
        "threshold_mA": round(threshold, 3),
        "median_mA": round(median, 3),
        "idle": stats(idle),
        "active": stats(active),
    }


def groups_of_15(rows: list[dict], window_s: float) -> list[dict]:
    """Split the capture into INTERVAL_S buckets and aggregate each bucket."""
    if not rows:
        return []
    start = rows[0]["t"]
    buckets: dict[int, list[dict]] = {}
    for row in rows:
        idx = int((row["t"] - start) // INTERVAL_S)
        if (row["t"] - start) >= window_s:
            break
        buckets.setdefault(idx, []).append(row)
    out = []
    for idx in sorted(buckets):
        group = buckets[idx]
        i = [r["i"] for r in group]
        out.append(
            {
                "bucket": idx + 1,
                "start_s": round(group[0]["t"] - start, 1),
                "samples": len(group),
                "avg_mA": round(sum(i) / len(i), 3),
                "peak_mA": round(max(i), 3),
                "min_mA": round(min(i), 3),
            }
        )
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--session", type=Path, required=True)
    parser.add_argument("--exp", required=True)
    parser.add_argument("--variant", required=True)
    parser.add_argument("--board", default="Seeed XIAO ESP32-C5")
    parser.add_argument("--window", type=float, default=1800.0)
    parser.add_argument("--notes", default="")
    args = parser.parse_args()

    rows = load_samples(args.session)
    if not rows:
        raise SystemExit(f"no samples in {args.session}")

    span = rows[-1]["t"] - rows[0]["t"]
    window = min(args.window, span)
    used = [r for r in rows if (r["t"] - rows[0]["t"]) <= window] or rows
    currents = [r["i"] for r in used]
    volts = [r["v"] for r in used]
    avg = sum(currents) / len(currents)

    payload = {
        "exp": args.exp,
        "variant": args.variant,
        "board": args.board,
        "session": str(args.session),
        "window_s": round(window, 1),
        "span_s": round(span, 1),
        "samples": len(used),
        "sample_rate_hz": round(len(used) / span, 2) if span else None,
        "summary": {
            "avg_mA": round(avg, 3),
            "min_mA": round(min(currents), 3),
            "max_mA": round(max(currents), 3),
            "v_avg": round(sum(volts) / len(volts), 3),
            "e_report_uAh": round(avg * (INTERVAL_S / 3600.0) * 1000.0, 1),
            "days_1600mah": round((BATTERY_MAH / avg) / 24.0, 1) if avg else None,
        },
        "idle_active": split_idle_active(used),
        "groups": groups_of_15(used, window),
        "notes": args.notes,
        "samples_raw": used,
    }
    out = ROOT / "results" / f"{args.exp}.json"
    out.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    print("wrote", out, out.stat().st_size, "bytes")
    print("summary:", json.dumps(payload["summary"], ensure_ascii=False))
    print("idle/active:", json.dumps(payload["idle_active"], ensure_ascii=False))
    print("groups:", len(payload["groups"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
