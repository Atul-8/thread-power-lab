"""Session analysis: turn a samples CSV into a human report + machine-readable summary.

Answers the questions a measurement report should answer:
how long did it run, how much energy, average/peak power, how much of the time the load
was active, which current level dominates (sleep vs work), and how long a given battery
would last at this average current.
"""

from __future__ import annotations

import csv
import pathlib
import statistics
from dataclasses import dataclass, field
from typing import Any

J_PER_MWH = 3.6


@dataclass
class Report:
    samples: int = 0
    duration_s: float = 0.0
    energy_mwh: float = 0.0
    v_avg: float = 0.0
    v_min: float = 0.0
    v_max: float = 0.0
    i_avg_a: float = 0.0
    i_min_a: float = 0.0
    i_max_a: float = 0.0
    p_avg_w: float = 0.0
    p_max_w: float = 0.0
    duty_ratio: float = 0.0          # share of seconds above the activity threshold
    active_energy_mwh: float = 0.0
    idle_energy_mwh: float = 0.0
    activity_threshold_a: float = 0.0
    battery_hours: float | None = None
    per_minute: list[dict[str, Any]] = field(default_factory=list)
    current_histogram: list[tuple[float, int]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "samples": self.samples, "duration_s": self.duration_s,
            "energy_mwh": self.energy_mwh, "v_avg": self.v_avg,
            "v_min": self.v_min, "v_max": self.v_max,
            "i_avg_a": self.i_avg_a, "i_min_a": self.i_min_a, "i_max_a": self.i_max_a,
            "p_avg_w": self.p_avg_w, "p_max_w": self.p_max_w,
            "duty_ratio": self.duty_ratio,
            "active_energy_mwh": self.active_energy_mwh,
            "idle_energy_mwh": self.idle_energy_mwh,
            "activity_threshold_a": self.activity_threshold_a,
            "battery_hours": self.battery_hours,
        }


