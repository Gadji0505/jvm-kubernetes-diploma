from __future__ import annotations

import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src/optimizer-engine"))
from jvm_optimizer.domain import SearchSpace
from jvm_optimizer.search import SearchOptions, maximize


class SearchTests(unittest.TestCase):
    def test_budget_and_historical_monotonicity(self) -> None:
        for method in ("random", "pso", "bfo", "hybrid"):
            calls: list[int] = []

            def sphere(points: np.ndarray) -> np.ndarray:
                calls.append(len(points))
                return -np.sum((points - 0.3) ** 2, axis=1)

            result = maximize(sphere, 3, SearchOptions(method=method, budget=317, seed=42))
            with self.subTest(method=method):
                self.assertEqual(317, sum(calls))
                self.assertEqual(317, result.evaluations)
                self.assertEqual(317, len(result.best_history))
                self.assertTrue(np.all(np.diff(result.best_history) >= 0))
                self.assertGreater(result.score, -0.05)
                self.assertAlmostEqual(result.score, -float(np.sum((result.position - 0.3) ** 2)))

    def test_hybrid_is_seed_reproducible(self) -> None:
        score = lambda x: -np.sum((x - 0.7) ** 2, axis=1)
        a = maximize(score, 2, SearchOptions(seed=73))
        b = maximize(score, 2, SearchOptions(seed=73))
        np.testing.assert_array_equal(a.position, b.position)
        self.assertEqual(a.best_history, b.best_history)

    def test_projection_respects_real_resource_constraints(self) -> None:
        space = SearchSpace()
        visited = []

        def project(point: np.ndarray) -> np.ndarray:
            config = space.decode(point.tolist())
            visited.append(config)
            return np.asarray(space.encode(config))

        result = maximize(lambda x: -np.sum(x, axis=1), 6, SearchOptions(budget=83), project)
        self.assertEqual(83, len(visited))
        space.validate(space.decode(result.position.tolist()))

    def test_bad_acquisition_and_projection_fail(self) -> None:
        with self.assertRaises(ValueError):
            maximize(lambda x: np.full(len(x), np.nan), 2)
        with self.assertRaises(ValueError):
            maximize(lambda x: np.ones(1), 2)
        with self.assertRaises(ValueError):
            maximize(lambda x: np.ones(len(x)), 2, project=lambda x: x + 2)

    def test_invalid_options(self) -> None:
        for kwargs in ({"population": 1}, {"budget": 2}, {"dispersal_probability": 2}, {"seed": -1}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                SearchOptions(**kwargs)


if __name__ == "__main__":
    unittest.main()
