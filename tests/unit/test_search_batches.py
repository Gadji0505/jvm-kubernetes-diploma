from __future__ import annotations

import asyncio
import json
import sys
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src/optimizer-engine'))
from jvm_optimizer.domain import SearchSpace
from jvm_optimizer.search import SearchOptions, SearchResult, maximize, search_batches


class SearchBatchTests(unittest.TestCase):
    def test_all_methods_match_original_pre_refactor_trace(self) -> None:
        # Archived deterministic mathematical fixtures, never JVM measurements.
        original = json.loads((ROOT / 'tests/fixtures/search_before_batch_refactor.json').read_text())
        space = SearchSpace()
        for run in original['runs']:
            rows: list[list[float]] = []

            def score(points: np.ndarray) -> np.ndarray:
                rows.extend(points.tolist())
                return -np.sum((points - np.array([.1, .2, .3, .4, .5, .6])) ** 2, axis=1)

            result = maximize(score, 6, SearchOptions(**run['options']),
                              lambda p: np.asarray(space.encode(space.decode(p.tolist()))))
            with self.subTest(method=run['method']):
                np.testing.assert_allclose(rows, run['points'], rtol=0, atol=1e-14)
                np.testing.assert_allclose(result.position, run['best_position'], rtol=0, atol=1e-14)
                np.testing.assert_allclose(result.best_history, run['history'], rtol=0, atol=1e-14)
                self.assertAlmostEqual(result.score, run['best_score'], places=14)
                self.assertEqual(37, result.evaluations)

    def test_invalid_feedback_cannot_advance_or_return_a_result(self) -> None:
        cases = ('missing_row', 'bad_dimensions', 'outside', 'nan_point', 'missing_score', 'nan_score')
        for case in cases:
            process = search_batches(3, SearchOptions(population=4, budget=9))
            points = next(process)
            scores = np.zeros(4)
            if case == 'missing_row':
                points = points[:-1]
            elif case == 'bad_dimensions':
                points = points[:, :-1]
            elif case == 'outside':
                points[0, 0] = 1.1
            elif case == 'nan_point':
                points[0, 0] = np.nan
            elif case == 'missing_score':
                scores = scores[:-1]
            else:
                scores[0] = np.nan
            with self.subTest(case=case), self.assertRaises(ValueError):
                process.send((points, scores))
            self.assertIsNone(process.gi_frame)

    def test_feedback_arrays_are_owned_after_acceptance(self) -> None:
        options = SearchOptions(method='hybrid', population=4, budget=23, seed=19)

        def drive(mutate: bool) -> tuple[list[list[float]], SearchResult]:
            process = search_batches(2, options)
            points = next(process)
            seen: list[list[float]] = []
            while True:
                projected = np.round(points * 4) / 4
                scores = -np.sum((projected - .2) ** 2, axis=1)
                seen.extend(projected.tolist())
                try:
                    points = process.send((projected, scores))
                except StopIteration as finished:
                    self.assertIsInstance(finished.value, SearchResult)
                    return seen, finished.value
                if mutate:
                    projected[:] = 1
                    scores[:] = 100

        expected, left = drive(False)
        actual, right = drive(True)
        np.testing.assert_array_equal(actual, expected)
        np.testing.assert_array_equal(right.position, left.position)
        self.assertEqual(right.best_history, left.best_history)

    def test_only_completed_feedback_consumes_exact_truncated_budget(self) -> None:
        process = search_batches(2, SearchOptions(method='random', population=4, budget=9))
        first = next(process)
        self.assertEqual((4, 2), first.shape)
        second = process.send((first, np.arange(4, dtype=float)))
        self.assertEqual((4, 2), second.shape)
        last = process.send((second, np.arange(4, dtype=float)))
        self.assertEqual((1, 2), last.shape)
        with self.assertRaises(StopIteration) as finished:
            process.send((last, np.array([10.])))
        result = finished.exception.value
        self.assertEqual(9, result.evaluations)
        self.assertEqual(9, len(result.best_history))
        self.assertEqual(10, result.score)


class AsyncSearchBatchTests(unittest.IsolatedAsyncioTestCase):
    async def test_caller_can_await_each_row_without_prefetching_evaluations(self) -> None:
        # Analytic feedback tests scheduling; no synthetic JVM measurement.
        for method in ('random', 'pso', 'bfo', 'hybrid'):
            options = SearchOptions(method=method, population=4, budget=19, seed=37)
            completed: list[list[float]] = []
            process = search_batches(2, options)
            points = next(process)
            while True:
                self.assertLess(len(completed), 19)
                projected = np.empty_like(points)
                scores = np.empty(len(points))
                for index, point in enumerate(points):
                    await asyncio.sleep(0)
                    projected[index] = np.round(point * 8) / 8
                    completed.append(projected[index].tolist())
                    scores[index] = -np.sum((projected[index] - .3) ** 2)
                try:
                    points = process.send((projected, scores))
                except StopIteration as finished:
                    result = finished.value
                    break
            with self.subTest(method=method):
                self.assertEqual(19, len(completed))
                self.assertEqual(19, result.evaluations)
                self.assertAlmostEqual(max(-sum((x - .3) ** 2 for x in p) for p in completed), result.score)


if __name__ == '__main__':
    unittest.main()
