import csv
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
import pytest

VENDOR = Path(__file__).resolve().parents[1] / "vendor" / "iotpower_cc_host"
if str(VENDOR) not in sys.path:
    sys.path.insert(0, str(VENDOR))

from src.core.aggregate import SecondAggregator, SecondBucket  # noqa: E402
from src.interface.monitor import (  # noqa: E402
    DEFAULT_BUCKET_SAMPLES,
    LongRunMonitor,
    MonitorConfig,
    resolve_bucket_samples,
)


def test_env_var_selects_the_bucket_size(monkeypatch):
    monkeypatch.setenv("IOTPOWER_BUCKET_SAMPLES", "100")
    assert resolve_bucket_samples(MonitorConfig(bucket_samples=1000)) == 100


def test_config_field_is_the_fallback(monkeypatch):
    monkeypatch.delenv("IOTPOWER_BUCKET_SAMPLES", raising=False)
    assert resolve_bucket_samples(MonitorConfig(bucket_samples=100)) == 100


def test_default_is_the_10hz_bucket(monkeypatch):
    monkeypatch.delenv("IOTPOWER_BUCKET_SAMPLES", raising=False)
    assert DEFAULT_BUCKET_SAMPLES == 1000
    assert resolve_bucket_samples(MonitorConfig()) == 1000
    assert resolve_bucket_samples() == 1000


def test_bad_env_value_is_rejected(monkeypatch):
    monkeypatch.setenv("IOTPOWER_BUCKET_SAMPLES", "ten")
    with pytest.raises(ValueError, match="not an integer"):
        resolve_bucket_samples()
    monkeypatch.setenv("IOTPOWER_BUCKET_SAMPLES", "0")
    with pytest.raises(ValueError, match="positive"):
        resolve_bucket_samples()


def test_100hz_buckets_hold_10ms_of_raw_samples():
    aggregator = SecondAggregator(lambda bucket: None, samples_per_bucket=100)
    voltage = np.full(1000, 3.8, dtype=np.float32)
    current = np.full(1000, 0.001, dtype=np.float32)

    buckets = aggregator.feed(voltage, current)

    assert len(buckets) == 10
    assert {bucket.samples for bucket in buckets} == {100}
    assert buckets[0].energy_j == pytest.approx(100 * 3.8 * 0.001 / 10_000, rel=1e-6)
    assert aggregator.flush_partial() is None


def test_monitor_uses_the_env_bucket_size(tmp_path, monkeypatch):
    monkeypatch.setenv("IOTPOWER_BUCKET_SAMPLES", "100")
    monitor = LongRunMonitor(MonitorConfig(session_dir=tmp_path))

    assert monitor.samples_per_bucket == 100
    assert monitor.aggregator._per_bucket == 100
    snapshot = monitor.snapshot()
    assert snapshot["bucket_samples"] == 100
    assert snapshot["archive_hz"] == 100.0


def bucket(samples: int = 100) -> SecondBucket:
    return SecondBucket(t_end=0.0, samples=samples, v_avg=3.8, v_min=3.8, v_max=3.8,
                        i_avg=0.001, i_min=0.001, i_max=0.002, p_avg=0.0038, p_max=0.0076,
                        energy_j=0.00038)


def test_100hz_journal_rows_follow_the_sample_clock(tmp_path, monkeypatch):
    monkeypatch.setenv("IOTPOWER_BUCKET_SAMPLES", "100")
    monitor = LongRunMonitor(MonitorConfig(session_dir=tmp_path, session_name="unit"))
    monitor.accumulator.totals.started_at = 1_000_000.0
    monitor._open_run(resume=False)

    for _ in range(5):
        monitor._on_bucket(bucket())
    monitor.journal.close()

    path = next(tmp_path.glob("*/samples-*.csv"))
    with path.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert [float(row["elapsed_s"]) for row in rows] == pytest.approx(
        [0.01, 0.02, 0.03, 0.04, 0.05])
    assert [int(row["samples"]) for row in rows] == [100] * 5
    stamps = [datetime.strptime(row["time"], "%Y-%m-%d %H:%M:%S.%f") for row in rows]
    steps = [(b - a).total_seconds() for a, b in zip(stamps, stamps[1:])]
    assert steps == pytest.approx([0.01] * 4, abs=0.001)
