"""Durable direct physical-trial selectors without surrogate evaluations.

Numeric population state is reconstructed from journaled actual feedback. No
replay executes traffic or returns an old measurement as a new physical trial.
"""
from __future__ import annotations

import hashlib
import math
from collections.abc import Generator, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal, cast

import numpy as np

from .domain import Axis, Configuration, LoadContext, Measurement, SearchSpace, finite, integer
from .journal import Journal, canonical, mapping
from .objective import Assessment, ObjectivePolicy, SLO, assess
from .online import Observation, Proposal
from .search import SearchOptions, SearchResult, search_batches
from .surrogate import FloatArray

DirectMethod = Literal["static", "random", "pso", "bfo", "hybrid"]


class DirectBudgetExhausted(ValueError):
    """The immutable total physical-attempt budget has already been proposed."""


@dataclass(frozen=True, slots=True)
class DirectOptions:
    method: DirectMethod = "random"
    total_trials: int = 32
    seed: int = 17
    population: int = 4
    swim_steps: int = 3
    step_size: float = 0.12
    dispersal_probability: float = 0.1
    context_shift_threshold: float = 1.0

    def __post_init__(self) -> None:
        if self.method not in ("static", "random", "pso", "bfo", "hybrid"):
            raise ValueError("Unknown direct strategy")
        integer("total physical trials", self.total_trials)
        integer("direct seed", self.seed, 0)
        integer("population", self.population, 2)
        integer("swim steps", self.swim_steps)
        finite("step size", self.step_size, 1e-12)
        finite("dispersal probability", self.dispersal_probability)
        finite("context shift threshold", self.context_shift_threshold, 1e-12)
        if self.dispersal_probability > 1:
            raise ValueError("Dispersal probability must be <= 1")
        if self.method in ("pso", "bfo", "hybrid") and self.total_trials <= self.population:
            raise ValueError("Direct budget must include calibration and at least one population")


def direct_fitness(assessment: Assessment | None) -> float:
    """Internal ordinal feedback: feasible > infeasible > missing/invalid data.

    This rank is never written as a measured JVM objective. Saturation preserves
    strict category ordering even when a finite ratio or violation sum overflows.
    """
    if assessment is None or not assessment.data_valid:
        return -1.0
    if any(math.isnan(value) for value in assessment.constraints):
        raise ValueError("NaN constraint cannot produce direct-search feedback")
    if assessment.feasible:
        finite("feasible objective", assessment.objective)
        return max(math.nextafter(0.0, 1.0), 1.0 / (1.0 + assessment.objective))
    try:
        violation = math.fsum(max(0.0, value) for value in assessment.constraints)
    except OverflowError:
        violation = math.inf
    if violation <= 0:
        raise ValueError("Infeasible assessment must identify a positive constraint")
    rank = -1.0 if math.isinf(violation) else -violation / (1.0 + violation)
    return max(math.nextafter(-1.0, 0.0), rank)


def project_global(space: SearchSpace, region: SearchSpace, point: Sequence[float]) -> Configuration:
    """Project a GLOBAL normalized point into a changing aligned local region."""
    space.validate_region(region)
    if len(point) != 6:
        raise ValueError("Direct search requires six global coordinates")
    local: list[float] = []
    for value, parent, child in zip(point, space.axes, region.axes, strict=True):
        finite("global normalized coordinate", value)
        if value > 1:
            raise ValueError("Global coordinates must be within [0,1]")
        absolute = parent.low + value * (parent.high - parent.low)
        normalized = (absolute - child.low) / (child.high - child.low) if child.high != child.low else 0.0
        local.append(min(1.0, max(0.0, normalized)))
    return region.decode(local)


