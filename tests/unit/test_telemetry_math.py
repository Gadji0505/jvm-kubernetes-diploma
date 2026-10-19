from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for directory in (".tools/python", "src/optimizer-engine", "src/load-generator"):
    sys.path.insert(0, str(ROOT / directory))
from jvm_optimizer.telemetry import MetricScope, PodIdentity, TelemetryError, WindowPolicy, histogram_quantile


class TelemetryMathTests(unittest.TestCase):
    def test_classic_histogram_hand_computed_quantiles(self) -> None:
        buckets = {1.0: 2.0, 2.0: 4.0, math.inf: 4.0}
        self.assertEqual(1, histogram_quantile(buckets, 0.5))
        self.assertEqual(1.5, histogram_quantile(buckets, 0.75))
        self.assertEqual(2, histogram_quantile(buckets, 1))
        self.assertEqual(0, histogram_quantile({1: 0, math.inf: 0}, 0.99))

    def test_infinite_tail_matches_prometheus_convention(self) -> None:
        self.assertEqual(2, histogram_quantile({1: 1, 2: 2, math.inf: 10}, 0.99))

    def test_malformed_histograms_fail(self) -> None:
        for buckets in ({1: 1}, {1: 2, math.inf: 1}, {0: 0, math.inf: 1}, {1: -1, math.inf: 1}, {math.nan: 1, math.inf: 1}):
            with self.subTest(buckets=buckets), self.assertRaises((TelemetryError, ValueError)):
                histogram_quantile(buckets, 0.99)

    def test_scope_does_not_accept_unverifiable_identity(self) -> None:
        pod = PodIdentity("target-0", "00000000-0000-0000-0000-000000000001", "run-one", "containerd://" + "a" * 64)
        scope = MetricScope("research", "target", (pod,), 1)
        self.assertIn('job="target"', scope.selector(True))
        self.assertIn('job="kubelet-cadvisor"', scope.selector(False))
        self.assertIn("jvm_run_id", scope.selector(True))
        with self.assertRaises(ValueError):
            MetricScope("research", "target", (pod, pod), 1)
        with self.assertRaises(ValueError):
            PodIdentity("bad name", pod.uid, pod.jvm_run_id, pod.container_id)
        with self.assertRaises(ValueError):
            WindowPolicy(alignment_tolerance_s=3)


if __name__ == "__main__":
    unittest.main()
