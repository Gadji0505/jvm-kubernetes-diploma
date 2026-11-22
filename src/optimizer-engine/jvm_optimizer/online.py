"""Contextual, sequential ask/tell BO; actuation and measurement remain external."""
from __future__ import annotations

import hashlib
import math
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from time import perf_counter_ns
from typing import Literal, cast

import numpy as np

from .acquisition import confidence_bound, constrained_ei, joint_feasibility
from .domain import Configuration, LoadContext, Measurement, SearchSpace, finite, integer
from .journal import Journal, canonical, mapping
from .objective import Assessment, ObjectivePolicy, SLO, assess
from .search import SearchOptions, maximize
from .surrogate import FloatArray, GPParameters, GaussianProcess

BO_MODES = ("initial", "remeasure", "bayesian", "baseline")
DIRECT_MODES = ("static", "random", "direct_pso", "direct_bfo", "direct_hybrid")


@dataclass(frozen=True, slots=True)
class OnlineOptions:
    seed: int = 17
    initial_points: int = 6
    history_size: int = 64
    repeat_every: int = 5
    tune_every: int = 5
    context_shift_threshold: float = 1.0
    drift_threshold: float = 8.0
    acquisition: Literal["ei", "lcb"] = "ei"
    exploration: float = 0.01
    kappa: float = 2.0
    unique_attempts: int = 2000
    enumeration_limit: int = 4096
    search: SearchOptions = SearchOptions()

    def __post_init__(self) -> None:
        integer("seed", self.seed, 0)
        integer("candidate sampling budget", self.unique_attempts)
        integer("finite lattice enumeration budget", self.enumeration_limit)
        for name in ("initial_points", "history_size", "repeat_every", "tune_every"):
            integer(name, getattr(self, name), 2)
        if self.history_size < self.initial_points:
            raise ValueError("History must fit the initial design")
        for name in ("context_shift_threshold", "drift_threshold"):
            finite(name, getattr(self, name), 1e-12)
        finite("exploration", self.exploration)
        finite("kappa", self.kappa)
        if self.acquisition not in ("ei", "lcb"):
            raise ValueError("Unknown online acquisition")


@dataclass(frozen=True, slots=True)
class DriftState:
    count: int = 0
    mean: float = 0.0
    positive: float = 0.0
    negative: float = 0.0
    minimum_positive: float = 0.0
    minimum_negative: float = 0.0

    def push(self, value: float, threshold: float, minimum_samples: int = 8,
             delta: float = 0.05) -> tuple[DriftState, bool]:
        finite("drift residual", value, -math.inf)
        finite("drift threshold", threshold, 1e-12)
        integer("minimum samples", minimum_samples, 2)
        finite("drift delta", delta)
        count = self.count + 1
        mean = self.mean + (value - self.mean) / count
        positive = self.positive + value - mean - delta
        negative = self.negative - value + mean - delta
        mp, mn = min(self.minimum_positive, positive), min(self.minimum_negative, negative)
        changed = count >= minimum_samples and max(positive - mp, negative - mn) > threshold
        return (DriftState() if changed else DriftState(count, mean, positive, negative, mp, mn)), changed


@dataclass(frozen=True, slots=True)
class Proposal:
    trial_id: int
    configuration: Configuration
    context: LoadContext
    epoch: int
    mode: str
    predicted_mean: float | None = None
    predicted_std: float | None = None

    def __post_init__(self) -> None:
        integer("trial_id", self.trial_id)
        integer("epoch", self.epoch, 0)
        if self.mode not in BO_MODES + DIRECT_MODES:
            raise ValueError("Unknown proposal mode")
        if (self.predicted_mean is None) != (self.predicted_std is None):
            raise ValueError("Both predicted moments must be present or absent")
        if self.predicted_mean is not None and self.predicted_std is not None:
            finite("predicted mean", self.predicted_mean, -math.inf)
            finite("predicted std", self.predicted_std)

    @classmethod
    def from_dict(cls, raw: dict[str, object]) -> Proposal:
        if set(raw) != set(cls.__dataclass_fields__):
            raise ValueError("Invalid proposal schema")
        value = raw.copy()
        config = Configuration.from_dict(cast(dict[str, int], mapping(value.pop("configuration"), "config")))
        raw_context = mapping(value.pop("context"), "context")
        if set(raw_context) != {"arrival_rps", "allocation_kib", "cpu_iterations"}:
            raise ValueError("Invalid context schema")
        context = LoadContext(cast(float, raw_context["arrival_rps"]),
                              cast(float, raw_context["allocation_kib"]),
                              cast(int, raw_context["cpu_iterations"]))
        if set(value) != {"trial_id", "epoch", "mode", "predicted_mean", "predicted_std"}:
            raise ValueError("Invalid proposal schema")
        return cls(cast(int, value["trial_id"]), config, context, cast(int, value["epoch"]),
                   cast(str, value["mode"]), cast(float | None, value["predicted_mean"]),
                   cast(float | None, value["predicted_std"]))


