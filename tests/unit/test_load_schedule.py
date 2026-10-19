from __future__ import annotations

import math
import json
import sys
import unittest
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src/optimizer-engine"))
sys.path.insert(0, str(ROOT / "src/load-generator"))
from jvm_load.schedule import TrafficStage, arrivals, percentile


class ScheduleTests(unittest.TestCase):
    def test_all_repository_scenarios_have_valid_distinct_stages(self) -> None:
        files = list((ROOT / "src/load-generator/scenarios").glob("*.json"))
        self.assertEqual(5, len(files))
        for file in files:
            value = json.loads(file.read_text(encoding="utf-8"))
            stages = [TrafficStage.from_dict(stage) for stage in value["stages"]]
            self.assertGreater(value["warmup_s"], 0)
            self.assertEqual(len(stages), len({s.name for s in stages}))
            events = list(arrivals(stages))
            self.assertGreater(len(events), 0)
            self.assertLess(events[-1].offset_s, sum(s.duration_s for s in stages))

    def test_constant_rate_midpoint_schedule(self) -> None:
        stage = TrafficStage("steady", 1, 10, 10)
        samples = list(arrivals([stage]))
        self.assertEqual(10, len(samples))
        self.assertAlmostEqual(0.05, samples[0].offset_s)
        self.assertAlmostEqual(0.95, samples[-1].offset_s)

    def test_inverse_integral_for_increasing_and_decreasing_ramp(self) -> None:
        for start, end in ((10, 100), (100, 10), (10, 10)):
            stage = TrafficStage("ramp", 3, start, end)
            for q in (0, stage.expected_arrivals / 3, stage.expected_arrivals):
                t = stage.time_at_intensity(q)
                integrated = start * t + (end - start) / 6 * t ** 2
                self.assertAlmostEqual(q, integrated, places=10)

    def test_piecewise_schedule_has_no_reset_or_gap(self) -> None:
        stages = [TrafficStage("a", 1, 10, 10), TrafficStage("b", 1, 20, 20)]
        samples = list(arrivals(stages))
        self.assertEqual(30, len(samples))
        self.assertEqual(list(range(30)), [s.sequence for s in samples])
        self.assertAlmostEqual(1.025, samples[10].offset_s)
        self.assertEqual(1, samples[10].stage_index)

    def test_poisson_seed_and_long_run_count(self) -> None:
        stage = TrafficStage("poisson", 100, 100, 100)
        a = list(arrivals([stage], "poisson", 71))
        self.assertEqual(a, list(arrivals([stage], "poisson", 71)))
        self.assertLess(abs(len(a) - 10000), 500)
        self.assertTrue(all(x.offset_s < y.offset_s for x, y in zip(a, a[1:])))

    def test_invalid_inputs_and_budget(self) -> None:
        stage = TrafficStage("steady", 1, 10, 10)
        for kwargs in ({"duration_s": 0}, {"start_rps": math.nan}, {"retain_kib": 1}, {"block_kib": 0}):
            with self.assertRaises(ValueError):
                replace(stage, **kwargs)
        with self.assertRaises(ValueError):
            list(arrivals([stage], max_requests=2))
        with self.assertRaises(ValueError):
            list(arrivals([]))

    def test_percentiles_against_hand_calculation(self) -> None:
        self.assertIsNone(percentile([], 0.95))
        self.assertEqual(5, percentile([5], 0.99))
        self.assertAlmostEqual(95, percentile([0, 100], 0.95))
        self.assertAlmostEqual(2.5, percentile([4, 1, 3, 2], 0.5))
        for values, q in (([math.nan], 0.5), ([1], 2), ([-1], 0.5)):
            with self.assertRaises(ValueError):
                percentile(values, q)


if __name__ == "__main__":
    unittest.main()
