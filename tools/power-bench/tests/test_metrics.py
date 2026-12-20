import math
import unittest

from powerbench.metrics import finish, summarize


class MetricsTest(unittest.TestCase):
    def test_finish_formulas(self):
        metrics = finish(2.0, 150.0, window_s=1800, interval_s=120, voltage_v=3.8, board_floor_mA=0.025)
        self.assertAlmostEqual(metrics.energy_mWh, 2.0 * 3.8 * 0.5, places=6)
        self.assertAlmostEqual(metrics.uah_per_report, 2.0 * (120 / 3600) * 1000, places=6)
        self.assertAlmostEqual(metrics.net_mA, 1.975, places=6)
        self.assertAlmostEqual(metrics.days_1600mah, 1600 / 2.0 / 24, places=6)

    def test_stream_average(self):
        samples = [(float(t), 10.0 + math.sin(t / 10.0)) for t in range(1801)]
        metrics = summarize(samples, window_s=1800, interval_s=120, voltage_v=3.8, board_floor_mA=0.5)
        self.assertAlmostEqual(metrics.avg_mA, 10.0, places=1)
        self.assertGreater(metrics.peak_mA, 10.9)
        self.assertAlmostEqual(metrics.net_mA, metrics.avg_mA - 0.5, places=6)

    def test_empty_stream_rejected(self):
        with self.assertRaises(ValueError):
            summarize([], window_s=1800, interval_s=120, voltage_v=3.8, board_floor_mA=0.0)


if __name__ == "__main__":
    unittest.main()