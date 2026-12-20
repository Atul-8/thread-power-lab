"""Analysis facade: load a session, run the analysis engine, return one report-ready dict.

Why a facade: the GUI and CLI must not import `core` directly, and
both need the *same* numbers.  Everything here is read-only — it never touches the device,
so it is safe to run while a measurement is in progress (use the run's own CSV files).
"""

from __future__ import annotations

import csv
import pathlib
from dataclasses import dataclass
from typing import Any

import numpy as np

from ..core.analysis import (
    Histogram,
    IntervalStats,
    PulseTrain,
    current_histogram,
    detect_pulses,
    energy_bars,
    interval_stats,
    per_second_energy,
)
from ..core.report import Report, build_report
from ..core.sessions import SessionStore
from .history import merged_samples


@dataclass
class SessionAnalysis:
    """Everything the analysis screen needs, in one object."""

    run_id: str
    name: str
    report: Report
    pulses: PulseTrain
    histogram: Histogram
    interval: IntervalStats
    energy_bars_j: np.ndarray
    bar_width_s: float
    battery_mah: float | None
    battery_hours: float | None
    seconds: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "name": self.name,
            "seconds": self.seconds,
            "report": self.report.to_dict(),
            "pulses": {
                "count": len(self.pulses.pulses),
                "threshold_a": self.pulses.threshold_a,
                "period_s": self.pulses.period_s,
                "duty_ratio": self.pulses.duty_ratio,
                "events_per_minute": self.pulses.events_per_minute,
                "energy_per_event_j": self.pulses.energy_per_event_j,
                "jitter_s": self.pulses.jitter_s,
            },
            "histogram": {
                "edges": list(self.histogram.edges),
                "counts": list(self.histogram.counts),
                "dominant_center": self.histogram.dominant_center,
                "total": self.histogram.total,
            },
            "interval": {
                "duration_s": self.interval.duration_s,
                "v_min": self.interval.v_min, "v_max": self.interval.v_max,
                "v_avg": self.interval.v_avg,
                "i_min": self.interval.i_min, "i_max": self.interval.i_max,
                "i_avg": self.interval.i_avg, "p2p_a": self.interval.p2p_a,
                "p_avg": self.interval.p_avg, "p_max": self.interval.p_max,
                "energy_j": self.interval.energy_j, "charge_c": self.interval.charge_c,
            },
            "energy_bars_j": self.energy_bars_j.tolist(),
            "bar_width_s": self.bar_width_s,
            "battery_mah": self.battery_mah,
            "battery_hours": self.battery_hours,
        }


