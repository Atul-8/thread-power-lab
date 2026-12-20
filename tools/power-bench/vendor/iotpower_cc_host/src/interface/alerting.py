"""告警引擎：把 monitor 每秒一次的 snapshot 判成「已经去抖」的告警（纯逻辑，不做 I/O）。

为什么需要单独一层
------------------
监护器只负责采集与落盘，而 GUI / CLI / 跨进程观看端都要显示告警。如果判断散落在每个界面里，
「持续多久才算数」「什么时候解除」就会被各写一份；采集线程和 UI 线程各存一份状态，结论必然不一致。
这里把判断收敛成一个无 I/O 的对象：

* :meth:`AlertEngine.feed` 吃 snapshot，只返回**本次新产生**的告警 —— 已经激活的告警不会再返回，
  调用方可以直接把返回值当通知推送，不会重复弹窗。
* 时间全部走可注入的 ``clock``（默认 :func:`time.monotonic`），测试用假时钟精确推进，绝不 sleep。
* 内部一把 :class:`threading.RLock`：monitor 在采集线程调 ``feed``，GUI 线程可以同时读
  ``active()`` / ``history()``。

去抖语义
--------
* 触发：条件**连续**满足 ``hold_s`` 秒才产生告警；中途掉回来一次就重新计时（瞬时抖动不报）。
* 恢复：已激活的告警，条件**连续**不满足 ``release_s`` 秒才解除 —— 填 ``recovered_at`` 并移出
  ``active()``。中途再满足一次也会重新计时，避免阈值附近的抖动导致反复弹出/收回。
* snapshot 缺字段、值为 None 或类型不对（字符串、NaN、bool 冒充数字）：该规则**本轮跳过**，
  既不触发也不推进计时；一个脏值不会把引擎打崩。
* 同一 ``AlertKind`` 在 rules 里出现多次时，后者覆盖前者（内部按 kind 索引状态）。

单位约定
--------
snapshot 里是国际单位：``v_last`` 伏特、``i_last`` 安培、``p_last`` 瓦特、
``sample_rate_hz`` 赫兹、``stale_seconds`` 秒。阈值同单位，不做换算。
"""

from __future__ import annotations

import math
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from enum import Enum
from typing import Any

from ..shared.units import eng

__all__ = [
    "AlertKind",
    "AlertRule",
    "Alert",
    "AlertEngine",
    "default_rules",
    "DEFAULT_OVER_VOLTAGE_V",
    "DEFAULT_OVER_POWER_W",
]


class AlertKind(str, Enum):
    """告警类别；取值会直接进日志/JSON，所以用稳定的蛇形字符串。"""

    OVER_CURRENT = "over_current"
    UNDER_VOLTAGE = "under_voltage"
    OVER_VOLTAGE = "over_voltage"
    OVER_POWER = "over_power"
    DEVICE_LOST = "device_lost"
    DATA_STALLED = "data_stalled"
    LOW_SAMPLE_RATE = "low_sample_rate"


@dataclass(frozen=True)
class AlertRule:
    """一条告警规则：阈值 + 去抖窗口。``message`` 留空时由引擎按单位生成。"""

    kind: AlertKind
    threshold: float
    hold_s: float = 1.0
    release_s: float = 5.0
    message: str = ""
    enabled: bool = True


@dataclass(frozen=True)
class Alert:
    """一次告警事件。``recovered_at`` 为 None 表示仍在激活中。"""

    kind: AlertKind
    value: float
    threshold: float
    raised_at: float
    message: str
    recovered_at: float | None = None


@dataclass
class _RuleState:
    """单条规则的去抖计时器（只有引擎内部用，不加锁时不得从外部碰）。"""

    since: float | None = None          # 条件从何时开始「连续满足」（未激活时计时）
    release_since: float | None = None  # 已激活后条件从何时开始「连续不满足」（恢复计时）


# 与 default_rules() 的四个显式参数互补的两个常见阈值（USB 5V 供电场景）。
DEFAULT_OVER_VOLTAGE_V = 5.5
DEFAULT_OVER_POWER_W = 25.0

