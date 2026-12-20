import csv
import tempfile
import unittest
from pathlib import Path

from powerbench.metrics import finish
from powerbench.store import SUMMARY_COLUMNS, append_summary, save_session


class StoreTest(unittest.TestCase):
    def test_summary_and_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            outdir = Path(tmp)
            metrics = finish(1.0, 120.0, window_s=1800, interval_s=120, voltage_v=3.8, board_floor_mA=0.02)
            first = save_session(outdir, "th0", metrics, [(0.0, 1.0)], notes="round1")
            second = save_session(outdir, "th0", metrics, [(0.0, 1.1)], notes="round2")
            self.assertNotEqual(first, second)
            with (outdir / "summary.csv").open(encoding="utf-8", newline="") as fh:
                rows = list(csv.DictReader(fh))
            self.assertEqual(len(rows), 2)
            self.assertEqual(list(rows[0].keys()), SUMMARY_COLUMNS)
            append_summary(outdir, "th6", metrics)
            with (outdir / "summary.csv").open(encoding="utf-8", newline="") as fh:
                rows = list(csv.DictReader(fh))
            self.assertEqual(rows[-1]["variant"], "th6")


if __name__ == "__main__":
    unittest.main()