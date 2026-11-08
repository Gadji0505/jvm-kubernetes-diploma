from __future__ import annotations

import math
import unittest

from research.cpu_followup_results import TREATMENTS, contrasts, statistics_by_treatment


class CpuFollowupResultsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.rows = [
            dict(ordinal=(block - 1) * 4 + index, block=block, warmup_s=warmup, cpu_limit_m=cpu,
                 p95_ms=float(index * block), outcome='accepted')
            for block in range(1, 6)
            for index, (warmup, cpu) in enumerate(TREATMENTS, start=1)
        ]

    def test_frozen_contrast_directions_and_intervals(self) -> None:
        comparisons = contrasts(self.rows, (1, 2, 3, 4, 5))
        for comparison, expected in zip(comparisons, (2.0, 4 / 3, 3.0, 2.0), strict=True):
            self.assertAlmostEqual(comparison['geometric_ratio'], expected)
            self.assertEqual(comparison['n'], 5)
            self.assertTrue(all(math.isclose(value, expected) for value in comparison['nominal_ci95']))
        self.assertTrue(all(c['nominal_ci95'] is None for c in contrasts(self.rows, (2, 3, 4, 5))))

    def test_rejection_kept_and_missing_pair_explicit(self) -> None:
        self.rows[0]['outcome'] = 'slo_rejected'
        self.rows[4]['outcome'] = 'faulted'
        del self.rows[4]['p95_ms']
        group = statistics_by_treatment(self.rows)[0]
        self.assertEqual(group['values_ms'], [1.0, 3.0, 4.0, 5.0])
        comparison = contrasts(self.rows, (1, 2, 3, 4, 5))[0]
        self.assertEqual(comparison['pairs'][0]['denominator_outcome'], 'slo_rejected')
        self.assertEqual(comparison['pairs'][0]['ratio'], 2.0)
        self.assertIsNone(comparison['pairs'][1]['ratio'])
        self.assertEqual(comparison['n'], 4)
        self.assertIsNone(comparison['nominal_ci95'])
