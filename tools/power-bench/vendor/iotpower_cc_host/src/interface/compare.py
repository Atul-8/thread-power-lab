"""会话对比与回归判定（A/B 对比、固件回归用）。

为什么有这一层：
    同一块板子的固件改版、同一负载的不同方案，最终都要回答两个问题——
    「B 比 A 省了多少电」和「这算变好还是变差」。把差值百分比、方向判定与
    Markdown 渲染集中在 interface 层，presentation（GUI/CLI）只负责选会话与展示，
    core 层保持纯计算；本模块不解析 samples CSV，数值全部来自既有报表逻辑。

方向定义（``compare_sessions`` 的 docstring 同样写死，测试锁定）：
    ``delta_pct = (other - base) / |base| * 100``，base=A，other=B。
    - 对 ``lower_is_better=True`` 的指标（电量 / 平均功率 / 峰值功率 / 平均电流）：
        delta_pct < -tolerance_pct  -> B 更好（verdict="better"，B 更省）
        delta_pct > +tolerance_pct  -> B 更差（verdict="worse"，B 更费）
        其余                        -> "same"
    - ``duration_s``（时长）是中性指标：本身没有好坏，delta_pct 照算，但 verdict
      恒为 "same"，且不参与 overall 判定（见 ``NEUTRAL_METRICS``）。
    - base 近似为 0 时百分比无定义，``delta_pct=None``，退化为按「other 相对 0 的
      方向」判定，方向语义与上面一致。

数据来源：
    - 会话存在性 / 名称：``src/interface/history.py`` 的 ``list_sessions``
    - 报表数值：``make_report``（内部调用 ``src/core/report.py`` 的 ``build_report``）
    ``make_report`` 会把 ``report.md`` / ``report-per-minute.csv`` 落盘到会话目录
    （既有行为，相当于顺手缓存报告），本模块自身只读会话数据。
    指标采用「按 samples 汇总」口径；``list_sessions`` 对进行中会话用的是
    checkpoint 口径，两者可能略有差异。A/B 对比必须同口径，这里统一用 samples。

缺数据不编造：
    会话目录不存在、缺 ``meta.json``、没有 ``samples-*.csv``、CSV 只有表头（无采样）
    一律抛 ``ValueError`` 并带中文说明，由 UI 层捕获后提示用户。
"""

from __future__ import annotations

import pathlib
from dataclasses import dataclass
from typing import Callable, Final, Literal

from ..core.report import Report
from .history import SessionSummary, list_sessions, make_report

# 视作「零基数」的阈值：浮点电量/功率在 1e-12 以下已是数值噪声。
_EPS: Final = 1e-12

# 中性指标：只报差值，不判定好坏，也不参与 overall。
NEUTRAL_METRICS: Final[frozenset[str]] = frozenset({"duration_s"})
# 峰值类指标：单次瞬态尖峰，噪声远大于均值，判「变差」时必须提示复测
PEAK_METRICS: Final[frozenset[str]] = frozenset({"p_peak_w"})

MetricVerdict = Literal["better", "worse", "same"]
OverallVerdict = Literal["better", "worse", "same", "mixed"]

VERDICT_LABELS: Final[dict[str, str]] = {"better": "变好", "worse": "变差", "same": "持平"}
OVERALL_LABELS: Final[dict[str, str]] = {
    "better": "整体更优（B 更省电）",
    "worse": "整体更差（B 更费电）",
    "same": "整体持平",
    "mixed": "整体混合（有优有劣）",
}

# 各单位的展示小数位（Markdown 表格用）。
_DIGITS: Final[dict[str, int]] = {"mWh": 3, "W": 4, "mA": 3, "s": 1}


@dataclass(frozen=True)
class MetricDelta:
    """单个指标的 A/B 对比结果。

    ``delta_pct`` 为 ``None`` 表示基线 A 近似为 0、百分比无定义（不是 0%）。
    ``lower_is_better`` 为 False 的指标当前只有中性的时长：它仍会给出 delta_pct，
    但 verdict 恒为 "same"，不要据此判定优劣。
    """

    name: str
    label: str
    unit: str
    base: float
    other: float
    delta_pct: float | None
    verdict: MetricVerdict
    lower_is_better: bool


