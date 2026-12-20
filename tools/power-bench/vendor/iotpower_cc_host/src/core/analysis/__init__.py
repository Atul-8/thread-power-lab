"""分析引擎：纯逻辑的波形洞察层（不碰 USB、不读写文件）。

为什么单独成包：GUI/CLI 需要的是"这段波形说明了什么"——脉冲周期、占空比、
电流分布、区间能量——而不是另一份原始采样。把这些算法锁在 core 层，界面
换 Tk 换 Web 都不用重写；也因为纯函数 + numpy，测试可以全用合成数据，不依赖
真机、不需要 sleep。

对外契约（供集成用）：
  * pulses.py        detect_pulses -> PulseTrain(Pulse...)
  * histogram.py     current_histogram -> Histogram
  * interval.py      interval_stats -> IntervalStats
  * energy_series.py per_second_energy / energy_bars

本包只依赖 shared（constants）与 numpy，符合七层单向依赖。
"""

from __future__ import annotations

from .energy_series import energy_bars, per_second_energy
from .histogram import Histogram, current_histogram
from .interval import IntervalStats, interval_stats
from .pulses import Pulse, PulseTrain, detect_pulses

__all__ = [
    "Histogram",
    "IntervalStats",
    "Pulse",
    "PulseTrain",
    "current_histogram",
    "detect_pulses",
    "energy_bars",
    "interval_stats",
    "per_second_energy",
]