# 标量规则：字段名 + 比较方向（"ge" 用 >=，"le" 用 <=）。
_SCALAR_RULES: dict[AlertKind, tuple[str, str]] = {
    AlertKind.OVER_CURRENT: ("i_last", "ge"),
    AlertKind.UNDER_VOLTAGE: ("v_last", "le"),
    AlertKind.OVER_VOLTAGE: ("v_last", "ge"),
    AlertKind.OVER_POWER: ("p_last", "ge"),
}


# --------------------------------------------------------------------------- 取值安全
def _as_number(data: Mapping[str, Any], key: str) -> float | None:
    """取一个有限浮点数；缺字段 / None / bool / 字符串 / NaN / inf 一律返回 None。"""
    raw = data.get(key)
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (str, bytes)):
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(value):
        return None
    return value


def _as_flag(data: Mapping[str, Any], key: str) -> bool | None:
    """取一个布尔标志；缺字段 / None / 无法解释的值返回 None（= 本轮跳过）。

    兼容 ``numpy.bool_`` 这类整型标量（``bool(1)``），但拒绝字符串，避免 ``"false"`` 被当成 True。
    """
    raw = data.get(key)
    if raw is None:
        return None
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, (str, bytes)):
        return None
    try:
        numeric = float(raw)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(numeric):
        return None
    return bool(numeric)


def _as_kind(kind: AlertKind | str) -> AlertKind:
    """把 ``AlertKind`` 或其字符串取值统一成枚举；未知取值直接报错。"""
    if isinstance(kind, AlertKind):
        return kind
    try:
        return AlertKind(kind)
    except ValueError as exc:
        known = ", ".join(item.value for item in AlertKind)
        raise ValueError(f"未知告警类型 {kind!r}（可用：{known}）") from exc


def _elapsed_since(at: float, since: float) -> float:
    """从 ``since`` 到 ``at`` 的秒数，量化到 1ns。

    时钟是浮点数，``1.9 + 0.1 + 0.1 + 1.9`` 这类累加会得到 ``3.9999999999999996``，
    直接比较 ``>= 2.0`` 会把「刚好满窗口」判成没满。量化到纳秒足够精确，又不会被累计误差影响。
    """
    return round(at - since, 9)


def _finite(name: str, value: Any, minimum: float | None = None) -> float:
    """把规则里的数字字段规范化，并拒绝 NaN/inf/过小的值。"""
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise TypeError(f"AlertRule.{name} 必须是数字，实际是 {value!r}") from exc
    if not math.isfinite(number):
        raise ValueError(f"AlertRule.{name} 必须是有限数字，实际是 {value!r}")
    if minimum is not None and number < minimum:
        raise ValueError(f"AlertRule.{name} 不能小于 {minimum}，实际是 {number!r}")
    return number


# --------------------------------------------------------------------------- 默认规则
def default_rules(
    over_current_a: float = 5.0,
    under_voltage_v: float = 4.0,
    stalled_s: float = 5.0,
    min_rate_hz: float = 8000.0,
) -> list[AlertRule]:
    """覆盖全部七类告警的常规阈值；调用方可以再按需覆盖单条规则。

    * 过流 / 欠压 / 过压 / 过功率：1s hold + 5s release（够快，又不会被单帧毛刺触发）。
    * 掉线：同样 1s/5s —— 真掉线时 monitor 自己也会重连，界面只需要一个稳定提示。
    * 数据停滞：1s/5s，阈值默认 ``stalled_s``。
    * 低采样率：2s hold + 10s release —— 采样率是滑动统计，短窗口波动不值得打扰用户。
    """
    return [
        AlertRule(AlertKind.OVER_CURRENT, threshold=over_current_a,
                  hold_s=1.0, release_s=5.0),
        AlertRule(AlertKind.UNDER_VOLTAGE, threshold=under_voltage_v,
                  hold_s=1.0, release_s=5.0),
        AlertRule(AlertKind.OVER_VOLTAGE, threshold=DEFAULT_OVER_VOLTAGE_V,
                  hold_s=1.0, release_s=5.0),
        AlertRule(AlertKind.OVER_POWER, threshold=DEFAULT_OVER_POWER_W,
                  hold_s=1.0, release_s=5.0),
        AlertRule(AlertKind.DEVICE_LOST, threshold=0.0,
                  hold_s=1.0, release_s=5.0),
        AlertRule(AlertKind.DATA_STALLED, threshold=stalled_s,
                  hold_s=1.0, release_s=5.0),
        AlertRule(AlertKind.LOW_SAMPLE_RATE, threshold=min_rate_hz,
                  hold_s=2.0, release_s=10.0),
    ]