@dataclass(frozen=True)
class SessionComparison:
    """一次 A/B 对比的完整结果，可直接交给 GUI / CLI 渲染。"""

    run_a: str
    run_b: str
    name_a: str
    name_b: str
    metrics: tuple[MetricDelta, ...]
    overall: OverallVerdict
    summary: str
    battery_hours_a: float | None
    battery_hours_b: float | None


@dataclass(frozen=True)
class _MetricSpec:
    """指标定义：从 Report 取哪个值、单位、方向。"""

    name: str
    label: str
    unit: str
    lower_is_better: bool
    read: Callable[[Report], float]


# 顺序即展示顺序；duration_s 放最后，避免用户先看到中性指标。
_METRICS: Final[tuple[_MetricSpec, ...]] = (
    _MetricSpec("energy_mwh", "累计电量", "mWh", True, lambda r: r.energy_mwh),
    _MetricSpec("avg_power_w", "平均功率", "W", True, lambda r: r.p_avg_w),
    _MetricSpec("p_peak_w", "峰值功率", "W", True, lambda r: r.p_max_w),
    _MetricSpec("i_avg_ma", "平均电流", "mA", True, lambda r: r.i_avg_a * 1000.0),
    _MetricSpec("duration_s", "时长", "s", False, lambda r: r.duration_s),
)


def _delta_pct(base: float, other: float) -> float | None:
    """``(other - base) / |base| * 100``；base 近似为 0 时无定义，返回 None。"""
    if abs(base) <= _EPS:
        return None
    return (other - base) / abs(base) * 100.0


def _verdict(spec: _MetricSpec, base: float, other: float,
             delta_pct: float | None, tolerance_pct: float) -> MetricVerdict:
    if spec.name in NEUTRAL_METRICS:
        return "same"
    if delta_pct is None:
        # 百分比无定义：只能按绝对方向判定；零对零视为持平。
        if abs(other - base) <= _EPS:
            return "same"
        worse = (other > base) if spec.lower_is_better else (other < base)
        return "worse" if worse else "better"
    if delta_pct < -tolerance_pct:
        return "better" if spec.lower_is_better else "worse"
    if delta_pct > tolerance_pct:
        return "worse" if spec.lower_is_better else "better"
    return "same"


def _overall(metrics: tuple[MetricDelta, ...]) -> OverallVerdict:
    """只统计可判定指标：全 same -> same；单向 -> better/worse；双向 -> mixed。"""
    judged = [m for m in metrics if m.name not in NEUTRAL_METRICS]
    has_better = any(m.verdict == "better" for m in judged)
    has_worse = any(m.verdict == "worse" for m in judged)
    if not has_better and not has_worse:
        return "same"
    if has_better and not has_worse:
        return "better"
    if has_worse and not has_better:
        return "worse"
    return "mixed"


def _require_summary(runs: dict[str, SessionSummary], root: pathlib.Path,
                     run_id: str, side: str) -> SessionSummary:
    summary = runs.get(run_id)
    if summary is not None:
        return summary
    directory = root / run_id
    if not directory.is_dir():
        raise ValueError(f"找不到 {side} 侧会话：{run_id}（目录 {directory} 不存在）")
    raise ValueError(f"{side} 侧会话不可用：{run_id}（缺少 meta.json 或 meta.json 无法解析）")


def _require_report(root: pathlib.Path, run_id: str,
                    battery_mah: float | None, side: str) -> Report:
    try:
        payload = make_report(root, run_id, battery_mah=battery_mah)
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"{side} 侧会话数据无法解析：{run_id}（{exc}）") from exc
    if payload is None:
        raise ValueError(f"{side} 侧会话没有 samples-*.csv：{run_id}")
    report: Report = payload["report"]
    if report.samples <= 0:
        raise ValueError(f"{side} 侧会话没有采样数据：{run_id}（samples CSV 为空）")
    return report


