from __future__ import annotations

import math
import random
import sys
import unittest
from dataclasses import asdict, replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src/optimizer-engine"))
from jvm_optimizer.domain import Axis, Configuration, LoadContext, Measurement, SearchSpace
from jvm_optimizer.objective import ObjectivePolicy, SLO, assess, pareto_indices

CONFIG = Configuration(256, 512, 500, 1000, 512, 1024)
MEASUREMENT = Measurement(
    started_at=1000, ended_at=1060, scheduled=1000, started=1000,
    succeeded=1000, failed=0, dropped=0, latency_p95_ms=100, latency_p99_ms=150,
    cpu_mean_cores=0.3, memory_peak_mib=600, heap_peak_mib=400,
    gc_pause_p99_ms=20, throttled_fraction=0.01, coverage_fraction=1, max_staleness_s=2,
)


class DomainTests(unittest.TestCase):
    def test_roundtrip_configuration(self) -> None:
        self.assertEqual(CONFIG, Configuration.from_dict(CONFIG.to_dict()))

    def test_wrong_dictionary_schema(self) -> None:
        with self.assertRaises(ValueError):
            Configuration.from_dict({"xms_mib": 10})

    def test_integer_units_and_relations(self) -> None:
        cases = {"xms_mib": 1024, "xmx_mib": 1024, "cpu_request_m": 1500,
                 "memory_request_mib": 2048, "cpu_limit_m": 0,
                 "xms_mib_float": 1.5, "xms_mib_bool": True}
        for name, value in cases.items():
            with self.subTest(name=name), self.assertRaises(ValueError):
                replace(CONFIG, **{name.split("_float")[0].split("_bool")[0]: value})

    def test_axis_alignment(self) -> None:
        with self.assertRaises(ValueError):
            Axis(1, 10, 2)
        with self.assertRaises(ValueError):
            Axis(2, 1, 1)
        self.assertEqual(1, Axis(1, 1, 1).nearest(100))
        self.assertEqual(64, Axis(64, 256, 64).nearest(70))

    def test_discrete_space_roundtrip(self) -> None:
        space = SearchSpace()
        self.assertEqual(CONFIG, space.decode(space.encode(CONFIG)))

    def test_decoding_projects_coupled_constraints(self) -> None:
        space = SearchSpace()
        rng = random.Random(71)
        for _ in range(1000):
            config = space.decode([rng.random() for _ in range(6)])
            space.validate(config)
            self.assertLessEqual(config.xmx_mib + 128, config.memory_limit_mib)
            self.assertEqual(config, space.decode(space.encode(config)))

    def test_invalid_normalized_vectors(self) -> None:
        for vector in ([0] * 5, [2] * 6, [-0.1] * 6, [math.nan] * 6, [True] * 6):
            with self.subTest(vector=vector), self.assertRaises(ValueError):
                SearchSpace().decode(vector)

    def test_native_reserve_is_explicit(self) -> None:
        with self.assertRaises(ValueError):
            SearchSpace(native_reserve_mib=300)
        with self.assertRaises(ValueError):
            SearchSpace().validate(Configuration(128, 320, 100, 100, 256, 384))

    def test_unaligned_configuration_rejected(self) -> None:
        with self.assertRaises(ValueError):
            SearchSpace().validate(replace(CONFIG, xms_mib=257))

    def test_load_context(self) -> None:
        context = LoadContext(100, 64, 1000)
        self.assertAlmostEqual(math.log(101), context.features()[0])
        for kwargs in ({"arrival_rps": 0}, {"allocation_kib": math.inf}, {"cpu_iterations": -1}):
            with self.assertRaises(ValueError):
                replace(context, **kwargs)


class ObjectiveTests(unittest.TestCase):
    def test_measurement_serialization_requires_exact_schema(self) -> None:
        self.assertEqual(MEASUREMENT, Measurement.from_dict(asdict(MEASUREMENT)))
        with self.assertRaises(ValueError):
            Measurement.from_dict({"started_at": 0})

    def test_hand_computed_scalarization(self) -> None:
        result = assess(CONFIG, MEASUREMENT)
        self.assertTrue(result.feasible)
        self.assertEqual((), result.reasons)
        self.assertAlmostEqual(0.5, result.objective)  # .4*.5 + .4*.5 + .2*.5

    def test_exact_slo_boundary_is_feasible(self) -> None:
        self.assertTrue(assess(CONFIG, replace(MEASUREMENT, latency_p95_ms=200, latency_p99_ms=200)).feasible)

    def test_resource_budget_uses_requests_not_usage(self) -> None:
        a = assess(CONFIG, MEASUREMENT)
        b = assess(CONFIG, replace(MEASUREMENT, cpu_mean_cores=0.1, memory_peak_mib=300))
        self.assertEqual(a.objective, b.objective)

    def test_latency_and_error_constraints(self) -> None:
        m = replace(MEASUREMENT, succeeded=950, failed=50, latency_p95_ms=300, latency_p99_ms=400)
        result = assess(CONFIG, m)
        self.assertTrue(result.data_valid)
        self.assertFalse(result.feasible)
        self.assertEqual(("latency_slo", "error_slo", "completion_slo"), result.reasons)

    def test_dropped_arrivals_cannot_hide_overload(self) -> None:
        m = replace(MEASUREMENT, scheduled=2000, dropped=1000)
        self.assertEqual(0, m.error_fraction)
        self.assertFalse(assess(CONFIG, m).feasible)

    def test_missing_or_stale_data_blocks_acceptance(self) -> None:
        for kwargs in ({"coverage_fraction": 0.8}, {"max_staleness_s": 31},
                       {"ended_at": 1010}, {"scheduled": 0, "started": 0, "succeeded": 0}):
            with self.subTest(kwargs=kwargs):
                result = assess(CONFIG, replace(MEASUREMENT, **kwargs))
                self.assertFalse(result.data_valid)
                self.assertFalse(result.feasible)

    def test_restart_and_oom_are_not_feasible(self) -> None:
        for kwargs in ({"restarts": 1}, {"oom_kills": 1}):
            self.assertFalse(assess(CONFIG, replace(MEASUREMENT, **kwargs)).feasible)

    def test_input_validation(self) -> None:
        invalid = ({"latency_p95_ms": math.nan}, {"cpu_mean_cores": None},
                   {"coverage_fraction": 1.1}, {"failed": 1}, {"started": -1},
                   {"ended_at": 1000}, {"latency_p99_ms": 99}, {"restarts": True})
        for kwargs in invalid:
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                replace(MEASUREMENT, **kwargs)

    def test_slo_policy_validation(self) -> None:
        for kwargs in ({"error_fraction": 2}, {"min_started": 0}, {"latency_p95_ms": 0}):
            with self.assertRaises(ValueError):
                SLO(**kwargs)
        with self.assertRaises(ValueError):
            ObjectivePolicy(cpu_weight=1)

    def test_pareto_front_independent_example(self) -> None:
        self.assertEqual((0, 1, 3), pareto_indices([(1, 3), (3, 1), (4, 4), (1, 3)]))
        self.assertEqual((), pareto_indices([]))
        for points in ([[]], [[1], [1, 2]], [[math.nan]]):
            with self.assertRaises(ValueError):
                pareto_indices(points)


if __name__ == "__main__":
    unittest.main()