def _rows(csv_path: pathlib.Path):
    with csv_path.open(encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            yield row


def build_report(csv_path: str | pathlib.Path, battery_mah: float | None = None,
                 activity_threshold_a: float | None = None) -> Report:
    """Summarise one samples-*.csv file."""
    csv_path = pathlib.Path(csv_path)
    rows = list(_rows(csv_path))
    report = Report()
    if not rows:
        return report

    energies = [float(r["energy_mwh"]) for r in rows]
    v_avg = [float(r["v_avg"]) for r in rows]
    v_min = [float(r["v_min"]) for r in rows]
    v_max = [float(r["v_max"]) for r in rows]
    i_avg = [float(r["i_avg"]) for r in rows]
    i_min = [float(r["i_min"]) for r in rows]
    i_max = [float(r["i_max"]) for r in rows]
    p_avg = [float(r["p_avg"]) for r in rows]
    p_max = [float(r["p_max"]) for r in rows]
    samples = [int(r["samples"]) for r in rows]

    report.samples = sum(samples)
    report.duration_s = report.samples / 10_000.0
    report.energy_mwh = sum(energies)
    report.v_avg = statistics.fmean(v_avg)
    report.v_min = min(v_min)
    report.v_max = max(v_max)
    report.i_avg_a = statistics.fmean(i_avg)
    report.i_min_a = min(i_min)
    report.i_max_a = max(i_max)
    report.p_avg_w = statistics.fmean(p_avg)
    report.p_max_w = max(p_max)

    threshold = activity_threshold_a
    if threshold is None:
        # Heuristic for sleep/work split:
        #  * a genuinely steady load (p50 barely above p10) is "always working" -> duty 100%
        #  * otherwise use the midpoint between the sleep floor (p10) and the peak
        sorted_i = sorted(i_avg)
        p10 = sorted_i[max(0, int(len(sorted_i) * 0.1) - 1)]
        p50 = statistics.median(sorted_i)
        top = max(i_avg)
        span = top - p10
        steady = span <= max(1e-12, 0.05 * abs(top)) or (p50 - p10) <= 0.2 * max(p50, 1e-12)
        if steady:
            threshold = max(min(p10, p50) * 0.5, 1e-9)  # everything counts as active
        else:
            threshold = p10 + span * 0.5
    report.activity_threshold_a = threshold

    active = [e for e, i in zip(energies, i_avg) if i >= threshold]
    report.active_energy_mwh = sum(active)
    report.idle_energy_mwh = report.energy_mwh - report.active_energy_mwh
    report.duty_ratio = (sum(1 for i in i_avg if i >= threshold) / len(i_avg)) if i_avg else 0.0

    if battery_mah is not None and report.i_avg_a > 0:
        report.battery_hours = battery_mah / (report.i_avg_a * 1000.0)

    # per-minute roll-up (60 rows -> 1)
    per_minute: list[dict[str, Any]] = []
    for start in range(0, len(rows), 600):
        chunk = rows[start:start + 600]
        minutes = start // 600
        per_minute.append({
            "minute": minutes,
            "energy_mwh": sum(float(r["energy_mwh"]) for r in chunk),
            "v_avg": statistics.fmean(float(r["v_avg"]) for r in chunk),
            "i_avg_a": statistics.fmean(float(r["i_avg"]) for r in chunk),
            "i_max_a": max(float(r["i_max"]) for r in chunk),
            "p_avg_w": statistics.fmean(float(r["p_avg"]) for r in chunk),
        })
    report.per_minute = per_minute

    # coarse current histogram (10 buckets between min and max average current)
    if i_avg:
        lo, hi = min(i_avg), max(i_avg)
        buckets = [0] * 10
        span = (hi - lo) or 1e-9
        for value in i_avg:
            idx = min(9, int((value - lo) / span * 10))
            buckets[idx] += 1
        width = span / 10
        report.current_histogram = [(lo + width * (k + 0.5), buckets[k]) for k in range(10)]
    return report


def write_per_minute_csv(report: Report, path: str | pathlib.Path) -> pathlib.Path:
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(("minute", "energy_mwh", "v_avg", "i_avg_a", "i_max_a", "p_avg_w"))
        for row in report.per_minute:
            writer.writerow((row["minute"], f"{row['energy_mwh']:.6f}", f"{row['v_avg']:.6f}",
                             f"{row['i_avg_a']:.9f}", f"{row['i_max_a']:.9f}", f"{row['p_avg_w']:.9f}"))
    return path


def render_markdown(report: Report, title: str = "功耗测量报告") -> str:
    hours, rem = divmod(int(report.duration_s), 3600)
    minutes, seconds = divmod(rem, 60)
    lines = [
        f"# {title}",
        "",
        "## 总览",
        "",
        "| 指标 | 数值 |",
        "| --- | --- |",
        f"| 实测时长 | {hours} 小时 {minutes} 分 {seconds} 秒（{report.duration_s:.1f} s） |",
        f"| 累计电量 | **{report.energy_mwh:.3f} mWh**（{report.energy_mwh / 1000:.6f} Wh） |",
        f"| 平均功率 | {report.p_avg_w:.4f} W |",
        f"| 峰值功率 | {report.p_max_w:.4f} W |",
        f"| 电压 | 平均 {report.v_avg:.4f} V，范围 {report.v_min:.4f} ~ {report.v_max:.4f} V |",
        f"| 电流 | 平均 {report.i_avg_a * 1000:.3f} mA，范围 {report.i_min_a * 1000:.3f} ~ "
        f"{report.i_max_a * 1000:.3f} mA |",
        f"| 工作占空比 | {report.duty_ratio * 100:.1f}%（阈值 {report.activity_threshold_a * 1000:.3f} mA） |",
        f"| 工作/待机电量 | {report.active_energy_mwh:.3f} / {report.idle_energy_mwh:.3f} mWh |",
    ]
    if report.battery_hours is not None:
        lines.append(f"| 续航估算 | {report.battery_hours:.2f} 小时（按平均电流） |")
    lines += ["", "## 每分钟电量（前 20 分钟）", ""]
    lines.append("| 分钟 | 电量 mWh | 平均电流 mA | 峰值电流 mA | 平均功率 W |")
    lines.append("| --- | --- | --- | --- | --- |")
    for row in report.per_minute[:20]:
        lines.append(f"| {row['minute']} | {row['energy_mwh']:.4f} | {row['i_avg_a'] * 1000:.2f} | "
                     f"{row['i_max_a'] * 1000:.2f} | {row['p_avg_w']:.4f} |")
    if len(report.per_minute) > 20:
        lines.append(f"| … | 共 {len(report.per_minute)} 分钟，完整数据见 per-minute CSV |")
    lines += ["", "## 电流分布（均值样本数）", "", "| 电流区间 mA | 秒数 |", "| --- | --- |"]
    for center, count in report.current_histogram:
        lines.append(f"| {center * 1000:.2f} | {count} |")
    return "\n".join(lines) + "\n"