def _region(value: object) -> SearchSpace:
    obj = mapping(value, "direct region")
    axes = obj.get("axes")
    if set(obj) != {"axes", "native_reserve_mib"} or not isinstance(axes, list):
        raise ValueError("Direct region requires six explicit axes and reserve")
    raw_axes = cast(list[object], axes)
    if len(raw_axes) != 6:
        raise ValueError("Direct region requires six explicit axes and reserve")
    parsed: list[Axis] = []
    for raw in raw_axes:
        axis = mapping(raw, "direct axis")
        if set(axis) != {"low", "high", "step"}:
            raise ValueError("Invalid direct axis schema")
        parsed.append(Axis(cast(int, axis["low"]), cast(int, axis["high"]), cast(int, axis["step"])))
    return SearchSpace(tuple(parsed), cast(int, obj["native_reserve_mib"]))


def _point(value: object) -> tuple[float, ...] | None:
    if value is None:
        return None
    if not isinstance(value, list):
        raise ValueError("Invalid direct raw-point schema")
    coordinates = cast(list[object], value)
    if len(coordinates) != 6:
        raise ValueError("Invalid direct raw-point schema")
    result: list[float] = []
    for raw in coordinates:
        finite("direct raw coordinate", raw)
        number = float(cast(float, raw))
        if number > 1:
            raise ValueError("Direct raw coordinate exceeds the unit cube")
        result.append(number)
    return tuple(result)


def _reason(value: object) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 2048:
        raise ValueError("Failure reason must be nonempty and <= 2048 characters")
    return value


