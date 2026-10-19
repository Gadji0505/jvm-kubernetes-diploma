"""Direct-search baselines: every score consumes one physical evaluation."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

import numpy as np

from .domain import Configuration, Measurement, SearchSpace
from .objective import Assessment, ObjectivePolicy, SLO, assess
from .search import SearchOptions, maximize
from .surrogate import FloatArray


@dataclass(frozen=True, slots=True)
class Evaluation:
    configuration: Configuration
    measurement: Measurement
    assessment: Assessment


@dataclass(frozen=True, slots=True)
class BaselineResult:
    trials: tuple[Evaluation, ...]
    best_feasible: Evaluation | None


def run_direct(evaluate: Callable[[Configuration], Measurement],
               options: SearchOptions, space: SearchSpace = SearchSpace(),
               slo: SLO = SLO(), policy: ObjectivePolicy = ObjectivePolicy()) -> BaselineResult:
    """Sequential physical calls; no metric cache and no concurrent host contention.

    Exceptions from execution propagate to the experiment runner. They must not be
    replaced by a fabricated measurement. Runner failure accounting is separate.
    """
    trials: list[Evaluation] = []

    def score(points: FloatArray) -> FloatArray:
        scores: list[float] = []
        for point in points:
            config = space.decode(point.tolist())
            measurement = evaluate(config)
            result = assess(config, measurement, slo, policy)
            trials.append(Evaluation(config, measurement, result))
            if not result.data_valid:
                scores.append(-1e6)
            elif result.feasible:
                scores.append(-result.objective / (1 + result.objective))
            else:
                scores.append(-1 - sum(max(0, c) for c in result.constraints))
        return np.asarray(scores)

    def project(point: FloatArray) -> FloatArray:
        return np.asarray(space.encode(space.decode(point.tolist())))

    search = maximize(score, 6, options, project)
    if len(trials) != options.budget or search.evaluations != len(trials):
        raise RuntimeError("Physical evaluation budget did not balance")
    feasible = [t for t in trials if t.assessment.feasible]
    return BaselineResult(tuple(trials), min(feasible, key=lambda t: t.assessment.objective, default=None))
