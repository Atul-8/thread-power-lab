"""能量序列：把整段采样切成"每秒一根"的能量柱，供时间轴柱状图直接画。

为什么不做成"每秒一行 CSV 再读回来"：报表里的 samples-*.csv 是 1 Hz 聚合，
画 10 分钟就是 600 根柱子还好，画 24 小时就是 86400 根——浏览器/Tk 都会卡死。
这里提供两件事：per_second_energy 给精确的每秒序列（导表/游标用），
energy_bars 按 max_bars 合并相邻秒（只求和、不丢点），给 UI 的柱状图用。

为什么尾桶要保留：一次 3.5 s 的测量如果丢掉最后 0.5 s，能量会少算 14%，
用户会以为数据丢了。桶宽必须如实反映"这柱代表多少秒"。

为什么桶按样本时间对齐：设备采样率虽标称 10 kHz，但按固定步长 dt 累加时间
比 count // samples_per_second 更稳——dt 不是 1/10000 的整数倍时也不会漂。
"""

from __future__ import annotations

import math

import numpy as np

# 浮点累加时间时的对齐容差（秒）；避免 k*dt 恰好 = 1.0 却因误差落到上一桶
_ALIGN_EPS = 1e-9
# 防御性上限：dt 远大于 1 秒时桶数会爆炸，宁可直接报错而不是吃掉内存
_MAX_BUCKETS = 10_000_000


def per_second_energy(voltage: np.ndarray, current: np.ndarray, dt: float) -> np.ndarray:
    """返回每秒能量（J），下标 i 表示输入起点起第 i 秒；不足 1 秒的尾桶也返回。

    Args:
        voltage: 电压采样（V）。
        current: 电流采样（A），长度必须与 voltage 一致。
        dt: 采样间隔（秒）。

    Returns:
        float64 数组，长度 = ceil(覆盖秒数)；无空洞时相邻秒连续，有空洞处补 0。
    """
    if dt <= 0:
        raise ValueError(f"dt 必须为正的采样间隔，收到 {dt!r}")

    volts = _clean_signal(voltage)
    amps = _clean_signal(current)
    if volts.size != amps.size:
        raise ValueError(f"voltage 长度 {volts.size} 与 current 长度 {amps.size} 不一致")
    n = int(volts.size)
    if n == 0:
        return np.zeros(0, dtype=np.float64)

    sample_energy = volts * amps * dt
    # 样本 k 覆盖 [k*dt, (k+1)*dt)，归入 floor(k*dt) 那一秒
    buckets = np.floor(np.arange(n, dtype=np.float64) * dt + _ALIGN_EPS).astype(np.int64)
    bucket_count = int(buckets[-1]) + 1
    if bucket_count > _MAX_BUCKETS:
        raise ValueError(
            f"dt={dt!r} 下会切成 {bucket_count} 个秒桶（超过上限 {_MAX_BUCKETS}），请检查 dt"
        )
    return np.bincount(buckets, weights=sample_energy, minlength=bucket_count).astype(np.float64)


def energy_bars(
    voltage: np.ndarray,
    current: np.ndarray,
    dt: float,
    max_bars: int = 600,
) -> tuple[np.ndarray, np.ndarray]:
    """把每秒能量合并成不超过 max_bars 根柱子（相邻秒求和，不丢能量）。

    Args:
        voltage: 电压采样（V）。
        current: 电流采样（A）。
        dt: 采样间隔（秒）。
        max_bars: 最大柱数（>=1）。

    Returns:
        (每桶能量 J, 桶宽 s)：两数组等长，桶宽之和 = 覆盖的秒数。
    """
    if max_bars < 1:
        raise ValueError(f"max_bars 必须 >= 1，收到 {max_bars!r}")

    seconds = per_second_energy(voltage, current, dt)
    count = int(seconds.size)
    if count == 0:
        return np.zeros(0, dtype=np.float64), np.zeros(0, dtype=np.float64)
    if count <= max_bars:
        return seconds, np.ones(count, dtype=np.float64)

    group = int(math.ceil(count / max_bars))
    starts = np.arange(0, count, group, dtype=np.int64)
    energies = np.add.reduceat(seconds, starts)
    widths = np.diff(np.append(starts, count)).astype(np.float64)
    return energies.astype(np.float64), widths


# ------------------------------------------------------------------- 内部工具
def _clean_signal(values: np.ndarray) -> np.ndarray:
    """一维 float64；非有限值置 0（断流段不该变成 NaN 并污染整根柱子）。"""
    arr = np.asarray(values, dtype=np.float64).ravel()
    if arr.size and not bool(np.all(np.isfinite(arr))):
        arr = np.where(np.isfinite(arr), arr, 0.0)
    return arr