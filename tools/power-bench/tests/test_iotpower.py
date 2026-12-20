import contextlib
import csv
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from powerbench import iotpower
from powerbench.session import ExperimentSpec


def make_session(root: Path, rows: list[list[str]], variant: str = "th2") -> Path:
    run_dir = root / "sessions" / "20261210-120000-abcd"
    run_dir.mkdir(parents=True)
    meta = {
        "run_id": run_dir.name,
        "name": "th2-r1",
        "started_at": 1796900000.0,
        "ended_at": 1796900060.0,
        "end_reason": "manual",
        "device": "IotPower-cc",
        "firmware": "1.3.0",
        "totals": {"energy_mwh": 1.0},
    }
    (run_dir / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    header = "time,elapsed_s,v_avg,v_min,v_max,i_avg,i_min,i_max,p_avg,p_max,energy_mwh,total_mwh,samples"
    with (run_dir / "samples-20261210.csv").open("w", encoding="utf-8", newline="") as handle:
        handle.write(header + "\n")
        for row in rows:
            handle.write(",".join(row) + "\n")
    return run_dir


def row(elapsed: float, i_avg: float, i_max: float, energy: float,
        samples: int = 1000) -> list[str]:
    return [
        "2026-12-10 12:00:00.000",
        f"{elapsed}",
        "3.800",
        "3.800",
        "3.800",
        f"{i_avg}",
        f"{i_avg}",
        f"{i_max}",
        f"{i_avg * 3.8}",
        f"{i_max * 3.8}",
        f"{energy}",
        "0",
        str(samples),
    ]


class IoTPowerSessionTest(unittest.TestCase):
    def test_metrics_and_metadata(self):
        spec = ExperimentSpec("th2", "th2-light-sleep", 120, 3, 0, 3.8, 1600)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            run_dir = make_session(
                root,
                [
                    row(0.1, 0.001, 0.002, 0.0001),
                    row(0.2, 0.002, 0.003, 0.0002),
                    row(0.3, 0.003, 0.004, 0.0003),
                ],
            )
            metrics = iotpower.process_session(
                run_dir,
                spec,
                root,
                round_index=1,
                warmup_s=0,
                window_s=10,
                board_floor_mA=0.0,
                idf_version="v6.1.1",
            )
            self.assertAlmostEqual(metrics.avg_mA, 2.0, places=6)
            self.assertAlmostEqual(metrics.peak_mA, 4.0, places=6)
            self.assertAlmostEqual(metrics.energy_mWh, 0.0006, places=9)
            meta = json.loads((run_dir / "meta.json").read_text(encoding="utf-8"))
            self.assertEqual(meta["experiment"]["name"], "th2-light-sleep")
            self.assertEqual(meta["experiment"]["firmware"]["idf_version"], "v6.1.1")
            self.assertEqual(meta["experiment"]["archive_hz"], 10.0)
            self.assertTrue((run_dir / "samples.csv").is_file())
            with (root / "summary.csv").open(encoding="utf-8", newline="") as handle:
                rows = list(csv.DictReader(handle))
            self.assertEqual(rows[0]["variant"], "th2")
            self.assertIn("iotpower_cc", rows[0]["notes"])
            self.assertIn("idle=", rows[0]["notes"])
            self.assertTrue((root / "idle_active.csv").is_file())

    def test_warmup_trim(self):
        spec = ExperimentSpec("th0", "th0-always-on", 120, 3, 0, 3.8, 1600)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            run_dir = make_session(
                root,
                [
                    row(0.1, 0.010, 0.010, 0.001),
                    row(0.2, 0.010, 0.010, 0.001),
                    row(0.3, 0.010, 0.010, 0.001),
                    row(0.4, 0.020, 0.020, 0.002),
                    row(0.5, 0.020, 0.020, 0.002),
                ],
                variant="th0",
            )
            metrics = iotpower.process_session(
                run_dir,
                spec,
                root,
                round_index=2,
                warmup_s=0.3,
                window_s=0.2,
                board_floor_mA=0.0,
            )
            self.assertAlmostEqual(metrics.avg_mA, 20.0, places=6)
            self.assertAlmostEqual(metrics.energy_mWh, 0.004, places=9)

    def test_idle_active_split(self):
        spec = ExperimentSpec("th0", "th0-always-on", 120, 1, 0, 3.8, 1600)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rows = [row(i / 10, 0.0002, 0.0002, 0.0000001) for i in range(1, 6)]
            rows += [row(i / 10 + 0.5, 0.02, 0.02, 0.00002) for i in range(1, 6)]
            run_dir = make_session(root, rows, variant="th0")
            iotpower.process_session(
                run_dir, spec, root, round_index=1, warmup_s=0, window_s=10, board_floor_mA=0.0
            )
            with (root / "idle_active.csv").open(encoding="utf-8", newline="") as handle:
                split = list(csv.DictReader(handle))[0]
            self.assertAlmostEqual(float(split["idle_avg_mA"]), 0.2, places=3)
            self.assertAlmostEqual(float(split["active_avg_mA"]), 20.0, places=3)
            self.assertAlmostEqual(float(split["duty_pct"]), 50.0, places=1)


class ArchiveRateTest(unittest.TestCase):
    def test_bucket_samples_for(self):
        self.assertEqual(iotpower.bucket_samples_for(10.0), 1000)
        self.assertEqual(iotpower.bucket_samples_for(100.0), 100)
        with self.assertRaises(ValueError):
            iotpower.bucket_samples_for(0)
        with self.assertRaises(ValueError):
            iotpower.bucket_samples_for(20_000)

    def test_100hz_session_writes_the_measured_rate(self):
        spec = ExperimentSpec("th2", "th2-light-sleep", 120, 3, 0, 3.8, 1600)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rows = [row(i / 100, 0.001, 0.002, 1e-5, samples=100) for i in range(1, 501)]
            run_dir = make_session(root, rows)
            iotpower.process_session(
                run_dir, spec, root, round_index=1, warmup_s=0.0, window_s=10.0,
                board_floor_mA=0.0, archive_hz=100.0,
            )
            meta = json.loads((run_dir / "meta.json").read_text(encoding="utf-8"))
            self.assertEqual(meta["experiment"]["archive_hz"], 100.0)
            self.assertEqual(meta["experiment"]["samples_per_bucket"], 100)
            self.assertAlmostEqual(meta["experiment"]["archive_grid_s"], 0.01, places=9)
            experiment = json.loads((run_dir / "experiment.json").read_text(encoding="utf-8"))
            self.assertEqual(experiment["archive_hz"], 100.0)
            with (run_dir / "samples.csv").open(encoding="utf-8", newline="") as handle:
                canonical = list(csv.DictReader(handle))
            self.assertEqual(len(canonical), 500)
            split = json.loads((run_dir / "idle_active.json").read_text(encoding="utf-8"))["split"]
            self.assertEqual(split["samples_per_bucket"], 100)
            self.assertEqual(split["archive_hz"], 100.0)
            self.assertAlmostEqual(split["idle_seconds"] + split["active_seconds"], 5.0, places=3)
            with (root / "idle_active.csv").open(encoding="utf-8", newline="") as handle:
                entry = list(csv.DictReader(handle))[0]
            self.assertEqual(entry["archive_hz"], "100")
            self.assertEqual(entry["samples_per_bucket"], "100")
            self.assertAlmostEqual(
                float(entry["idle_seconds"]) + float(entry["active_seconds"]), 5.0, places=3)

    def test_requested_rate_mismatch_is_flagged(self):
        spec = ExperimentSpec("th2", "th2-light-sleep", 120, 3, 0, 3.8, 1600)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rows = [row(i / 10, 0.001, 0.002, 1e-5) for i in range(1, 51)]
            run_dir = make_session(root, rows)
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                iotpower.process_session(
                    run_dir, spec, root, round_index=1, warmup_s=0.0, window_s=10.0,
                    board_floor_mA=0.0, archive_hz=100.0,
                )
            self.assertIn("requested 100 Hz archive but", stderr.getvalue())
            meta = json.loads((run_dir / "meta.json").read_text(encoding="utf-8"))
            self.assertEqual(meta["experiment"]["archive_hz"], 10.0)

    def test_old_10hz_session_is_read_by_its_elapsed_intervals(self):
        spec = ExperimentSpec("th2", "th2-light-sleep", 120, 3, 0, 3.8, 1600)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rows = [row(0.1, 0.001, 0.002, 1e-5), row(0.2, 0.001, 0.002, 1e-5),
                    row(0.35, 0.001, 0.002, 1e-5), row(0.45, 0.001, 0.002, 1e-5)]
            run_dir = make_session(root, rows)
            iotpower.process_session(
                run_dir, spec, root, round_index=1, warmup_s=0.0, window_s=10.0,
                board_floor_mA=0.0,
            )
            meta = json.loads((run_dir / "meta.json").read_text(encoding="utf-8"))
            self.assertEqual(meta["experiment"]["archive_hz"], 10.0)
            split = json.loads((run_dir / "idle_active.json").read_text(encoding="utf-8"))["split"]
            self.assertAlmostEqual(split["idle_seconds"] + split["active_seconds"], 0.4, places=6)

    def test_run_monitor_passes_bucket_samples_to_the_host(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            calls = []

            class Done:
                returncode = 0

            def fake_run(cmd, cwd=None, env=None, **kwargs):
                calls.append({"cmd": cmd, "env": env})
                session = root / "sessions" / "20261210-120000-abcd"
                session.mkdir(parents=True, exist_ok=True)
                (session / "meta.json").write_text("{}", encoding="utf-8")
                return Done()

            with mock.patch.object(iotpower.subprocess, "run", fake_run):
                run_dir = iotpower.run_monitor(root / "sessions", "th2-r1", 5, archive_hz=100.0)
            self.assertEqual(calls[0]["env"]["IOTPOWER_BUCKET_SAMPLES"], "100")
            self.assertIn("--monitor", calls[0]["cmd"])
            self.assertEqual(run_dir.name, "20261210-120000-abcd")

    def test_run_monitor_default_keeps_the_10hz_buckets(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            calls = []

            class Done:
                returncode = 0

            def fake_run(cmd, cwd=None, env=None, **kwargs):
                calls.append({"cmd": cmd, "env": env})
                session = root / "sessions" / "20261210-120001-abcd"
                session.mkdir(parents=True, exist_ok=True)
                (session / "meta.json").write_text("{}", encoding="utf-8")
                return Done()

            with mock.patch.object(iotpower.subprocess, "run", fake_run):
                iotpower.run_monitor(root / "sessions", "th2-r1", 5)
            self.assertEqual(calls[0]["env"]["IOTPOWER_BUCKET_SAMPLES"], "1000")


if __name__ == "__main__":
    unittest.main()