def compare_sessions(session_dir: str | pathlib.Path, run_a: str, run_b: str,
                     battery_mah: float | None = None,
                     tolerance_pct: float = 1.0) -> SessionComparison:
    """对比两个会话：A = 基线，B = 待验证（新固件 / 新方案）。

    方向与判定语义（测试锁定）：
        ``delta_pct = (other - base) / |base| * 100``，base=A，other=B。
        对 ``lower_is_better=True`` 的指标（电量 / 平均功率 / 峰值功率 / 平均电流）：
            ``delta_pct < -tolerance_pct`` -> "better"（B 数值更低 = 更省）
            ``delta_pct > +tolerance_pct`` -> "worse"（B 数值更高 = 更费）
            其余                           -> "same"
        时长（duration_s）为中性指标：delta_pct 照算，verdict 恒为 "same"，
        且不参与 overall。

        overall：
            可判定指标全 "same"        -> "same"
            有 better 且无 worse       -> "better"
            有 worse 且无 better       -> "worse"
            better 与 worse 同时存在   -> "mixed"

        基数为 0（|base| <= 1e-12）时百分比无定义 -> ``delta_pct=None``，
        退化为按绝对方向判定（other 高于 0 对 lower_is_better 即 worse）。

    Args:
        session_dir: 会话根目录（通常是 ``out/sessions``）。
        run_a: 基线会话 run_id。
        run_b: 对比会话 run_id。
        battery_mah: 可选电池容量（mAh）；传入时给出两边续航估算。
        tolerance_pct: 判定容差，单位为百分比且必须非负，默认 1.0（= ±1%）。

    Returns:
        SessionComparison：指标差值、变好/变差判定、中文一句话结论与续航估算。

    Raises:
        ValueError: tolerance_pct 为负 / 会话根目录不存在 / 会话不存在或缺 meta.json /
            没有 samples-*.csv / CSV 无采样数据 / CSV 无法解析。错误信息为中文，
            由 presentation 层捕获后提示用户。
    """
    if tolerance_pct < 0:
        raise ValueError(f"tolerance_pct 不能为负：{tolerance_pct}")
    root = pathlib.Path(session_dir)
    if not root.is_dir():
        raise ValueError(f"会话根目录不存在：{root}")

    runs = {summary.run_id: summary for summary in list_sessions(root)}
    summary_a = _require_summary(runs, root, run_a, "A")
    summary_b = _require_summary(runs, root, run_b, "B")
    report_a = _require_report(root, run_a, battery_mah, "A")
    report_b = _require_report(root, run_b, battery_mah, "B")

    metrics = tuple(_compare_metric(spec, report_a, report_b, tolerance_pct)
                    for spec in _METRICS)
    overall = _overall(metrics)

    # 时长差异过大时，"累计电量"这种**总量**指标没有可比性（测 6 分钟和测 8 秒当然差百倍），
    # 把它降级成"参考"，并在结论里明确提示改看平均功率。
    duration_note = ""
    dur_a, dur_b = report_a.duration_s, report_b.duration_s
    if dur_a > 0 and dur_b > 0:
        ratio = dur_b / dur_a
        if not (0.8 <= ratio <= 1.25):
            metrics = tuple(
                MetricDelta(name=m.name, label=m.label, unit=m.unit, base=m.base,
                            other=m.other, delta_pct=m.delta_pct, verdict="same",
                            lower_is_better=m.lower_is_better)
                if m.name in ("energy_mwh",) else m
                for m in metrics
            )
            overall = _overall(metrics)
            duration_note = (
                f"⚠ 两次时长差异过大（{dur_a:.0f}s vs {dur_b:.0f}s），"
                "累计电量已降级为参考项，请以平均功率/平均电流作为省电判据。"
            )

    judged = [m for m in metrics if m.name not in NEUTRAL_METRICS]
    better = sum(1 for m in judged if m.verdict == "better")
    worse = sum(1 for m in judged if m.verdict == "worse")
    same = len(judged) - better - worse
    worse_labels = [m.label for m in judged if m.verdict == "worse"]
    better_labels = [m.label for m in judged if m.verdict == "better"]
    detail = ""
    if worse_labels:
        detail += f"变差项：{'、'.join(worse_labels)}。"
    if better_labels:
        detail += f"变好项：{'、'.join(better_labels)}。"
    # 只有当「变差」全部来自峰值类指标时，提醒这是瞬态噪声，别据此下结论
    if worse_labels and all(m.name in PEAK_METRICS for m in judged if m.verdict == "worse"):
        detail += "（仅峰值类指标偏高，瞬态噪声较大，建议复测确认后再判定回归。）"

    summary = (
        f"B（{run_b}）相对 A（{run_a}）：容差 ±{tolerance_pct:g}%，"
        f"{len(judged)} 项可判定指标中 {better} 项变好、{worse} 项变差、{same} 项持平，"
        f"{OVERALL_LABELS[overall]}。{detail}"
    )
    if duration_note:
        summary += " " + duration_note

    return SessionComparison(
        run_a=run_a,
        run_b=run_b,
        name_a=summary_a.name,
        name_b=summary_b.name,
        metrics=metrics,
        overall=overall,
        summary=summary,
        battery_hours_a=report_a.battery_hours,
        battery_hours_b=report_b.battery_hours,
    )


