"""电流分布直方图：回答"设备大部分时间待在哪个电流档"。

为什么值得单独一个模块：平均电流会说谎——睡眠 50 uA + 每 2 s 一个 30 mA 的
广播脉冲，均值可能是几百 uA，但设备 99.5% 的时间其实在 50 uA。直方图把
"时间占比"还原出来，是功耗分析里最便宜也最直观的一张图（对应会话报告里的
"电流分布直方图"）。

为什么要 log 分桶：同一段数据里常有 5 uA（深睡）、5 mA（待机）、500 mA（发射），
跨 5 个数量级。线性 32 桶会让 uA 与 mA 挤在同一格、A 档独占一格；按 log10
等宽分桶才能让每个数量级都有分辨率。log 桶忽略 <=0 的样本（充电/负电流
在"电流大小分布"里没有意义），因此 total 可能小于样本总数。

纯函数：不读盘、不打印、不依赖全局状态。
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

# 恒定信号（min == max）没有区间可分，人为撑开一个极小跨度；取相对 1 的最小尺度
_FLAT_PAD_REL = 1e-6
_LOG10 = np.log10


@dataclass(frozen=True)
class Histogram:
    """等宽（线性或对数）直方图；edges 长度恒为 bins+1，centers/counts 长度为 bins。"""

    edges: tuple[float, ...]
    counts: tuple[int, ...]
    centers: tuple[float, ...]
    dominant_center: float  # 样本最多的桶的中心（空直方图为 0.0）
    total: int  # 实际入桶的样本数（log 模式忽略非正值，可能小于输入长度）


def current_histogram(current: np.ndarray, bins: int = 32, log_scale: bool = False) -> Histogram:
    """统计电流分布。

    Args:
        current: 电流采样（A），任意长度的一维数组。
        bins: 桶数，必须 >= 1。
        log_scale: True 时按 log10 等宽分桶（跨数量级时正确），忽略 <=0 的样本。

    Returns:
        Histogram；空输入时 counts 全 0、edges/centers 全 0（仍满足长度契约）。
    """
    if bins < 1:
        raise ValueError(f"bins 必须 >= 1，收到 {bins!r}")

    values = _finite_values(current)
    if log_scale:
        values = values[values > 0.0]
        if values.size == 0:
            return _empty_histogram(bins)
        logged = _LOG10(values)
        low, high = _expand_range(float(logged.min()), float(logged.max()))
        counts, log_edges = np.histogram(logged, bins=bins, range=(low, high))
        edges = np.power(10.0, log_edges)
        # 对数桶的几何中心与线性的算术中心不同：取 sqrt(e_i * e_i+1)
        centers = np.sqrt(edges[:-1] * edges[1:])
    else:
        if values.size == 0:
            return _empty_histogram(bins)
        low, high = _expand_range(float(values.min()), float(values.max()))
        counts, edges = np.histogram(values, bins=bins, range=(low, high))
        centers = 0.5 * (edges[:-1] + edges[1:])

    total = int(counts.sum())
    dominant = float(centers[int(np.argmax(counts))]) if total else 0.0
    return Histogram(
        edges=tuple(float(x) for x in edges),
        counts=tuple(int(x) for x in counts),
        centers=tuple(float(x) for x in centers),
        dominant_center=dominant,
        total=total,
    )


# ------------------------------------------------------------------- 内部工具
def _finite_values(values: np.ndarray) -> np.ndarray:
    """一维 float64，丢掉 NaN/inf（断流产生的脏点不应进分布）。"""
    arr = np.asarray(values, dtype=np.float64).ravel()
    if arr.size == 0:
        return arr
    return arr[np.isfinite(arr)]


def _expand_range(low: float, high: float) -> tuple[float, float]:
    """np.histogram 不接受 min == max 的 range，这里撑开一个相对极小跨度。"""
    if high > low:
        return low, high
    pad = max(abs(low), 1.0) * _FLAT_PAD_REL
    return low - pad, high + pad


def _empty_histogram(bins: int) -> Histogram:
    """空数据的合法退化：没有可画的桶，但长度契约不能破。"""
    zeros = tuple(0.0 for _ in range(bins + 1))
    return Histogram(
        edges=zeros,
        counts=tuple(0 for _ in range(bins)),
        centers=tuple(0.0 for _ in range(bins)),
        dominant_center=0.0,
        total=0,
    )