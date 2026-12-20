"""区间统计：给 GUI 的"双游标"提供一段窗口内的电压/电流/功率/能量摘要。

为什么单独抽出来：会话日志里每秒只有 min/max/avg 三个数，但用户真正想看的
是"我把两个游标拖到这段 200 ms，它到底吃了我多少电、峰值多大"。这需要原始
10 kHz 采样，而且要在任意窗口上重算——不能等到落盘，所以是纯函数。

为什么越界要裁剪而不是抛错：游标是 UI 拖出来的，缩放/平移时越界是常态；
抛错只会让图上闪一个红框。反过来，数组长度不匹配属于调用方 bug，必须报错。

为什么 dt 可以省略：本项目采样率固定 10 kHz（去抖后的契约），省略时按 10 kHz
推断；测试/回放里显式给 dt 更安全。
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from ...shared import constants as C


@dataclass(frozen=True)
class IntervalStats:
    """一段区间（相对数组起点、单位秒）内的统计量；空区间全部退化为 0。"""

    duration_s: float
    v_min: float
    v_max: float
    v_avg: float
    i_min: float
    i_max: float
    i_avg: float
    p_avg: float  # 瞬时功率 v*i 的均值（不是 avg_v * avg_i）
    p_max: float
    energy_j: float  # 区间能量积分（J）
    charge_c: float  # 区间电荷积分（C）
    p2p_a: float  # 电流峰峰值 i_max - i_min


_EMPTY = IntervalStats(
    duration_s=0.0,
    v_min=0.0,
    v_max=0.0,
    v_avg=0.0,
    i_min=0.0,
    i_max=0.0,
    i_avg=0.0,
    p_avg=0.0,
    p_max=0.0,
    energy_j=0.0,
    charge_c=0.0,
    p2p_a=0.0,
)


def interval_stats(
    voltage: np.ndarray,
    current: np.ndarray,
    t_start: float = 0.0,
    t_end: float | None = None,
    dt: float | None = None,
) -> IntervalStats:
    """统计 [t_start, t_end) 区间（秒，相对数组起点）。

    Args:
        voltage: 电压采样（V）。
        current: 电流采样（A），长度必须与 voltage 一致。
        t_start: 起点秒数；负值裁到 0，超过末尾得到空区间。
        t_end: 终点秒数；None 表示到数组末尾；越界裁到末尾。
        dt: 采样间隔；None 时按 10 kHz 推断。

    Returns:
        IntervalStats；区间为空时返回全 0（duration_s 也为 0）。
    """
    step = 1.0 / C.SAMPLE_RATE_HZ if dt is None else float(dt)
    if step <= 0:
        raise ValueError(f"dt 必须为正的采样间隔，收到 {step!r}")

    volts = _clean_signal(voltage)
    amps = _clean_signal(current)
    if volts.size != amps.size:
        raise ValueError(f"voltage 长度 {volts.size} 与 current 长度 {amps.size} 不一致")

    n = int(volts.size)
    if n == 0:
        return _EMPTY

    start = _index_at(t_start, step, n)
    stop = n if t_end is None else _index_at(t_end, step, n)
    if stop <= start:
        return _EMPTY

    window_v = volts[start:stop]
    window_i = amps[start:stop]
    power = window_v * window_i
    duration = (stop - start) * step

    return IntervalStats(
        duration_s=duration,
        v_min=float(window_v.min()),
        v_max=float(window_v.max()),
        v_avg=float(window_v.mean()),
        i_min=float(window_i.min()),
        i_max=float(window_i.max()),
        i_avg=float(window_i.mean()),
        p_avg=float(power.mean()),
        p_max=float(power.max()),
        energy_j=float(power.sum()) * step,
        charge_c=float(window_i.sum()) * step,
        p2p_a=float(window_i.max() - window_i.min()),
    )


# ------------------------------------------------------------------- 内部工具
def _clean_signal(values: np.ndarray) -> np.ndarray:
    """一维 float64；非有限值置 0（掉线采样点不该让整段统计变成 NaN）。"""
    arr = np.asarray(values, dtype=np.float64).ravel()
    if arr.size and not bool(np.all(np.isfinite(arr))):
        arr = np.where(np.isfinite(arr), arr, 0.0)
    return arr


def _index_at(seconds: float, step: float, n: int) -> int:
    """把秒数换成采样下标（就近取整），并裁到 [0, n]。"""
    raw = int(round(float(seconds) / step))
    return max(0, min(n, raw))