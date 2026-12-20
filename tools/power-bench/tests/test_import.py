import csv
import tempfile
import unittest
from pathlib import Path

from powerbench.drivers.file_csv import FileCsvDriver
from powerbench.session import import_file, load_experiments, resolve_spec

ROOT = Path(__file__).resolve().parents[1]


class ImportTest(unittest.TestCase):
    def test_import_sample_csv(self):
        specs = load_experiments(ROOT / "config" / "experiments.yaml")
        spec = resolve_spec(specs, "th0")
        driver = FileCsvDriver(
            ROOT / "tests" / "fixtures" / "sample_meter.csv",
            time_column="time_s",
            current_column="current_mA",
        )
        with tempfile.TemporaryDirectory() as tmp:
            metrics = import_file(driver, spec, Path(tmp))
            self.assertAlmostEqual(metrics.avg_mA, 10.0181818, places=4)
            with (Path(tmp) / "summary.csv").open(encoding="utf-8", newline="") as fh:
                rows = list(csv.DictReader(fh))
            self.assertEqual(rows[0]["variant"], "th0")
            self.assertEqual(rows[0]["measurement_s"], "10")

    def test_contract_mirrors_parent_yaml(self):
        parent = ROOT.parents[1] / "experiment.yaml"
        if not parent.is_file():
            self.skipTest("thread-power-lab/experiment.yaml not present")
        import yaml

        with parent.open(encoding="utf-8") as fh:
            exp = yaml.safe_load(fh)
        timing = exp["timing"]
        specs = load_experiments(ROOT / "config" / "experiments.yaml")
        for key, spec in specs.items():
            self.assertEqual(spec.interval_s, float(timing["sample_s"]), key)
            self.assertEqual(spec.window_s, float(timing["window_s"]), key)
            self.assertEqual(spec.warmup_s, float(timing["warmup_s"]), key)


if __name__ == "__main__":
    unittest.main()