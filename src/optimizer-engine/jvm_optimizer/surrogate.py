"""Exact Gaussian process regression with stable solves and bounded evidence search."""
from __future__ import annotations

import math
from dataclasses import dataclass
from itertools import product
from typing import Literal

import numpy as np
from numpy.typing import ArrayLike, NDArray

from .domain import finite

FloatArray = NDArray[np.float64]
KernelName = Literal["rbf", "matern52"]


def matrix(value: ArrayLike, name: str) -> FloatArray:
    result = np.asarray(value, dtype=np.float64)
    if result.ndim != 2 or min(result.shape) < 1 or not np.all(np.isfinite(result)):
        raise ValueError(f"{name} must be a nonempty finite matrix")
    return result


@dataclass(frozen=True, slots=True)
class GPParameters:
    kernel: KernelName = "matern52"
    length_scale: float = 0.5
    signal_variance: float = 1.0
    noise_variance: float = 0.01
    jitter: float = 1e-9

    def __post_init__(self) -> None:
        if self.kernel not in ("rbf", "matern52"):
            raise ValueError("Unknown covariance kernel")
        for name in ("length_scale", "signal_variance", "jitter"):
            finite(name, getattr(self, name), 1e-15)
        finite("noise_variance", self.noise_variance)


def covariance(left: ArrayLike, right: ArrayLike, p: GPParameters) -> FloatArray:
    a, b = matrix(left, "left"), matrix(right, "right")
    if a.shape[1] != b.shape[1]:
        raise ValueError("Kernel dimensions must match")
    distance2 = np.sum(((a[:, None, :] - b[None, :, :]) / p.length_scale) ** 2, axis=2)
    if p.kernel == "rbf":
        return p.signal_variance * np.exp(-0.5 * distance2)
    r = np.sqrt(np.maximum(distance2, 0))
    root5r = math.sqrt(5) * r
    return p.signal_variance * (1 + root5r + 5 * distance2 / 3) * np.exp(-root5r)


@dataclass(frozen=True, slots=True)
class Posterior:
    mean: FloatArray
    std: FloatArray


class GaussianProcess:
    """Posterior std describes the latent function, unless include_noise=True."""

    def __init__(self, parameters: GPParameters = GPParameters(), standardize: bool = True) -> None:
        self.parameters = parameters
        self.standardize = standardize
        self._x: FloatArray | None = None
        self._cholesky: FloatArray | None = None
        self._alpha: FloatArray | None = None
        self._mean = 0.0
        self._scale = 1.0
        self.log_marginal_likelihood = -math.inf

    def fit(self, x: ArrayLike, y: ArrayLike, tune: bool = False) -> GaussianProcess:
        inputs = matrix(x, "training inputs").copy()
        targets = np.asarray(y, dtype=np.float64)
        if targets.ndim != 1 or len(targets) != len(inputs) or not np.all(np.isfinite(targets)):
            raise ValueError("Targets must be a finite vector matching training rows")
        mean = float(np.mean(targets)) if self.standardize else 0.0
        deviation = float(np.std(targets)) if self.standardize else 1.0
        scale = deviation if deviation > 1e-12 else 1.0
        normalized = (targets - mean) / scale
        candidates = [self.parameters]
        if tune:
            candidates.extend(GPParameters(self.parameters.kernel, length, signal, noise, self.parameters.jitter)
                              for length, signal, noise in product(
                                  (0.15, 0.4, 1.0, 2.5), (0.5, 1.0, 2.0), (0.001, 0.01, 0.1)))
        best: tuple[float, GPParameters, FloatArray, FloatArray] | None = None
        for parameters in candidates:
            kernel = covariance(inputs, inputs, parameters)
            kernel.flat[::len(inputs) + 1] += parameters.noise_variance + parameters.jitter
            try:
                cholesky = np.asarray(np.linalg.cholesky(kernel), dtype=np.float64)
                alpha = np.asarray(np.linalg.solve(cholesky.T, np.linalg.solve(cholesky, normalized)), dtype=np.float64)
            except np.linalg.LinAlgError:
                continue
            evidence = float(-0.5 * normalized @ alpha - np.log(np.diag(cholesky)).sum()
                             - len(inputs) * (0.5 * math.log(2 * math.pi) + math.log(scale)))
            if math.isfinite(evidence) and (best is None or evidence > best[0]):
                best = evidence, parameters, cholesky, alpha
        if best is None:
            raise ArithmeticError("No numerically positive definite GP covariance")
        self.log_marginal_likelihood, self.parameters, self._cholesky, self._alpha = best
        self._x, self._mean, self._scale = inputs, mean, scale
        return self

    def predict(self, x: ArrayLike, include_noise: bool = False) -> Posterior:
        if self._x is None or self._cholesky is None or self._alpha is None:
            raise RuntimeError("GP must be fitted before prediction")
        inputs = matrix(x, "prediction inputs")
        cross = covariance(self._x, inputs, self.parameters)
        projected = np.linalg.solve(self._cholesky, cross)
        variance = self.parameters.signal_variance - np.sum(projected ** 2, axis=0)
        tolerance = 1e-8 * max(1, self.parameters.signal_variance)
        if float(np.min(variance)) < -tolerance:
            raise ArithmeticError("GP posterior has materially negative variance")
        if include_noise:
            variance = variance + self.parameters.noise_variance
        return Posterior(self._mean + self._scale * (cross.T @ self._alpha),
                         self._scale * np.sqrt(np.maximum(variance, 0)))