@dataclass(frozen=True, slots=True)
class ProposalWork:
    """Counts and elapsed time for constructing one durable BO proposal."""

    acquisition_evaluations: int
    proposal_prediction_rows: int
    elapsed_ns: int

    @classmethod
    def from_dict(cls, raw: dict[str, object]) -> ProposalWork:
        if set(raw) != {"acquisition_evaluations", "proposal_prediction_rows", "elapsed_ns"}:
            raise ValueError("Invalid proposal work schema")
        return cls(cast(int, raw["acquisition_evaluations"]),
                   cast(int, raw["proposal_prediction_rows"]), cast(int, raw["elapsed_ns"]))

    def validate(self, proposal: Proposal, budget: int) -> None:
        integer("acquisition evaluations", self.acquisition_evaluations, 0)
        integer("proposal prediction rows", self.proposal_prediction_rows, 0)
        integer("proposal elapsed nanoseconds", self.elapsed_ns, 0)
        if self.acquisition_evaluations > budget:
            raise ValueError("Acquisition work exceeds the configured budget")
        if self.proposal_prediction_rows != int(proposal.predicted_mean is not None):
            raise ValueError("Prediction work does not match the proposal")
        if proposal.mode == "bayesian" and self.acquisition_evaluations == 0:
            raise ValueError("Bayesian proposal requires acquisition evaluations")
        if proposal.mode in ("baseline", "initial") and self.acquisition_evaluations:
            raise ValueError("Baseline and initial design do not evaluate acquisition")


@dataclass(frozen=True, slots=True)
class Observation:
    proposal: Proposal
    measurement: Measurement
    assessment: Assessment


