from __future__ import annotations

import unittest
from dataclasses import replace

from jvm_load.runner import ClockSample, LoadSummary
from jvm_optimizer.telemetry import MetricScope, PodIdentity, RuntimeWindow, TelemetryError, WindowPolicy
from jvm_optimizer.telemetry import traffic_runtime_bounds


class TrafficClockTests(unittest.TestCase):
    def test_original_window_rejects_mixed_clock_timestamps(self) -> None:
        pod = PodIdentity('target-a', '11111111-1111-4111-8111-111111111111',
                          'jvm-a', 'containerd://1111111111111111')
        scope = MetricScope('jvm-opt', 'target', (pod,), 1)
        load = LoadSummary('measure', 1794142430.6909218, 1794142550.6909218, 1794142550.6938264,
                           48000, 48000, 48000, 0, 0, 34.089, 55.885, 400, 400, 0, 1, 32)
        window = RuntimeWindow(1794141790.4817882, 1794142550.6922581, (pod,), (pod,), 0, 0)
        with self.assertRaisesRegex(TelemetryError, 'do not bracket'):
            window.validate(scope, load)

        # Model one possible cause: the epoch clock lost ~2 ms across the run.
        # These monotonic reads are synthetic, as the old log has none.
        start = ClockSample(1794141790.5, 100.0, 100.000001)
        end_mono = start.monotonic + (load.drain_end_at - start.wall) + 0.0005
        end = ClockSample(1794142550.6922, end_mono, end_mono + 0.000001)
        lower, upper = traffic_runtime_bounds(start, end, WindowPolicy())
        projected = replace(window, observed_before=lower, observed_after=upper)
        projected.validate(scope, load)
        with self.assertRaisesRegex(TelemetryError, 'do not bracket'):
            projected.validate(scope, replace(load, drain_end_at=upper + 0.0001))
        with self.assertRaisesRegex(TelemetryError, 'identity changed'):
            replace(projected, after=(replace(pod, jvm_run_id='new-jvm'),)).validate(scope, load)

    def test_large_shift_or_uncertain_reads_rejected_in_either_direction(self) -> None:
        start = ClockSample(1000.0, 100.0, 100.001)
        for wall in (1759.8, 1760.2):
            with self.subTest(wall=wall), self.assertRaisesRegex(TelemetryError, 'offset change bound'):
                traffic_runtime_bounds(start, ClockSample(wall, 860.0, 860.001), WindowPolicy())
        with self.assertRaisesRegex(TelemetryError, 'offset change bound'):
            traffic_runtime_bounds(start, ClockSample(1760.0, 860.0, 860.1), WindowPolicy())
        with self.assertRaisesRegex(ValueError, 'overlap'):
            traffic_runtime_bounds(start, ClockSample(1760.0, 100.0, 100.002), WindowPolicy())

    def test_grid_dependent_budget_and_unshifted_bounds(self) -> None:
        start = ClockSample(1000.0, 100.0, 100.002)
        end = ClockSample(1120.0, 220.0, 220.002)
        self.assertAlmostEqual(start.offset_change_bound(end), 0.002)
        self.assertAlmostEqual(traffic_runtime_bounds(start, end, WindowPolicy())[1], 1119.999)
        with self.assertRaisesRegex(TelemetryError, 'offset change bound'):
            traffic_runtime_bounds(start, end, WindowPolicy(step_s=0.006))
