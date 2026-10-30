"""Design invariants only; planned counts are not measured performance."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))
from warmup_schedule import build


class WarmupScheduleTests(unittest.TestCase):
    def test_balanced_unique_complete_blocks(self):
        runs = build()
        self.assertEqual(30, len(runs))
        self.assertEqual(30, len({r.session for r in runs}))
        self.assertEqual(list(range(1, 31)), [r.ordinal for r in runs])
        for block in range(1, 6):
            selected = [r for r in runs if r.block == block]
            self.assertEqual({(p, w) for p in ('CPU', 'ALLOCATION') for w in (40, 80, 160)},
                {(r.workload, r.warmup_s) for r in selected})
            for profile in ('CPU', 'ALLOCATION'):
                self.assertEqual(1, len({r.traffic_seed for r in selected if r.workload == profile}))

    def test_reproducible_but_seed_changes_order(self):
        self.assertEqual(build(), build())
        self.assertNotEqual([(r.workload, r.warmup_s) for r in build()],
            [(r.workload, r.warmup_s) for r in build(79032)])

    def test_physical_counts_and_fixed_feasible_pilot_profiles(self):
        runs = build()
        self.assertEqual(1380000, sum(r.scheduled_arrivals for r in runs))
        self.assertEqual(540000, sum(r.arrival_rps * 60 for r in runs))
        for run in runs:
            self.assertEqual((400, 0, 2000000) if run.workload == 'CPU' else (200, 16384, 0),
                (run.arrival_rps, run.allocation_kib, run.cpu_iterations))

    def test_invalid_seed_cannot_silently_change_design(self):
        for seed in (-1, True, 1.5):
            with self.assertRaises(ValueError):
                build(seed)
