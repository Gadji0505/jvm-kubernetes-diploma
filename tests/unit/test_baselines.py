from __future__ import annotations

import sys
import unittest
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src/optimizer-engine"))
from jvm_optimizer.baselines import run_direct
from jvm_optimizer.domain import Configuration, Measurement
from jvm_optimizer.search import SearchOptions
from test_domain import MEASUREMENT


class BaselineTests(unittest.TestCase):
    def test_equal_physical_budgets_for_all_search_methods(self) -> None:
        # An explicitly analytic fixture, not a claim about measured JVM behavior.
        for method in ("random", "pso", "bfo", "hybrid"):
            calls: list[Configuration] = []

            def evaluator(config: Configuration) -> Measurement:
                calls.append(config)
                latency = 40 + 30000 / config.cpu_limit_m
                return replace(MEASUREMENT, latency_p95_ms=latency, latency_p99_ms=latency * 1.1)

            result = run_direct(evaluator, SearchOptions(method=method, population=4, budget=21, seed=5))
            with self.subTest(method=method):
                self.assertEqual(21, len(calls))
                self.assertEqual(21, len(result.trials))
                expected = min((t.assessment.objective for t in result.trials if t.assessment.feasible), default=None)
                self.assertEqual(expected, result.best_feasible.assessment.objective if result.best_feasible else None)

    def test_missing_data_cannot_win(self) -> None:
        result = run_direct(lambda c: replace(MEASUREMENT, coverage_fraction=0.1),
                            SearchOptions(population=2, budget=4))
        self.assertIsNone(result.best_feasible)

    def test_real_evaluator_exception_is_not_fabricated_as_cost(self) -> None:
        def evaluator(config: Configuration) -> Measurement:
            raise ConnectionError("measurement backend unavailable")

        with self.assertRaises(ConnectionError):
            run_direct(evaluator, SearchOptions(population=2, budget=4))


if __name__ == "__main__":
    unittest.main()