class OnlineOptimizer:
    """One pending trial. Repeated ask returns it; tell never reuses cached metrics."""

    def __init__(self, journal_path: Path, space: SearchSpace = SearchSpace(),
                 slo: SLO = SLO(), policy: ObjectivePolicy = ObjectivePolicy(),
                 options: OnlineOptions = OnlineOptions(),
                 gp_parameters: GPParameters = GPParameters()) -> None:
        self.space, self.slo, self.policy = space, slo, policy
        self.options, self.gp_parameters = options, gp_parameters
        self.pending: Proposal | None = None
        self._work_by_trial: dict[int, ProposalWork] = {}
        self.observations: list[Observation] = []
        self.failed_trials: list[tuple[Proposal, str]] = []
        self.epoch = 0
        self._next_trial = 1
        self._drift = DriftState()
        self._last_context: LoadContext | None = None
        self._objective_model: GaussianProcess | None = None
        self._constraint_models: list[GaussianProcess] = []
        self._closed = False
        fingerprint = hashlib.sha256(canonical({
            "schema": 1, "space": asdict(space), "slo": asdict(slo),
            "policy": asdict(policy), "options": asdict(options), "gp": asdict(gp_parameters),
        })).hexdigest()
        self._journal = Journal(journal_path)
        try:
            events = self._journal.events
            if not events:
                self._journal.append({"kind": "header", "fingerprint": fingerprint})
            else:
                if events[0] != {"kind": "header", "fingerprint": fingerprint}:
                    raise ValueError("Journal belongs to a different experiment policy")
                for event in events[1:]:
                    self._replay(event)
        except BaseException:
            self._journal.close()
            raise

    def _recent(self, epoch: int | None = None) -> list[Observation]:
        active_epoch = self.epoch if epoch is None else epoch
        return [o for o in self.observations if o.proposal.epoch == active_epoch
                and o.assessment.data_valid][-self.options.history_size:]

    @property
    def binding_options(self) -> dict[str, object]:
        """Detached legacy BO policy fields; keep existing controller bindings readable."""
        return {"online_options": asdict(self.options), "gp": asdict(self.gp_parameters)}

    def _features(self, config: Configuration, context: LoadContext) -> tuple[float, ...]:
        return self.space.encode(config) + context.features()

    @staticmethod
    def _context_distance(left: LoadContext, right: LoadContext) -> float:
        return math.dist(left.features(), right.features())

    def _fit(self, data: list[Observation]) -> None:
        x = np.asarray([self._features(o.proposal.configuration, o.proposal.context) for o in data])
        tune = len(data) == self.options.initial_points or len(data) % self.options.tune_every == 0
        objective = GaussianProcess(self.gp_parameters).fit(x, [o.assessment.objective for o in data], tune)
        constraints = np.asarray([o.assessment.constraints for o in data])
        # A zero event count lies on g=0. Encode clean/fault as -1/+1 for GP classification by regression.
        constraints[:, 3:] = np.where(constraints[:, 3:] == 0, -1.0, 1.0)
        models = [GaussianProcess(self.gp_parameters).fit(x, constraints[:, j], tune)
                  for j in range(constraints.shape[1])]
        self._objective_model, self._constraint_models = objective, models

    def work_for(self, trial_id: int) -> ProposalWork | None:
        """Return recorded work, or None for trials written by older runners."""
        return self._work_by_trial.get(trial_id)

    def _propose(self, context: LoadContext, epoch: int, region: SearchSpace) -> tuple[Proposal, int]:
        data = self._recent(epoch)
        seed = self.options.seed + self._next_trial * 1009
        rng = np.random.default_rng(seed)
        same_context = [o for o in data if self._context_distance(o.proposal.context, context) < 0.2]
        feasible = [o for o in same_context if o.assessment.feasible]
        eligible_feasible = [o for o in feasible if region.contains(o.proposal.configuration)]

        def repeated(config: Configuration) -> Proposal:
            if len(data) >= self.options.initial_points:
                self._fit(data)
                model = self._objective_model
                if model is None:
                    raise RuntimeError("Objective model unavailable for repeated measurement")
                prediction = model.predict([self._features(config, context)])
                return Proposal(self._next_trial, config, context, epoch, "remeasure",
                                float(prediction.mean[0]), float(prediction.std[0]))
            return Proposal(self._next_trial, config, context, epoch, "remeasure")

        if eligible_feasible and self._next_trial % self.options.repeat_every == 0:
            return repeated(min(eligible_feasible, key=lambda o: o.assessment.objective).proposal.configuration), 0
        seen = {o.proposal.configuration for o in data}
        seen.update(p.configuration for p, _ in self.failed_trials if p.epoch == epoch)

        catalog = (region.configurations(self.options.enumeration_limit)
                   if region.lattice_size <= self.options.enumeration_limit else None)

        def random_unique() -> Configuration | None:
            unseen = [c for c in catalog if c not in seen] if catalog is not None else None
            if unseen == []:
                return None
            for _ in range(self.options.unique_attempts):
                config = region.decode(rng.random(6).tolist())
                if config not in seen:
                    return config
            if unseen:
                return unseen[int(rng.integers(len(unseen)))]
            return None  # Bounded selection effort, not proof that a large lattice is exhausted.

        def repeat_available() -> Proposal:
            if eligible_feasible:
                return repeated(min(eligible_feasible, key=lambda o: o.assessment.objective).proposal.configuration)
            eligible = [o for o in data if region.contains(o.proposal.configuration)]
            if eligible:
                return repeated(eligible[-1].proposal.configuration)
            failed = [p for p, _ in self.failed_trials if p.epoch == epoch and region.contains(p.configuration)]
            if failed:
                return repeated(failed[-1].configuration)
            raise RuntimeError("Candidate selection budget exhausted without a prior eligible configuration")

        if catalog is not None and all(c in seen for c in catalog):
            return repeat_available(), 0

        if len(data) < self.options.initial_points:
            config = random_unique()
            return (repeat_available() if config is None else
                    Proposal(self._next_trial, config, context, epoch, "initial")), 0
        self._fit(data)
        model = self._objective_model
        if model is None:
            raise RuntimeError("Objective model unavailable after fitting")
        incumbent = min((o.assessment.objective for o in feasible), default=None)

        def score(points: FloatArray) -> FloatArray:
            configs = [region.decode(p.tolist()) for p in points]
            features = np.asarray([self._features(c, context) for c in configs])
            objective = model.predict(features)
            constraints = [m.predict(features) for m in self._constraint_models]
            if self.options.acquisition == "ei":
                scores = constrained_ei(objective, constraints, incumbent, self.options.exploration)
            else:
                probability = joint_feasibility(constraints, len(points))
                bound = confidence_bound(objective.mean, objective.std, self.options.kappa)
                bounded = 0.5 + np.arctan(bound) / math.pi
                # Feasible-region priority; bounded LCB avoids multiplying negative rewards by probability.
                scores = probability + np.where(probability >= 0.9, 1 + bounded, 0)
            return np.where(np.asarray([c in seen for c in configs]), -1e100, scores)

        def project(point: FloatArray) -> FloatArray:
            return np.asarray(region.encode(region.decode(point.tolist())))

        result = maximize(score, 6, replace(self.options.search, seed=seed), project)
        config = region.decode(result.position.tolist()) if result.score > -1e99 else random_unique()
        if config is None:
            return repeat_available(), result.evaluations
        prediction = model.predict([self._features(config, context)])
        proposal = Proposal(self._next_trial, config, context, epoch, "bayesian",
                            float(prediction.mean[0]), float(prediction.std[0]))
        return proposal, result.evaluations

    def ask(self, context: LoadContext, *, baseline: Configuration | None = None,
            region: SearchSpace | None = None) -> Proposal:
        """Persist a physical trial, optionally calibrating a declared baseline first.

        A baseline is measured by the caller like any other proposal; it carries
        no cached objective or implied safety certificate. Pending requests are
        immutable, including their requested mode and configuration.
        """
        if self._closed:
            raise RuntimeError("Optimizer is closed")
        active_region = self.space if region is None else region
        self.space.validate_region(active_region)
        if baseline is not None:
            self.space.validate(baseline)
            active_region.validate(baseline)
        if self.pending is not None:
            if context != self.pending.context:
                raise ValueError("A pending trial must be resolved before changing context")
            if baseline is not None and (self.pending.mode != "baseline"
                    or baseline != self.pending.configuration):
                raise ValueError("A pending trial cannot be replaced by a different baseline")
            active_region.validate(self.pending.configuration)
            return self.pending
        epoch = self.epoch_for(context)
        started = perf_counter_ns()
        if baseline is None:
            proposal, evaluations = self._propose(context, epoch, active_region)
        else:
            proposal = Proposal(self._next_trial, baseline, context, epoch, "baseline")
            evaluations = 0
        work = ProposalWork(evaluations, int(proposal.predicted_mean is not None), perf_counter_ns() - started)
        work.validate(proposal, self.options.search.budget)
        self._journal.append({"kind": "proposal", "proposal": asdict(proposal), "work": asdict(work)})
        self._work_by_trial[proposal.trial_id] = work
        if epoch > self.epoch:
            self._drift = DriftState()
        self.pending, self.epoch, self._last_context = proposal, epoch, context
        self._next_trial += 1
        return proposal

    def epoch_for(self, context: LoadContext) -> int:
        """Preview context-driven epoch without proposing or mutating history."""
        if self._closed:
            raise RuntimeError("Optimizer is closed")
        if self.pending is not None:
            if self.pending.context != context:
                raise ValueError("Resolve pending trial before changing context")
            return self.pending.epoch
        shifted = (self._last_context is not None and self._context_distance(self._last_context, context)
                   > self.options.context_shift_threshold)
        return self.epoch + int(shifted)

    def _residual_drift(self, proposal: Proposal, assessment: Assessment) -> tuple[DriftState, bool]:
        if proposal.predicted_mean is None or proposal.predicted_std is None or not assessment.data_valid:
            return self._drift, False
        residual = (assessment.objective - proposal.predicted_mean) / max(0.05, proposal.predicted_std)
        return self._drift.push(float(np.clip(residual, -10, 10)), self.options.drift_threshold)

    def tell(self, trial_id: int, measurement: Measurement) -> Assessment:
        proposal = self._pending(trial_id)
        assessment = assess(proposal.configuration, measurement, self.slo, self.policy)
        drift, changed = self._residual_drift(proposal, assessment)
        self._journal.append({"kind": "observation", "trial_id": trial_id,
                              "measurement": asdict(measurement), "drift": changed})
        self.observations.append(Observation(proposal, measurement, assessment))
        self.pending, self._drift = None, drift
        if changed:
            self.epoch += 1
        return assessment

    def fail(self, trial_id: int, reason: str) -> None:
        proposal = self._pending(trial_id)
        if not reason.strip() or len(reason) > 2048:
            raise ValueError("Failure reason must be nonempty and <= 2048 characters")
        self._journal.append({"kind": "failure", "trial_id": trial_id, "reason": reason})
        self.failed_trials.append((proposal, reason))
        self.pending = None

    def _pending(self, trial_id: int) -> Proposal:
        if self._closed:
            raise RuntimeError("Optimizer is closed")
        integer("trial id", trial_id)
        if self.pending is None or self.pending.trial_id != trial_id:
            raise ValueError("Result does not match the pending trial")
        return self.pending

    def _replay(self, event: dict[str, object]) -> None:
        kind = event.get("kind")
        if kind == "proposal" and set(event) in ({"kind", "proposal"}, {"kind", "proposal", "work"}):
            if self.pending is not None:
                raise ValueError("Journal proposes a trial before resolving the previous one")
            proposal = Proposal.from_dict(mapping(event["proposal"], "proposal"))
            if proposal.mode not in BO_MODES:
                raise ValueError("BO journal cannot contain direct-strategy proposals")
            self.space.validate(proposal.configuration)
            if proposal.trial_id != self._next_trial or proposal.epoch not in (self.epoch, self.epoch + 1):
                raise ValueError("Invalid trial sequence or epoch")
            if "work" in event:
                work = ProposalWork.from_dict(mapping(event["work"], "proposal work"))
                work.validate(proposal, self.options.search.budget)
                self._work_by_trial[proposal.trial_id] = work
            if proposal.epoch > self.epoch:
                self._drift = DriftState()
            self.pending, self.epoch, self._last_context = proposal, proposal.epoch, proposal.context
            self._next_trial += 1
        elif kind == "observation" and set(event) == {"kind", "trial_id", "measurement", "drift"}:
            proposal = self._pending(cast(int, event["trial_id"]))
            measurement = Measurement.from_dict(mapping(event["measurement"], "measurement"))
            assessment = assess(proposal.configuration, measurement, self.slo, self.policy)
            drift, changed = self._residual_drift(proposal, assessment)
            if type(event["drift"]) is not bool or changed != event["drift"]:
                raise ValueError("Drift replay disagrees with recorded policy")
            self.observations.append(Observation(proposal, measurement, assessment))
            self.pending, self._drift = None, drift
            if changed:
                self.epoch += 1
        elif kind == "failure" and set(event) == {"kind", "trial_id", "reason"}:
            proposal = self._pending(cast(int, event["trial_id"]))
            reason = event["reason"]
            if not isinstance(reason, str) or not reason.strip() or len(reason) > 2048:
                raise ValueError("Invalid journal failure reason")
            self.failed_trials.append((proposal, reason))
            self.pending = None
        else:
            raise ValueError("Unknown or malformed journal event")

    def close(self) -> None:
        self._journal.close()
        self._closed = True

    def __enter__(self) -> OnlineOptimizer:
        return self

    def __exit__(self, *_exception: object) -> None:
        self.close()
