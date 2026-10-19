"""Budgeted PSO, BFO and hybrid maximizers for cheap acquisition evaluations."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Literal

import numpy as np

from .domain import finite, integer
from .surrogate import FloatArray

ScoreFunction = Callable[[FloatArray], FloatArray]
Projection = Callable[[FloatArray], FloatArray]
SearchMethod = Literal["random", "pso", "bfo", "hybrid"]


@dataclass(frozen=True, slots=True)
class SearchOptions:
    method: SearchMethod = "hybrid"
    population: int = 16
    budget: int = 384
    seed: int = 0
    swim_steps: int = 3
    step_size: float = 0.12
    dispersal_probability: float = 0.1

    def __post_init__(self) -> None:
        if self.method not in ("random", "pso", "bfo", "hybrid"):
            raise ValueError("Unknown search method")
        integer("population", self.population, 2)
        integer("budget", self.budget, self.population)
        integer("seed", self.seed, 0)
        integer("swim steps", self.swim_steps)
        finite("step size", self.step_size, 1e-12)
        finite("dispersal probability", self.dispersal_probability)
        if self.dispersal_probability > 1:
            raise ValueError("Dispersal probability must be <= 1")


@dataclass(frozen=True, slots=True)
class SearchResult:
    position: FloatArray
    score: float
    evaluations: int
    best_history: tuple[float, ...]


def maximize(score: ScoreFunction, dimensions: int,
             options: SearchOptions = SearchOptions(), project: Projection | None = None) -> SearchResult:
    integer("dimensions", dimensions)
    rng = np.random.default_rng(options.seed)
    count = 0
    best_score = -float("inf")
    best_position = np.zeros(dimensions, dtype=np.float64)
    history: list[float] = []

    def evaluate(proposed: FloatArray) -> tuple[FloatArray, FloatArray]:
        nonlocal count, best_score, best_position
        points = np.clip(proposed[:options.budget - count], 0, 1)
        if project is not None:
            points = np.asarray([project(p) for p in points], dtype=np.float64)
        if points.ndim != 2 or points.shape[1] != dimensions or not np.all(np.isfinite(points)):
            raise ValueError("Projection must return finite points of the same dimension")
        if np.any(points < 0) or np.any(points > 1):
            raise ValueError("Projection must remain in the unit cube")
        scores = np.asarray(score(points), dtype=np.float64)
        if scores.shape != (len(points),) or not np.all(np.isfinite(scores)):
            raise ValueError("Acquisition must return one finite score per candidate")
        for point, value in zip(points, scores, strict=True):
            count += 1
            if value > best_score:
                best_score, best_position = float(value), point.copy()
            history.append(best_score)
        return points, scores

    positions, fitness = evaluate(rng.random((options.population, dimensions)))
    velocity = rng.uniform(-0.1, 0.1, size=positions.shape)
    personal_positions, personal_scores = positions.copy(), fitness.copy()
    cycle = 0

    def update_personal() -> None:
        improved = fitness > personal_scores
        personal_positions[improved] = positions[improved]
        personal_scores[improved] = fitness[improved]

    while count < options.budget:
        cycle += 1
        if options.method == "random":
            evaluate(rng.random((min(options.population, options.budget - count), dimensions)))
            continue
        if options.method in ("pso", "hybrid"):
            inertia = 0.9 - 0.5 * count / options.budget
            velocity = (inertia * velocity + 1.5 * rng.random(positions.shape) * (personal_positions - positions)
                        + 1.5 * rng.random(positions.shape) * (best_position - positions))
            velocity = np.clip(velocity, -0.25, 0.25)
            points, scores = evaluate(positions + velocity)
            positions[:len(points)], fitness[:len(scores)] = points, scores
            update_personal()
        if count >= options.budget:
            break
        if options.method in ("bfo", "hybrid"):
            direction = rng.normal(size=positions.shape)
            direction /= np.maximum(np.linalg.norm(direction, axis=1, keepdims=True), 1e-15)
            step = options.step_size * (1 - 0.8 * count / options.budget)
            active = np.arange(options.population)
            for _ in range(options.swim_steps):
                if not len(active) or count >= options.budget:
                    break
                points, scores = evaluate(positions[active] + step * direction[active])
                selected = active[:len(points)]
                improved = scores > fitness[selected]
                indices = selected[improved]
                positions[indices], fitness[indices] = points[improved], scores[improved]
                active = indices
                update_personal()
            if cycle % 4 == 0:
                parents = np.argsort(fitness)[::-1][: (options.population + 1) // 2]
                survivors = np.resize(parents, options.population)
                positions, fitness = positions[survivors].copy(), fitness[survivors].copy()
                personal_positions, personal_scores = positions.copy(), fitness.copy()
                velocity = np.zeros_like(positions)
            dispersed = np.flatnonzero(rng.random(options.population) < options.dispersal_probability)
            if len(dispersed) and count < options.budget:
                points, scores = evaluate(rng.random((len(dispersed), dimensions)))
                indices = dispersed[:len(points)]
                positions[indices], fitness[indices] = points, scores
                personal_positions[indices], personal_scores[indices] = points, scores
                velocity[indices] = 0
    return SearchResult(best_position, best_score, count, tuple(history))