class DirectOptimizer:
    """One pending physical trial; every explicit calibration resets the population.

    A reset never deletes historical measurements/failures. Global trial IDs and
    the immutable total budget include calibrations, repeats and failed attempts.
    """

    def __init__(self, journal_path: Path, space: SearchSpace = SearchSpace(),
                 slo: SLO = SLO(), policy: ObjectivePolicy = ObjectivePolicy(),
                 options: DirectOptions = DirectOptions()) -> None:
        self.space, self.slo, self.policy, self.options = space, slo, policy, options
        self.pending: Proposal | None = None
        self.observations: list[Observation] = []
        self.failed_trials: list[tuple[Proposal, str]] = []
        self.epoch = 0
        self._next_trial = 1
        self._last_context: LoadContext | None = None
        self._anchor: Configuration | None = None
        self._calibrated = False
        self._segment_start = 0
        self._process: Generator[FloatArray, tuple[FloatArray, FloatArray], SearchResult] | None = None
        self._batch: FloatArray | None = None
        self._points: list[tuple[float, ...]] = []
        self._scores: list[float] = []
        self._search_done = False
        self._closed = self._poisoned = False
        descriptor = {"schema": 1, "space": asdict(space), "slo": asdict(slo),
                      "policy": asdict(policy), **self.binding_options}
        fingerprint = hashlib.sha256(canonical(descriptor)).hexdigest()
        header: dict[str, object] = {"kind": "direct_header", "schema": 1, "fingerprint": fingerprint}
        self._journal = Journal(journal_path)
        try:
            events = self._journal.events
            if not events:
                self._journal.append(header)
            elif events[0] != header:
                raise ValueError("Direct journal belongs to a different strategy, budget or policy")
            else:
                for event in events[1:]:
                    self._replay(event)
        except BaseException:
            self.close()
            raise

    @property
    def binding_options(self) -> dict[str, object]:
        return {"direct_options": {"schema": 1, "feedback_policy": 1, **asdict(self.options)}}

    def _check(self) -> None:
        if self._closed or self._poisoned:
            raise RuntimeError("Direct optimizer is closed or needs journal recovery")

    def _append(self, event: dict[str, object]) -> None:
        try:
            self._journal.append(event)
        except BaseException:
            self._poisoned = True
            raise

    def epoch_for(self, context: LoadContext) -> int:
        self._check()
        if self.pending is not None:
            if self.pending.context != context:
                raise ValueError("Resolve the pending direct trial before changing context")
            return self.pending.epoch
        shifted = (self._last_context is not None
                   and math.dist(self._last_context.features(), context.features()) > self.options.context_shift_threshold)
        return self.epoch + int(shifted)

    def _reset_search(self) -> None:
        if self._process is not None:
            self._process.close()
        self._process, self._batch = None, None
        self._points, self._scores = [], []
        self._search_done = False

    def _raw_point(self) -> tuple[float, ...]:
        if self.options.method == "random":
            return tuple(float(v) for v in np.random.default_rng(self.options.seed + self._next_trial * 1009).random(6))
        if self._search_done:
            raise DirectBudgetExhausted("Direct population search is exhausted")
        if self._process is None:
            # A late calibration can leave fewer trials than a full population.
            # The global physical budget still stops per-row proposals exactly;
            # unexecuted rows are never assigned synthetic scores.
            budget = max(self.options.population, self.options.total_trials - self._segment_start)
            search = SearchOptions(method=cast(Literal["pso", "bfo", "hybrid"], self.options.method),
                population=self.options.population, budget=budget, seed=self.options.seed + self._segment_start * 1009,
                swim_steps=self.options.swim_steps, step_size=self.options.step_size,
                dispersal_probability=self.options.dispersal_probability)
            self._process = search_batches(6, search)
            self._batch = next(self._process)
        if self._batch is None or len(self._scores) >= len(self._batch):
            raise RuntimeError("Direct batch cursor is inconsistent")
        return tuple(float(v) for v in self._batch[len(self._scores)])

    def _candidate(self, context: LoadContext, region: SearchSpace,
                   baseline: Configuration | None) -> tuple[Proposal, tuple[float, ...] | None]:
        epoch = self.epoch_for(context)
        if baseline is not None:
            region.validate(baseline)
            if self.options.method == "static" and self._anchor is not None and baseline != self._anchor:
                raise ValueError("Static strategy cannot replace its preregistered first baseline")
            return Proposal(self._next_trial, baseline, context, epoch, "baseline"), None
        if not self._calibrated or epoch != self.epoch or context != self._last_context:
            raise ValueError("Direct context requires an explicit valid baseline before exploration")
        if self.options.method == "static":
            if self._anchor is None:
                raise RuntimeError("Static strategy has no calibrated anchor")
            region.validate(self._anchor)
            return Proposal(self._next_trial, self._anchor, context, epoch, "static"), None
        point = self._raw_point()
        config = project_global(self.space, region, point)
        mode = "random" if self.options.method == "random" else "direct_" + self.options.method
        return Proposal(self._next_trial, config, context, epoch, mode), point

    def _accept_proposal(self, proposal: Proposal) -> None:
        if proposal.mode == "baseline":
            self._reset_search()
            self._segment_start, self._calibrated = proposal.trial_id, False
            if self._anchor is None:
                self._anchor = proposal.configuration
        self.pending, self.epoch, self._last_context = proposal, proposal.epoch, proposal.context
        self._next_trial += 1

    def ask(self, context: LoadContext, *, baseline: Configuration | None = None,
            region: SearchSpace | None = None) -> Proposal:
        self._check()
        active = self.space if region is None else region
        self.space.validate_region(active)
        if baseline is not None:
            self.space.validate(baseline)
            active.validate(baseline)
        if self.pending is not None:
            if context != self.pending.context:
                raise ValueError("A pending direct trial cannot change context")
            if baseline is not None and (self.pending.mode != "baseline" or baseline != self.pending.configuration):
                raise ValueError("A pending direct trial cannot change calibration")
            active.validate(self.pending.configuration)
            return self.pending
        if self._next_trial > self.options.total_trials:
            raise DirectBudgetExhausted("Total physical trial budget exhausted")
        proposal, point = self._candidate(context, active, baseline)
        self._append({"kind": "direct_proposal", "proposal": asdict(proposal), "region": asdict(active),
                      "raw_point": list(point) if point is not None else None})
        self._accept_proposal(proposal)
        return proposal

    def _pending(self, trial_id: int) -> Proposal:
        self._check()
        integer("trial id", trial_id)
        if self.pending is None or self.pending.trial_id != trial_id:
            raise ValueError("Result does not match the pending direct trial")
        return self.pending

    def _feedback(self, proposal: Proposal, assessment: Assessment | None) -> None:
        if proposal.mode == "baseline":
            self._calibrated = assessment is not None and assessment.feasible
        elif self.options.method in ("pso", "bfo", "hybrid"):
            if self._batch is None or self._process is None:
                raise RuntimeError("Direct physical result has no population batch")
            self._points.append(self.space.encode(proposal.configuration))
            self._scores.append(direct_fitness(assessment))
            if len(self._scores) == len(self._batch):
                try:
                    self._batch = self._process.send((np.asarray(self._points), np.asarray(self._scores)))
                except StopIteration:
                    self._batch, self._search_done = None, True
                self._points, self._scores = [], []
        self.pending = None

    def _observation(self, proposal: Proposal, measurement: Measurement, assessment: Assessment) -> None:
        self._feedback(proposal, assessment)
        self.observations.append(Observation(proposal, measurement, assessment))

    def tell(self, trial_id: int, measurement: Measurement) -> Assessment:
        proposal = self._pending(trial_id)
        assessment = assess(proposal.configuration, measurement, self.slo, self.policy)
        direct_fitness(assessment)  # Validate feedback before committing a numeric observation.
        self._append({"kind": "direct_observation", "trial_id": trial_id, "measurement": asdict(measurement)})
        try:
            self._observation(proposal, measurement, assessment)
        except BaseException:
            self._poisoned = True
            raise
        return assessment

    def fail(self, trial_id: int, reason: str) -> None:
        proposal, checked = self._pending(trial_id), _reason(reason)
        self._append({"kind": "direct_failure", "trial_id": trial_id, "reason": checked})
        try:
            self._feedback(proposal, None)
            self.failed_trials.append((proposal, checked))
        except BaseException:
            self._poisoned = True
            raise

    def _replay(self, event: dict[str, object]) -> None:
        kind = event.get("kind")
        if kind == "direct_proposal" and set(event) == {"kind", "proposal", "region", "raw_point"}:
            if self.pending is not None or self._next_trial > self.options.total_trials:
                raise ValueError("Invalid direct proposal sequence or exhausted budget")
            proposal = Proposal.from_dict(mapping(event["proposal"], "direct proposal"))
            active = _region(event["region"])
            self.space.validate_region(active)
            self.space.validate(proposal.configuration)
            expected, point = self._candidate(proposal.context, active,
                proposal.configuration if proposal.mode == "baseline" else None)
            if expected != proposal or point != _point(event["raw_point"]):
                raise ValueError("Direct proposal does not match deterministic strategy replay")
            self._accept_proposal(proposal)
        elif kind == "direct_observation" and set(event) == {"kind", "trial_id", "measurement"}:
            proposal = self._pending(cast(int, event["trial_id"]))
            measurement = Measurement.from_dict(mapping(event["measurement"], "direct measurement"))
            assessment = assess(proposal.configuration, measurement, self.slo, self.policy)
            direct_fitness(assessment)
            self._observation(proposal, measurement, assessment)
        elif kind == "direct_failure" and set(event) == {"kind", "trial_id", "reason"}:
            proposal, reason = self._pending(cast(int, event["trial_id"])), _reason(event["reason"])
            self._feedback(proposal, None)
            self.failed_trials.append((proposal, reason))
        else:
            raise ValueError("Unknown or malformed direct journal event")

    def close(self) -> None:
        self._reset_search()
        self._journal.close()
        self._closed = True

    def __enter__(self) -> DirectOptimizer:
        return self

    def __exit__(self, *_exception: object) -> None:
        self.close()
