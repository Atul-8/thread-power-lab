from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

import yaml

from .drivers.base import MeterDriver
from .metrics import Metrics, finish, summarize
from .store import save_session


@dataclass
class ExperimentSpec:
    variant: str
    name: str
    interval_s: float
    window_s: float
    warmup_s: float
    voltage_v: float
    battery_mAh: float


def load_experiments(config_path: Path) -> dict[str, ExperimentSpec]:
    with Path(config_path).open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    defaults = data.get("defaults", {})
    specs: dict[str, ExperimentSpec] = {}
    for variant, item in data["experiments"].items():
        specs[variant] = ExperimentSpec(
            variant=variant,
            name=item.get("name", variant),
            interval_s=float(item.get("interval_s", defaults.get("interval_s", 120))),
            window_s=float(item.get("window_s", defaults.get("window_s", 1800))),
            warmup_s=float(item.get("warmup_s", defaults.get("warmup_s", 60))),
            voltage_v=float(item.get("voltage_v", defaults.get("voltage_v", 3.8))),
            battery_mAh=float(item.get("battery_mAh", defaults.get("battery_mAh", 1600))),
        )
    return specs


def resolve_spec(specs: dict[str, ExperimentSpec], token: str) -> ExperimentSpec:
    if token in specs:
        return specs[token]
    for spec in specs.values():
        if spec.name == token:
            return spec
    raise ValueError(f"unknown experiment {token!r}; known: {sorted(specs)}")


def capture(
    driver: MeterDriver,
    spec: ExperimentSpec,
    outdir: Path,
    *,
    warmup_s: float | None = None,
    window_s: float | None = None,
    board_floor_mA: float = 0.0,
    reports: str = "",
    received: str = "",
    notes: str = "",
) -> Metrics:
    warmup = spec.warmup_s if warmup_s is None else warmup_s
    window = spec.window_s if window_s is None else window_s
    print(f"{spec.variant} ({spec.name}): warm-up {warmup:.0f} s, window {window:.0f} s, driver {driver.name}")

    if driver.requires_manual_input:
        input(f"预热 {warmup:.0f} s 完成后按回车开始正式采集…")
        avg = float(input("电流表读数：平均电流 mA = ").strip())
        peak = float(input("电流表读数：峰值电流 mA = ").strip())
        metrics = finish(
            avg,
            peak,
            window_s=window,
            interval_s=spec.interval_s,
            voltage_v=spec.voltage_v,
            board_floor_mA=board_floor_mA,
            battery_mAh=spec.battery_mAh,
        )
        target = save_session(outdir, spec.variant, metrics, [], notes=notes or "manual meter input",
                              reports=reports, received=received,
                              meta={"driver": driver.name, "mode": "manual"})
        print(f"wrote {target} and {outdir / 'summary.csv'}")
        return metrics

    samples: list[tuple[float, float]] = []
    started: float | None = None
    for t, current in driver.read():
        if started is None:
            if t < warmup:
                continue
            input(f"预热完成（流时间 {t:.1f} s），按回车开始正式采集…")
            started = t
            print(f"collecting for {window:.0f} s, sampling…", file=sys.stderr)
        samples.append((t, current))
        if (t - started) >= window:
            break
        if len(samples) % 50 == 0:
            avg = sum(v for _, v in samples) / len(samples)
            print(f"\r{t - started:7.1f}/{window:.0f} s  avg {avg:8.3f} mA  peak {max(v for _, v in samples):8.3f} mA",
                  end="", file=sys.stderr)
    print(file=sys.stderr)
    driver.close()
    if not samples:
        raise RuntimeError("no samples collected")
    metrics = summarize(
        samples,
        window_s=window,
        interval_s=spec.interval_s,
        voltage_v=spec.voltage_v,
        board_floor_mA=board_floor_mA,
        battery_mAh=spec.battery_mAh,
    )
    target = save_session(outdir, spec.variant, metrics, samples, notes=notes or "realtime stream",
                          reports=reports, received=received,
                          meta={"driver": driver.name, "mode": "stream"})
    print(f"wrote {target} and {outdir / 'summary.csv'}")
    print(f"avg {metrics.avg_mA:.3f} mA, peak {metrics.peak_mA:.3f} mA, "
          f"{metrics.uah_per_report:.2f} uAh/report, {metrics.days_1600mah:.1f} days")
    return metrics


def import_file(
    driver: MeterDriver,
    spec: ExperimentSpec,
    outdir: Path,
    *,
    window_s: float | None = None,
    board_floor_mA: float = 0.0,
    reports: str = "",
    received: str = "",
    notes: str = "",
) -> Metrics:
    samples = list(driver.read())
    if not samples:
        raise RuntimeError("no samples in file")
    span = samples[-1][0] - samples[0][0]
    window = span if window_s is None else window_s
    metrics = summarize(
        samples,
        window_s=window,
        interval_s=spec.interval_s,
        voltage_v=spec.voltage_v,
        board_floor_mA=board_floor_mA,
        battery_mAh=spec.battery_mAh,
    )
    target = save_session(outdir, spec.variant, metrics, samples, notes=notes or f"imported span {span:.0f} s",
                          reports=reports, received=received,
                          meta={"driver": driver.name, "mode": "import"})
    print(f"wrote {target} and {outdir / 'summary.csv'}")
    print(f"span {span:.0f} s, avg {metrics.avg_mA:.3f} mA, peak {metrics.peak_mA:.3f} mA")
    return metrics