def _load_series(csv_path: pathlib.Path) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Read the per-second journal into (elapsed_s, voltage, current) arrays."""
    elapsed: list[float] = []
    voltage: list[float] = []
    current: list[float] = []
    with csv_path.open(encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            try:
                elapsed.append(float(row["elapsed_s"]))
                voltage.append(float(row["v_avg"]))
                current.append(float(row["i_avg"]))
            except (KeyError, TypeError, ValueError):
                continue
    return np.asarray(elapsed, dtype=np.float64), \
        np.asarray(voltage, dtype=np.float64), \
        np.asarray(current, dtype=np.float64)


def analyze_session(session_dir: str | pathlib.Path, run_id: str,
                    battery_mah: float | None = None,
                    pulse_threshold_a: float | None = None) -> SessionAnalysis | None:
    """Analyse one session; returns None when the run or its samples are missing."""
    store = SessionStore(session_dir)
    meta = store.load(run_id)
    csv_path = merged_samples(session_dir, run_id)
    if meta is None or csv_path is None:
        return None

    elapsed, voltage, current = _load_series(csv_path)
    if current.size == 0:
        return None

    # The journal is 1 Hz, so the "sampling interval" for analysis is 1 s.  This keeps
    # per-second energy/charge exact and avoids pretending we still have 10 kHz detail.
    dt = 1.0
    report = build_report(csv_path, battery_mah=battery_mah)
    pulses = detect_pulses(current, dt, threshold_a=pulse_threshold_a, min_width_s=0.5)
    histogram = current_histogram(current, bins=16, log_scale=bool(
        current.max() > 0 and current[current > 0].min() * 1000 < 1.0))
    interval = interval_stats(voltage, current, 0.0, float(current.size), dt)
    bars, widths = energy_bars(voltage, current, dt, max_bars=300)
    battery_hours = None
    if battery_mah is not None and report.i_avg_a > 0:
        battery_hours = battery_mah / (report.i_avg_a * 1000.0)

    return SessionAnalysis(
        run_id=run_id,
        name=meta.name,
        report=report,
        pulses=pulses,
        histogram=histogram,
        interval=interval,
        energy_bars_j=np.asarray(bars, dtype=np.float64),
        bar_width_s=float(np.mean(widths)) if np.size(widths) else dt,
        battery_mah=battery_mah,
        battery_hours=battery_hours,
        seconds=int(current.size),
    )


def render_analysis_text(analysis: SessionAnalysis) -> str:
    """Plain-text rendering shared by the CLI and the GUI report window."""
    r = analysis.report
    p = analysis.pulses
    hours, rem = divmod(int(r.duration_s), 3600)
    minutes, seconds = divmod(rem, 60)

    def dur(value: float) -> str:
        if value is None:
            return "—"
        h, rest = divmod(int(value), 3600)
        m, s = divmod(rest, 60)
        return f"{h}h{m:02d}m{s:02d}s" if h else f"{m}m{s:02d}s"

    lines = [
        f"# 分析报告 · {analysis.name}（{analysis.run_id}）",
        "",
        f"数据：{analysis.seconds} 秒（1 Hz 聚合）",
        f"实测时长：{hours} 小时 {minutes} 分 {seconds} 秒",
        f"累计电量：{r.energy_mwh:.3f} mWh（{r.energy_mwh / 1000:.6f} Wh）",
        f"平均功率：{r.p_avg_w:.4f} W    峰值：{r.p_max_w:.4f} W",
        f"电压：{r.v_min:.4f} ~ {r.v_max:.4f} V（均 {r.v_avg:.4f} V）",
        f"电流：{r.i_min_a * 1000:.3f} ~ {r.i_max_a * 1000:.3f} mA（均 {r.i_avg_a * 1000:.3f} mA）",
        "",
        "## 占空比与拆分",
        f"工作占空比：{r.duty_ratio * 100:.1f}%（阈值 {r.activity_threshold_a * 1000:.3f} mA）",
        f"工作电量：{r.active_energy_mwh:.3f} mWh    待机电量：{r.idle_energy_mwh:.3f} mWh",
        "",
        "## 周期行为识别",
        f"检测到事件：{len(p.pulses)} 次（阈值 {p.threshold_a * 1000:.3f} mA）",
        f"周期：{dur(p.period_s) if p.period_s else '—'}    "
        f"抖动：{f'{p.jitter_s:.3f}s' if p.jitter_s is not None else '—'}",
        f"事件密度：{p.events_per_minute:.2f} 次/分    占空比：{p.duty_ratio * 100:.2f}%",
        f"单次事件能量：{f'{p.energy_per_event_j * 1000:.3f} mJ' if p.energy_per_event_j else '—'}",
        "",
        "## 区间统计（全程）",
        f"时长 {analysis.interval.duration_s:.0f}s  "
        f"能量 {analysis.interval.energy_j / 3.6:.3f} mWh  "
        f"电荷 {analysis.interval.charge_c:.2f} C  "
        f"峰峰电流 {analysis.interval.p2p_a * 1000:.2f} mA",
        "",
        "## 电流分布",
        f"主峰区间：{analysis.histogram.dominant_center * 1000:.3f} mA"
        f"（{len(analysis.histogram.counts)} 档，共 {analysis.histogram.total} 个样本）",
    ]
    if analysis.battery_hours is not None:
        lines += ["", "## 续航估算",
                  f"电池 {analysis.battery_mah:.0f} mAh ÷ 平均 "
                  f"{r.i_avg_a * 1000:.3f} mA = {analysis.battery_hours:.2f} 小时"
                  f"（{analysis.battery_hours / 24:.2f} 天）"]
    return "\n".join(lines) + "\n"