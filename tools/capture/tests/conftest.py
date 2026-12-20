import csv
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

CAPTURE_DIR = Path(__file__).resolve().parents[1]
if str(CAPTURE_DIR) not in sys.path:
    sys.path.insert(0, str(CAPTURE_DIR))

ARCHIVE_HEADER = [
    "time", "elapsed_s", "v_avg", "v_min", "v_max", "i_avg", "i_min", "i_max",
    "p_avg", "p_max", "energy_mwh", "total_mwh", "samples",
]
JITTER_S = (-0.02, 0.0, 0.02)


def _bucket_rows(count: int, currents: list[float], step: float = 0.1,
                 bucket_samples: int = 1000):
    elapsed = 0.458
    clock = datetime(2026, 12, 14, 16, 10, 17)
    rows = []
    for index in range(count):
        if index:
            elapsed = round(elapsed + step + JITTER_S[index % len(JITTER_S)] * (step / 0.1), 3)
        current = currents[index] if index < len(currents) else 0.00016
        stamp = (clock + timedelta(seconds=elapsed)).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
        rows.append((stamp, elapsed, 5.04, 5.01, 5.06, current, 0.0, current * 1.4,
                     current * 5.04, current * 5.4, 0.0000215, 0.0000215, bucket_samples))
    return rows


@pytest.fixture
def make_session(tmp_path):
    """A power-bench session skeleton: meta.json + experiment.json + irregular buckets."""

    def build(*, variant="th2", name="th2-light-sleep", window_s=1800.0, buckets=601,
              currents=(), i_min=0.0, started_at=1797228617.0, dirname=None,
              step=0.1, bucket_samples=1000, archive_hz=10.0):
        session = tmp_path / (dirname or "20261214-161017-cdf2")
        session.mkdir(exist_ok=True)
        experiment = {
            "name": name,
            "variant": variant,
            "round": 1,
            "meter": "iotpower_cc",
            "archive_hz": archive_hz,
            "samples_per_bucket": bucket_samples,
            "sampling_hz": 10000.0,
            "window": {"warmup_s": 60.0, "measurement_s": window_s},
        }
        meta = {
            "run_id": session.name,
            "name": f"{variant}-r1",
            "started_at": started_at,
            "ended_at": started_at + 60.0,
            "totals": {"i_min": i_min, "samples": buckets * bucket_samples, "elapsed_s": 60.0},
            "experiment": experiment,
        }
        (session / "meta.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
        (session / "experiment.json").write_text(json.dumps(experiment, indent=2), encoding="utf-8")
        with (session / "samples-20261214.csv").open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(ARCHIVE_HEADER)
            writer.writerows(_bucket_rows(buckets, list(currents), step, bucket_samples))
        return session

    return build
