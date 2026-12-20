#!/usr/bin/env python3
"""Summarise the 7 delivery CSVs into manifest.json and the README results table."""
from __future__ import annotations

import csv
import datetime
import json
import statistics
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DELIVERY = ROOT / "results"

LABELS = {
    "esphome-online": ("ESPHome 在线（light sleep + API，MTD，poll 120 s）", "60 s + 1800 s"),
    "matter-online": ("Matter 在线（已 commissioning，订阅活跃）", "60 s + 1800 s"),
    "esphome-ds-160": ("ESPHome 深睡 6 s 醒 + 114 s 睡，160 MHz", "60 s + 1800 s"),
    "esphome-ds-80": ("ESPHome 深睡 6 s 醒 + 114 s 睡，80 MHz", "60 s + 1800 s"),
    "matter-ds-160": ("Matter 深睡 7 s 醒 + 113 s 睡，160 MHz", "60 s + 1800 s"),
    "matter-ds-80": ("Matter 深睡 7 s 醒 + 113 s 睡，80 MHz", "60 s + 1800 s"),
    "pure-sleep": ("纯睡眠（唤醒后不再唤醒，sleep_duration 3600 s）", "60 s + 1800 s"),
}


def analyse(path: Path) -> dict:
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        rows = [(float(r["elapsed_s"]), float(r["i_avg"]), float(r["i_max"]), int(float(r["samples"])))
                for r in reader if r.get("elapsed_s")]
    if not rows:
        return {"error": "empty"}
    weights = sum(r[3] for r in rows)
    mean = sum(r[1] * r[3] for r in rows) / weights
    currents = sorted(r[1] for r in rows)
    floor = currents[len(currents) // 2]
    peak = max(r[2] for r in rows)
    span = rows[-1][0]
    events = []
    current_run = []
    for t, iavg, imax, _ in rows:
        if iavg > 0.010:
            if current_run and t - current_run[-1] > 2.0:
                events.append(current_run)
                current_run = []
            current_run.append(t)
        elif current_run:
            events.append(current_run)
            current_run = []
    if current_run:
        events.append(current_run)
    durations = [round(len(e) * 0.1, 1) for e in events]
    spacings = [round(b[0] - a[0], 1) for a, b in zip(events, events[1:])]
    return {
        "rows": len(rows),
        "span_s": round(span, 1),
        "avg_mA": round(mean * 1000, 3),
        "floor_mA": round(floor * 1000, 3),
        "peak_mA": round(peak * 1000, 1),
        "wake_events": len(events),
        "wake_duration_s": statistics.median(durations) if durations else None,
        "wake_spacing_s": statistics.median(spacings) if spacings else None,
        "per_120s_uAh": round(mean * 1000 * 120 / 3.6, 0),
    }


def main() -> None:
    results = []
    for name, (note, window) in LABELS.items():
        path = DELIVERY / "csv" / f"{name}.csv"
        if not path.is_file():
            results.append({"experiment": name, "error": "missing csv"})
            continue
        stats = analyse(path)
        entry = {"experiment": name, "note": note, "window": window,
                 "csv": f"csv/{name}.csv", **stats}
        results.append(entry)
        print(f"{name:18} avg={stats['avg_mA']:7.3f} mA  floor={stats['floor_mA']:6.3f}  "
              f"peak={stats['peak_mA']:6.1f}  wakes={stats['wake_events']:4d}  "
              f"per120={stats['per_120s_uAh']:.0f} uAh")

    manifest = {"generated": datetime.datetime.now().isoformat(timespec="seconds"),
                "experiments": results}
    (DELIVERY / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1),
                                            encoding="utf-8")

    table = ["| # | 实验 | 形态 | 窗口 | avg | 地板(p50) | 峰值 | 唤醒 | 每 120 s |",
             "|---|---|---|---|---|---|---|---|---|"]
    for index, entry in enumerate(results, 1):
        if "error" in entry:
            table.append(f"| {index} | `{entry['experiment']}` | — | — | 失败 | | | | |")
            continue
        if entry.get("wake_duration_s"):
            spacing = entry.get("wake_spacing_s")
            wake = (f"{entry['wake_duration_s']:.1f} s / {spacing:.1f} s"
                    if isinstance(spacing, (int, float)) else f"{entry['wake_duration_s']:.1f} s / —")
        else:
            wake = "—"
        table.append(
            f"| {index} | `{entry['experiment']}` | {entry['note']} | {entry['window']} | "
            f"**{entry['avg_mA']:.3f} mA** | {entry['floor_mA']:.3f} mA | {entry['peak_mA']:.1f} mA | "
            f"{wake} | {entry['per_120s_uAh']:.0f} µAh |")

    readme = DELIVERY / "README.md"
    text = readme.read_text(encoding="utf-8")
    text = text.replace("<!-- RESULTS-TABLE -->", "\n".join(table))
    readme.write_text(text, encoding="utf-8", newline="\n")
    print("README table filled, manifest written")


if __name__ == "__main__":
    main()