def _default_message(kind: AlertKind, value: float, threshold: float) -> str:
    """按类别生成中文消息；规则自带 message 时引擎不会调用这里。"""
    if kind is AlertKind.OVER_CURRENT:
        return f"电流 {eng(value, 'A')} 超过阈值 {eng(threshold, 'A')}"
    if kind is AlertKind.UNDER_VOLTAGE:
        return f"电压 {eng(value, 'V')} 低于阈值 {eng(threshold, 'V')}"
    if kind is AlertKind.OVER_VOLTAGE:
        return f"电压 {eng(value, 'V')} 高于阈值 {eng(threshold, 'V')}"
    if kind is AlertKind.OVER_POWER:
        return f"功率 {eng(value, 'W')} 超过阈值 {eng(threshold, 'W')}"
    if kind is AlertKind.DEVICE_LOST:
        return "设备连接已断开"
    if kind is AlertKind.DATA_STALLED:
        if value <= 0.0:
            return "数据流停滞（会话已停止采集）"
        return f"数据流停滞 {value:.1f}s（阈值 {threshold:.1f}s）"
    return f"采样率 {eng(value, 'Hz')} 低于阈值 {eng(threshold, 'Hz')}"


# --------------------------------------------------------------------------- 告警引擎
class AlertEngine:
    """规则判断 + 去抖 + 恢复 + 线程安全的历史记录。

    ``clock`` 是可注入的单调时钟（默认 ``time.monotonic``）。所有对外方法都接受
    ``now=`` 覆盖，测试用假时钟精确推进即可，不需要真的等待。
    """

    def __init__(
        self,
        rules: Sequence[AlertRule],
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._clock: Callable[[], float] = clock or time.monotonic
        self._lock = threading.RLock()
        self._rules: dict[AlertKind, AlertRule] = {}
        for rule in rules:
            if not isinstance(rule, AlertRule):
                raise TypeError(f"rules 里必须是 AlertRule，实际是 {type(rule).__name__}")
            kind = _as_kind(rule.kind)
            self._rules[kind] = replace(
                rule,
                kind=kind,
                threshold=_finite("threshold", rule.threshold),
                hold_s=_finite("hold_s", rule.hold_s, minimum=0.0),
                release_s=_finite("release_s", rule.release_s, minimum=0.0),
            )
        self._state: dict[AlertKind, _RuleState] = {
            kind: _RuleState() for kind in self._rules
        }
        self._active: dict[AlertKind, Alert] = {}
        self._history: list[Alert] = []

    # ----------------------------------------------------------------- 对外接口
    def feed(
        self,
        snapshot: Mapping[str, Any] | None,
        now: float | None = None,
    ) -> list[Alert]:
        """推进一拍判断，返回**本次新产生**的告警（已激活的不再返回）。

        ``snapshot`` 允许是 None 或任何非 Mapping（当作空快照，全部规则本轮跳过），
        这样 monitor 在设备刚断开、字段还没组装时调用也不会抛异常。
        """
        with self._lock:
            at = self._now(now)
            data: Mapping[str, Any] = snapshot if isinstance(snapshot, Mapping) else {}
            raised: list[Alert] = []
            for kind, rule in self._rules.items():
                if not rule.enabled:
                    continue
                verdict = self._evaluate(kind, rule, data)
                if verdict is None:          # 缺字段/脏值：本轮跳过，状态原样保留
                    continue
                satisfied, value = verdict
                state = self._state[kind]

                if kind in self._active:
                    if satisfied:
                        state.release_since = None      # 恢复途中又满足 -> 重新计时
                        continue
                    if state.release_since is None:
                        state.release_since = at
                    if _elapsed_since(at, state.release_since) >= rule.release_s:
                        self._recover_locked(kind, at)
                    continue

                if not satisfied:
                    state.since = None                  # 掉回一次 -> hold 计时清零
                    continue
                if state.since is None:
                    state.since = at
                if _elapsed_since(at, state.since) >= rule.hold_s:
                    alert = Alert(
                        kind=kind,
                        value=value,
                        threshold=rule.threshold,
                        raised_at=at,
                        message=rule.message or _default_message(kind, value, rule.threshold),
                    )
                    self._active[kind] = alert
                    self._history.append(alert)
                    state.since = None                  # 下次触发重新计时
                    state.release_since = None
                    raised.append(alert)
            return raised

    def active(self) -> list[Alert]:
        """当前仍激活的告警（按触发时间升序）；返回副本，调用方随便改。"""
        with self._lock:
            return sorted(self._active.values(), key=lambda alert: (alert.raised_at, alert.kind.value))

    def history(self, limit: int = 100) -> list[Alert]:
        """最近的告警事件（按触发时间升序，含已恢复的）；``limit<=0`` 返回空列表。"""
        with self._lock:
            if limit <= 0:
                return []
            return list(self._history[-int(limit):])

    def recover(self, kind: AlertKind | str, now: float | None = None) -> None:
        """手动解除一条告警（GUI 上的「知道了」）；未激活时静默无操作。"""
        with self._lock:
            self._recover_locked(_as_kind(kind), self._now(now))

    def clear(self) -> None:
        """整体复位：清空激活告警、去抖计时和历史（切换会话/重启采集时用）。"""
        with self._lock:
            self._active.clear()
            self._history.clear()
            for state in self._state.values():
                state.since = None
                state.release_since = None

    # ----------------------------------------------------------------- 内部实现
    def _now(self, now: float | None) -> float:
        return float(self._clock() if now is None else now)

    def _evaluate(
        self,
        kind: AlertKind,
        rule: AlertRule,
        data: Mapping[str, Any],
    ) -> tuple[bool, float] | None:
        """判断这一拍规则是否满足；返回 (是否满足, 观测值)，None 表示本轮跳过。"""
        if kind is AlertKind.DEVICE_LOST:
            connected = _as_flag(data, "connected")
            if connected is None:
                return None
            return (not connected, 0.0)

        if kind is AlertKind.DATA_STALLED:
            stale = _as_number(data, "stale_seconds")
            running = _as_flag(data, "session_running")
            connected = _as_flag(data, "connected")
            stalled = stale is not None and stale >= rule.threshold
            # 会话本该在跑、设备还在，却没有采集：同样是停滞（monitor 的 stale 计数可能还没攒够）。
            stopped = running is False and connected is True
            if stale is None and not stopped:
                return None
            return (bool(stalled or stopped), stale if stale is not None else 0.0)

        if kind is AlertKind.LOW_SAMPLE_RATE:
            rate = _as_number(data, "sample_rate_hz")
            running = _as_flag(data, "session_running")
            if rate is None or running is None:
                return None
            # 没在采集时采样率为 0 是正常状态，不能报低采样率。
            return (bool(running) and rate < rule.threshold, rate)

        field_name, compare = _SCALAR_RULES[kind]
        value = _as_number(data, field_name)
        if value is None:
            return None
        satisfied = value >= rule.threshold if compare == "ge" else value <= rule.threshold
        return (satisfied, value)

    def _recover_locked(self, kind: AlertKind, at: float) -> Alert | None:
        """解除一条告警（调用方必须已持锁）：写 recovered_at、替换历史、清计时。"""
        alert = self._active.pop(kind, None)
        if alert is None:
            return None
        recovered = replace(alert, recovered_at=at)
        for index, old in enumerate(self._history):
            if old is alert:                  # 同一对象，身份比较最稳
                self._history[index] = recovered
                break
        state = self._state[kind]
        state.since = None
        state.release_since = None
        return recovered