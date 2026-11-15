from __future__ import annotations

import json
import unittest
from pathlib import Path

from jvm_load.runner import ClockSample
from jvm_load.clock_projection import fit_projection


class ClockProjectionTests(unittest.TestCase):
    def test_both_drift_directions_and_bounds(self) -> None:
        for rate in (0.9999, 1.0001):
            samples = [ClockSample(1000 + t * rate, t, t) for t in (0, 500, 1000)]
            projection = fit_projection(samples, max_gap_s=500, residual_budget_s=.001)
            self.assertAlmostEqual(projection.to_utc(750), 1000 + 750 * rate)
            self.assertAlmostEqual(projection.traffic_time_to_utc(1750), 1000 + 750 * rate)
            with self.assertRaisesRegex(ValueError, 'bracketed'):
                projection.to_utc(1001)

    def test_jump_gap_and_read_uncertainty(self) -> None:
        start, end = ClockSample(1000, 0, 0), ClockSample(1002, 2, 2)
        for middle in (ClockSample(1001.08, 1, 1), ClockSample(1001, .92, 1.08)):
            with self.assertRaisesRegex(ValueError, 'residual'):
                fit_projection([start, middle, end], max_gap_s=2, residual_budget_s=.05)
        with self.assertRaisesRegex(ValueError, 'gap'):
            fit_projection([start, ClockSample(1001, 1, 1), end], max_gap_s=.9, residual_budget_s=.05)

    def test_complete_idle_trace(self) -> None:
        root = Path(__file__).resolve().parents[2]
        trace = root / 'docs/evidence/clock-offset-diagnostic/full-780s.jsonl'
        samples = [ClockSample(**json.loads(line)['narrowest']) for line in trace.read_bytes().splitlines()]
        self.assertEqual(781, len(samples))
        projection = fit_projection(samples, max_gap_s=2, residual_budget_s=.05)
        self.assertLess(projection.residual_bound_s, .004)
        self.assertAlmostEqual(projection.to_utc(projection.end.monotonic), projection.end.wall)
