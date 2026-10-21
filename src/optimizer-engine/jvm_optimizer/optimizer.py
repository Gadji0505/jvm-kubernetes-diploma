"""Structural contract for a durable physical-trial candidate selector.

These declarations are typing interfaces; candidate generation, measurement and
recovery are implemented by concrete optimizers and the shared trial controller.
"""
from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

from .domain import Configuration, LoadContext, Measurement, SearchSpace
from .objective import Assessment, ObjectivePolicy, SLO
from .online import Observation, Proposal


class TrialOptimizer(Protocol):
    @property
    def space(self) -> SearchSpace: ...

    @property
    def slo(self) -> SLO: ...

    @property
    def policy(self) -> ObjectivePolicy: ...

    @property
    def pending(self) -> Proposal | None: ...

    @property
    def observations(self) -> Sequence[Observation]: ...

    @property
    def failed_trials(self) -> Sequence[tuple[Proposal, str]]: ...

    @property
    def binding_options(self) -> dict[str, object]: ...

    def epoch_for(self, context: LoadContext) -> int: ...

    def ask(self, context: LoadContext, *, baseline: Configuration | None = None,
            region: SearchSpace | None = None) -> Proposal: ...

    def tell(self, trial_id: int, measurement: Measurement) -> Assessment: ...

    def fail(self, trial_id: int, reason: str) -> None: ...
