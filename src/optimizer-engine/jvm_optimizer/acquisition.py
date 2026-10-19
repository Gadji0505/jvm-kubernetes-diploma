"""Acquisition utilities. Every returned score is maximized by the searcher."""
from __future__ import annotations

import math
from typing import Sequence

import numpy as np
from numpy.typing import ArrayLike

from .domain import finite
from .surrogate import FloatArray, Posterior


def _moments(mean: ArrayLike, std: ArrayLike) -> tuple[FloatArray, FloatArray]:
    mu, sigma = np.asarray(mean, dtype=np.float64), np.asarray(std, dtype=np.float64)
    if mu.shape != sigma.shape or not np.all(np.isfinite(mu)) or not np.all(np.isfinite(sigma)):
        raise ValueError("Mean and std must be finite with matching shapes")
    if np.any(sigma < 0):
        raise ValueError("Standard deviations cannot be negative")
    return mu, sigma


def normal_cdf(value: ArrayLike) -> FloatArray:
    z = np.asarray(value, dtype=np.float64)
    if np.any(np.isnan(z)):
        raise ValueError("Normal CDF does not accept NaN")
    return np.fromiter((0.5 * math.erfc(-float(v) / math.sqrt(2)) for v in z.flat),
                       dtype=np.float64, count=z.size).reshape(z.shape)


def expected_improvement(mean: ArrayLike, std: ArrayLike, incumbent: float,
                         exploration: float = 0.01) -> FloatArray:
    mu, sigma = _moments(mean, std)
    finite("incumbent", incumbent, -math.inf)
    finite("exploration", exploration)
    delta = incumbent - mu - exploration
    nonzero = sigma > 1e-15
    z = np.divide(delta, sigma, out=np.zeros_like(delta), where=nonzero)
    density = np.exp(-0.5 * z ** 2) / math.sqrt(2 * math.pi)
    result = delta * normal_cdf(z) + sigma * density
    return np.maximum(np.where(nonzero, result, np.maximum(delta, 0)), 0)


def confidence_bound(mean: ArrayLike, std: ArrayLike, kappa: float = 2.0) -> FloatArray:
    mu, sigma = _moments(mean, std)
    finite("kappa", kappa)
    return -mu + kappa * sigma


def probability_feasible(mean: ArrayLike, std: ArrayLike) -> FloatArray:
    mu, sigma = _moments(mean, std)
    nonzero = sigma > 1e-15
    z = np.divide(-mu, sigma, out=np.zeros_like(mu), where=nonzero)
    return np.where(nonzero, normal_cdf(z), (mu <= 0).astype(np.float64))


def joint_feasibility(posteriors: Sequence[Posterior], size: int) -> FloatArray:
    result = np.ones(size, dtype=np.float64)
    for posterior in posteriors:
        probability = probability_feasible(posterior.mean, posterior.std)
        if probability.shape != (size,):
            raise ValueError("Constraint posterior size does not match candidates")
        result *= probability
    return result


def constrained_ei(objective: Posterior, constraints: Sequence[Posterior],
                   incumbent: float | None, exploration: float = 0.01) -> FloatArray:
    if objective.mean.ndim != 1:
        raise ValueError("Candidate posterior must be a vector")
    feasibility = joint_feasibility(constraints, len(objective.mean))
    if incumbent is None:
        return feasibility  # Before a feasible observation: seek a feasible region.
    return feasibility * expected_improvement(objective.mean, objective.std, incumbent, exploration)
