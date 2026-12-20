"""脉冲识别：把"睡眠电流 + 周期性广播脉冲"这类波形拆成一颗颗脉冲。

为什么需要它：低功耗设备的电流很少是恒定的。BLE/WiFi/LoRa 每几秒醒来发一包，
电流从几十 uA 跳到几十 mA、只持续几毫秒；电量积分会把这些尖峰摊平，肉眼看
波形又数不清。分析引擎要把"每次广播耗多少能量、多久一次、占空比多少"算成数字。

为什么阈值是自适应的：不同设备的睡眠电流差三个数量级（uA ~ mA），写死一个
mA 级阈值要么漏掉小脉冲、要么在噪声里疯狂误报。这里用中位数 + 6*MAD 做鲁棒
基线（MAD 对大尖峰不敏感，不会被脉冲自己抬高），再用 0.3*|中位数| 兜住
"MAD = 0 的量化恒定信号"，并用 3 倍噪声底做下限。

关于 energy_j：本函数的入参只有电流，没有电压，物理上算不出真焦耳。默认按
1 V 参考电压折算（等价于把电荷库仑数当焦耳数），有电压数组时请传 voltage=，
那时返回的才是真实能量。这样接口保持纯电流可调，又不撒谎：调用方知道用的是
哪个电压。
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

# MAD 到标准差的换算系数（正态分布下 sigma ≈ 1.4826 * MAD）
MAD_TO_SIGMA = 1.4826
# 自动阈值的相对底：恒定/量化信号里 MAD 可能为 0，靠它避免阈值塌到基线上
RELATIVE_LIFT = 0.3
# 自动阈值的噪声倍数：既要压住噪声尖峰（6 sigma），又不低于 3 倍噪声底
NOISE_ABS_MULTIPLE = 6.0
NOISE_FLOOR_MULTIPLE = 3.0
# 无电压时折算能量用的参考电压（见模块说明）
REFERENCE_VOLTAGE_V = 1.0
# 浮点比较容差：宽度恰好等于 min_width_s 时应保留
_EPS = 1e-12


@dataclass(frozen=True)
class Pulse:
    """单个脉冲（一次"醒来发一包"的事件）。"""

    t_start: float  # 相对数组起点的开始时间（秒）
    t_end: float  # 结束时间（秒，开区间）
    width_s: float
    peak_a: float  # 窗口内最大电流
    energy_j: float  # 窗口内积分能量（默认按 1 V 参考电压折算）
    mean_a: float  # 窗口内平均电流


@dataclass(frozen=True)
class PulseTrain:
    """一串脉冲及其统计特征；没有任何脉冲时各统计量退化为 0/None。"""

    pulses: tuple[Pulse, ...]
    threshold_a: float  # 实际使用的检测阈值
    period_s: float | None  # 相邻脉冲起始间隔的中位数
    duty_ratio: float  # 脉冲总时长 / 观测总时长
    events_per_minute: float  # 观测时长内折算的每分钟事件数
    energy_per_event_j: float | None  # 各脉冲能量的均值
    jitter_s: float | None  # 周期间隔的鲁棒抖动（1.4826*MAD）
    truncated: bool = False  # 是否因 max_pulses 截断（True 时统计量基于前 N 个）


def detect_pulses(
    current: np.ndarray,
    dt: float,
    threshold_a: float | None = None,
    min_width_s: float = 1e-4,
    max_pulses: int = 10_000,
    *,
    voltage: np.ndarray | float | None = None,
) -> PulseTrain:
    """从电流序列里找出脉冲串。

    Args:
        current: 电流采样（A），一维、等间隔。
        dt: 采样间隔（秒）。非法值抛 ValueError。
        threshold_a: 判定阈值；None 表示按鲁棒基线自动推断。
        min_width_s: 最短脉宽，短于此值视为噪声毛刺丢弃。
        max_pulses: 最多返回多少个脉冲（防止故障信号撑爆内存/UI）。
        voltage: 可选电压（标量或与 current 等长数组）；给了才计算真实焦耳。

    Returns:
        PulseTrain；无脉冲时 pulses 为空元组、period_s/jitter_s/energy_per_event_j 为 None。
    """
    if dt <= 0:
        raise ValueError(f"dt 必须为正的采样间隔，收到 {dt!r}")
    if max_pulses < 1:
        raise ValueError(f"max_pulses 必须 >= 1，收到 {max_pulses!r}")

    signal = _clean_signal(current)
    n = int(signal.size)
    if n == 0:
        return PulseTrain((), _empty_threshold(threshold_a), None, 0.0, 0.0, None, None, False)

    threshold = _auto_threshold(signal) if threshold_a is None else float(threshold_a)
    mask = signal > threshold
    if not bool(mask.any()):
        return PulseTrain((), threshold, None, 0.0, 0.0, None, None, False)

    starts, ends = _rising_runs(mask)
    widths = (ends - starts).astype(np.float64) * dt
    keep = widths >= min_width_s - _EPS
    starts, ends, widths = starts[keep], ends[keep], widths[keep]
    if starts.size == 0:
        return PulseTrain((), threshold, None, 0.0, 0.0, None, None, False)

    truncated = bool(starts.size > max_pulses)
    if truncated:
        starts = starts[:max_pulses]
        ends = ends[:max_pulses]
        widths = widths[:max_pulses]

    volts = _prepare_voltage(voltage, signal, n)
    pulses = tuple(
        _build_pulse(signal, volts, int(start), int(end), dt)
        for start, end in zip(starts, ends)
    )

    total_duration = n * dt
    starts_s = starts.astype(np.float64) * dt
    intervals = np.diff(starts_s)
    period_s = float(np.median(intervals)) if intervals.size else None
    if intervals.size:
        centre = float(np.median(intervals))
        jitter_s = float(MAD_TO_SIGMA * np.median(np.abs(intervals - centre)))
    else:
        jitter_s = None

    return PulseTrain(
        pulses=pulses,
        threshold_a=threshold,
        period_s=period_s,
        duty_ratio=min(1.0, float(widths.sum()) / total_duration),
        events_per_minute=float(len(pulses) / (total_duration / 60.0)),
        energy_per_event_j=float(np.mean([p.energy_j for p in pulses])),
        jitter_s=jitter_s,
        truncated=truncated,
    )


# ------------------------------------------------------------------- 内部工具
def _clean_signal(values: np.ndarray) -> np.ndarray:
    """转成一维 float64；非有限值置 0（断流/掉线不应污染中位数）。"""
    arr = np.asarray(values, dtype=np.float64).ravel()
    if arr.size and not bool(np.all(np.isfinite(arr))):
        arr = np.where(np.isfinite(arr), arr, 0.0)
    return arr


def _auto_threshold(signal: np.ndarray) -> float:
    """鲁棒阈值：中位数 + max(6*sigma, 0.3*|中位数|, 3*sigma)。"""
    baseline = float(np.median(signal))
    mad = float(np.median(np.abs(signal - baseline)))
    sigma = MAD_TO_SIGMA * mad
    lift = max(NOISE_ABS_MULTIPLE * sigma, RELATIVE_LIFT * abs(baseline), NOISE_FLOOR_MULTIPLE * sigma)
    return baseline + lift


def _empty_threshold(threshold_a: float | None) -> float:
    return 0.0 if threshold_a is None else float(threshold_a)


def _rising_runs(mask: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """把布尔掩码变成 [start, end) 区间数组（向量化，30 万点也只要毫秒级）。"""
    padded = np.concatenate((np.zeros(1, dtype=np.int8), mask.astype(np.int8), np.zeros(1, dtype=np.int8)))
    delta = np.diff(padded)
    return np.flatnonzero(delta == 1), np.flatnonzero(delta == -1)


def _prepare_voltage(voltage: np.ndarray | float | None, signal: np.ndarray, n: int) -> np.ndarray | float:
    """归一化电压入参：None -> 1 V 参考；数组必须与电流等长。"""
    if voltage is None:
        return REFERENCE_VOLTAGE_V
    if np.isscalar(voltage):
        return float(voltage)  # type: ignore[arg-type]
    volts = np.asarray(voltage, dtype=np.float64).ravel()
    if volts.size != n:
        raise ValueError(f"voltage 长度 {volts.size} 与 current 长度 {n} 不一致")
    if not bool(np.all(np.isfinite(volts))):
        volts = np.where(np.isfinite(volts), volts, 0.0)
    return volts


def _build_pulse(
    signal: np.ndarray,
    voltage: np.ndarray | float,
    start: int,
    end: int,
    dt: float,
) -> Pulse:
    window = signal[start:end]
    if isinstance(voltage, np.ndarray):
        energy_j = float((window * voltage[start:end]).sum()) * dt
    else:
        energy_j = float(window.sum()) * dt * voltage
    return Pulse(
        t_start=start * dt,
        t_end=end * dt,
        width_s=(end - start) * dt,
        peak_a=float(window.max()),
        energy_j=energy_j,
        mean_a=float(window.mean()),
    )