import math
import unittest

from research.paired_telemetry import core, describe, paired


class PairedTelemetryTests(unittest.TestCase):
    def test_retained_block_values(self):
        comparison = core()["relative_change_pct"]
        control = comparison["direct-static"]
        self.assertAlmostEqual(control["resource"]["median"], -27.5)
        self.assertAlmostEqual(control["memory_peak_mib"]["median"], 28.3473066011)
        self.assertAlmostEqual(comparison["direct-random"]["memory_peak_mib"]["median"], 13.5681689484)
        self.assertLess(control["cpu_mean_cores"]["observed_range"][0], 0)
        self.assertGreater(control["cpu_mean_cores"]["observed_range"][1], 0)

    def test_each_block_excluded_once(self):
        result = paired({1: -10, 2: 10, 3: 30})
        self.assertEqual(result["median_omitting"], {"1": 20, "2": 10, "3": 0})
        for bad in ({1: 0}, {1: 1, 2: 3, 3: math.nan}):
            with self.assertRaises(ValueError):
                paired(bad)

    def test_same_window_cannot_count_twice(self):
        w = dict(passed=True, job_uid="repeated")
        row = dict(method="method", block=1, validation_pass=True, windows=[w, w])
        with self.assertRaisesRegex(ValueError, "Invalid holdout"):
            describe([row], "method", ("control",), 3)