def _compare_metric(spec: _MetricSpec, report_a: Report, report_b: Report,
                    tolerance_pct: float) -> MetricDelta:
    base = float(spec.read(report_a))
    other = float(spec.read(report_b))
    delta = _delta_pct(base, other)
    return MetricDelta(
        name=spec.name,
        label=spec.label,
        unit=spec.unit,
        base=base,
        other=other,
        delta_pct=delta,
        verdict=_verdict(spec, base, other, delta, tolerance_pct),
        lower_is_better=spec.lower_is_better,
    )


def _format_value(value: float, unit: str) -> str:
    return f"{value:.{_DIGITS.get(unit, 3)}f}"


def render_comparison_markdown(cmp: SessionComparison,
                               path: str | pathlib.Path | None = None) -> str:
    """把对比结果渲染成 Markdown；给了 ``path`` 时同时落盘（父目录自动创建）。

    表格固定包含两个会话 ID、各指标 A/B 数值、差值百分比与判定；
    续航估算仅在有两边数据时追加一节；最后一行是中文一句话结论。
    """
    lines = [
        "# 会话对比（A/B 回归）",
        "",
        f"- **A（基线）**：`{cmp.run_a}` — {cmp.name_a}",
        f"- **B（对比）**：`{cmp.run_b}` — {cmp.name_b}",
        "",
        "差值 = (B − A) / |A| × 100%；负值表示 B 数值更低。",
        "",
        "| 指标 | A | B | 差值 | 判定 |",
        "| --- | ---: | ---: | ---: | --- |",
    ]
    for metric in cmp.metrics:
        delta = "—" if metric.delta_pct is None else f"{metric.delta_pct:+.2f}%"
        if metric.name in NEUTRAL_METRICS:
            verdict = "参考（不判定）"
        else:
            verdict = VERDICT_LABELS.get(metric.verdict, metric.verdict)
        lines.append(
            f"| {metric.label}（{metric.unit}） "
            f"| {_format_value(metric.base, metric.unit)} "
            f"| {_format_value(metric.other, metric.unit)} "
            f"| {delta} | {verdict} |"
        )

    if cmp.battery_hours_a is not None or cmp.battery_hours_b is not None:
        hours_a = "—" if cmp.battery_hours_a is None else f"{cmp.battery_hours_a:.2f} 小时"
        hours_b = "—" if cmp.battery_hours_b is None else f"{cmp.battery_hours_b:.2f} 小时"
        lines += [
            "",
            "## 续航估算（按平均电流）",
            "",
            f"- A：{hours_a}",
            f"- B：{hours_b}",
        ]

    lines += ["", f"**结论**：{cmp.summary}", ""]
    text = "\n".join(lines)

    if path is not None:
        target = pathlib.Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    return text