from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src/optimizer-engine"))
from jvm_optimizer.surrogate import GPParameters, GaussianProcess, Posterior, covariance
from jvm_optimizer.acquisition import (
    confidence_bound, constrained_ei, expected_improvement, normal_cdf, probability_feasible,
)


class GPTests(unittest.TestCase):
    def test_kernel_values_from_definition(self) -> None:
        for kernel in ("rbf", "matern52"):
            p = GPParameters(kernel=kernel, length_scale=2, signal_variance=3)
            actual = covariance([[0]], [[0], [2]], p)
            expected = 3 * math.exp(-0.5) if kernel == "rbf" else 3 * (1 + math.sqrt(5) + 5 / 3) * math.exp(-math.sqrt(5))
            np.testing.assert_allclose(actual, [[3, expected]], rtol=1e-13)

    def test_one_observation_analytic_posterior(self) -> None:
        p = GPParameters(kernel="rbf", length_scale=1, signal_variance=2, noise_variance=0.25)
        gp = GaussianProcess(p, standardize=False).fit([[0]], [3])
        prediction = gp.predict([[0], [1]])
        denominator = 2.25 + p.jitter
        k = np.array([2, 2 * math.exp(-0.5)])
        np.testing.assert_allclose(prediction.mean, k * 3 / denominator)
        np.testing.assert_allclose(prediction.std ** 2, 2 - k ** 2 / denominator)
        noisy = gp.predict([[1]], include_noise=True)
        self.assertAlmostEqual(prediction.std[1] ** 2 + 0.25, noisy.std[0] ** 2)

    def test_two_observation_analytic_symmetric_case(self) -> None:
        p = GPParameters(kernel="rbf", length_scale=1, noise_variance=0)
        gp = GaussianProcess(p, standardize=False).fit([[-1], [1]], [-1, 1])
        midpoint = gp.predict([[0]])
        self.assertAlmostEqual(0, midpoint.mean[0], places=12)
        expected_var = 1 - 2 * math.exp(-1) / (1 + p.jitter + math.exp(-2))
        self.assertAlmostEqual(expected_var, midpoint.std[0] ** 2)

    def test_standardized_posterior_affine_equivariance(self) -> None:
        x, y = [[0], [0.5], [1]], np.array([1, 2, 4])
        a = GaussianProcess().fit(x, y).predict([[0.25], [0.75]])
        b = GaussianProcess().fit(x, 5 + 3 * y).predict([[0.25], [0.75]])
        np.testing.assert_allclose(b.mean, 5 + 3 * a.mean)
        np.testing.assert_allclose(b.std, 3 * a.std)

    def test_repeated_noisy_inputs_are_stable(self) -> None:
        gp = GaussianProcess().fit([[0], [0], [0]], [1, 1.1, 0.9], tune=True)
        result = gp.predict([[0], [1]])
        self.assertTrue(np.all(np.isfinite(result.std)))
        self.assertLess(result.std[0], result.std[1])

    def test_evidence_tuning_does_not_worsen_original(self) -> None:
        x = np.linspace(0, 1, 12)[:, None]
        y = np.sin(6 * x[:, 0])
        baseline = GaussianProcess().fit(x, y)
        tuned = GaussianProcess().fit(x, y, tune=True)
        self.assertGreaterEqual(tuned.log_marginal_likelihood, baseline.log_marginal_likelihood - 1e-12)
        self.assertLess(float(np.max(np.abs(tuned.predict(x).mean - y))), 0.1)

    def test_covariance_is_positive_definite_for_distinct_points(self) -> None:
        x = np.random.default_rng(92).random((12, 3))
        for kernel in ("rbf", "matern52"):
            k = covariance(x, x, GPParameters(kernel=kernel))
            np.testing.assert_allclose(k, k.T)
            self.assertGreater(float(np.linalg.eigvalsh(k).min()), 0)

    def test_transactional_fit_copies_inputs(self) -> None:
        x = np.array([[0.0], [1.0]])
        gp = GaussianProcess().fit(x, [1, 2])
        before = gp.predict([[0.5]]).mean.copy()
        x[:] = 100
        with self.assertRaises(ValueError):
            gp.fit([[0]], [math.nan])
        np.testing.assert_array_equal(before, gp.predict([[0.5]]).mean)

    def test_invalid_training_and_prediction(self) -> None:
        with self.assertRaises(RuntimeError):
            GaussianProcess().predict([[0]])
        for x, y in (([], []), ([[0]], []), ([[math.nan]], [1]), ([[0]], [[1]])):
            with self.subTest(x=x), self.assertRaises(ValueError):
                GaussianProcess().fit(x, y)
        with self.assertRaises(ValueError):
            GPParameters(noise_variance=-1)
        with self.assertRaises(ValueError):
            GaussianProcess().fit([[0]], [1]).predict([[1, 2]])


class AcquisitionTests(unittest.TestCase):
    def test_standard_normal_reference_values(self) -> None:
        np.testing.assert_allclose(normal_cdf([0, 1.95996398454, -1.95996398454]), [0.5, 0.975, 0.025], atol=1e-12)

    def test_ei_at_incumbent(self) -> None:
        result = expected_improvement([1], [2], incumbent=1, exploration=0)
        self.assertAlmostEqual(2 / math.sqrt(2 * math.pi), result[0])

    def test_deterministic_acquisition_limits(self) -> None:
        np.testing.assert_array_equal(expected_improvement([0, 1, 2], [0, 0, 0], 1, 0), [1, 0, 0])
        np.testing.assert_array_equal(probability_feasible([-1, 0, 1], [0, 0, 0]), [1, 1, 0])
        np.testing.assert_array_equal(confidence_bound([2], [0.5], 2), [-1])

    def test_joint_constraints_and_feasibility_first(self) -> None:
        objective = Posterior(np.array([0.0]), np.array([1.0]))
        constraint = Posterior(np.array([0.0]), np.array([1.0]))
        self.assertAlmostEqual(0.25, constrained_ei(objective, [constraint, constraint], None)[0])
        self.assertAlmostEqual(0.25 / math.sqrt(2 * math.pi),
                               constrained_ei(objective, [constraint, constraint], 0, 0)[0])

    def test_uncertainty_rewards_exploration(self) -> None:
        scores = expected_improvement([1, 1], [0.1, 1], 0.5, 0)
        self.assertGreater(scores[1], scores[0])

    def test_invalid_moments(self) -> None:
        for mu, sigma in (([1], [-1]), ([1], [math.nan]), ([1, 2], [1])):
            with self.assertRaises(ValueError):
                expected_improvement(mu, sigma, 1)
        with self.assertRaises(ValueError):
            normal_cdf([math.nan])


if __name__ == "__main__":
    unittest.main()
