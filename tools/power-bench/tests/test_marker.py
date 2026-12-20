import unittest

from powerbench.marker import decode_marker, summarize_pulses


class MarkerTest(unittest.TestCase):
    def test_two_pulses(self):
        samples = [
            (0.0, 0.0, 0.1),
            (1.0, 1.0, 40.0),
            (1.5, 1.0, 120.0),
            (2.0, 0.0, 0.1),
            (3.0, 1.0, 50.0),
            (3.25, 1.0, 110.0),
            (3.5, 0.0, 0.1),
        ]
        pulses = decode_marker(samples)
        self.assertEqual(len(pulses), 2)
        self.assertAlmostEqual(pulses[0]["width_ms"], 1000.0)
        self.assertAlmostEqual(pulses[0]["peak_mA"], 120.0)
        self.assertAlmostEqual(pulses[1]["width_ms"], 500.0)
        summary = summarize_pulses(pulses)
        self.assertEqual(summary["count"], 2)

    def test_open_pulse_closed_at_end(self):
        pulses = decode_marker([(0.0, 1.0, 30.0), (0.2, 1.0, 100.0)])
        self.assertEqual(len(pulses), 1)
        self.assertAlmostEqual(pulses[0]["width_ms"], 200.0)


if __name__ == "__main__":
    unittest.main()