"""Write-ahead trial decisions and exactly-once model learning across journals.

This ledger does not assert that a remote accept/rollback happened. Its caller
must verify the Kubernetes intent and actual configuration before completing.
The model journal and the actuator journal remain independent strict streams.
"""
from __future__ import annotations

import hashlib
import json
import time
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Literal, cast

from .actuation import planned_operation_id
from .domain import Configuration, Measurement, SearchSpace, finite, integer
from .journal import Journal, canonical, mapping
from .memory_events import MemoryEvents
from .objective import ObjectivePolicy, SLO, assess
from .online import Proposal
from .optimizer import TrialOptimizer
from .telemetry import PodIdentity

Route = Literal["baseline", "in_place", "rollout", "unapplied"]
Phase = Literal["begun", "applied", "measuring", "decided", "complete"]


def _reason(value: str) -> str:
    if not value.strip() or len(value) > 2048:
        raise ValueError("A nonempty bounded failure reason is required")
    return value


@dataclass(frozen=True, slots=True)
class TrialDecision:
    measurement: Measurement | None
    accept: bool
    failure: str | None


@dataclass(frozen=True, slots=True)
class TrialRecord:
    proposal: Proposal
    operation_id: str
    route: Route
    safe_before: Configuration
    reference_objective: float | None
    begun_at: float
    phase: Phase = "begun"
    cohort: tuple[PodIdentity, ...] = ()
    restarts: tuple[int, ...] = ()
    memory_events: tuple[MemoryEvents, ...] = ()
    decision: TrialDecision | None = None
    completed_at: float | None = None
    revocation: str | None = None

    @property
    def keep_candidate(self) -> bool:
        return self.decision is not None and self.decision.accept and self.revocation is None


class TrialLedger:
    """One physical trial at a time; fsync precedes every in-memory transition."""

    def __init__(self, path: Path, binding: dict[str, object], *, space: SearchSpace = SearchSpace(),
                 slo: SLO = SLO(), policy: ObjectivePolicy = ObjectivePolicy(),
                 acceptance_tolerance: float = 0) -> None:
        finite("acceptance tolerance", acceptance_tolerance)
        if not binding:
            raise ValueError("An explicit environment/policy binding is required")
        self.space, self.slo, self.policy = space, slo, policy
        self.acceptance_tolerance = acceptance_tolerance
        self._binding = canonical(binding)
        self._records: list[TrialRecord] = []
        self._closed = False
        self._journal = Journal(path)
        header: dict[str, object] = {"kind": "trial_header", "schema": 4, "binding": self.binding, "fingerprint": hashlib.sha256(canonical({
            "binding": binding, "space": asdict(space), "slo": asdict(slo), "objective": asdict(policy),
            "acceptance_tolerance": acceptance_tolerance})).hexdigest()}
        try:
            events = self._journal.events
            if not events:
                self._journal.append(header)
            else:
                if canonical(events[0]) != canonical(header):
                    raise ValueError("Trial ledger belongs to a different environment or policy")
                for event in events[1:]:
                    self._records = self._transition(event)
        except BaseException:
            self._journal.close()
            raise

    @property
    def records(self) -> tuple[TrialRecord, ...]:
        return tuple(self._records)

    @property
    def binding(self) -> dict[str, object]:
        """Detached environment descriptor for safe recovery and attestation."""
        return mapping(json.loads(self._binding), "controller binding")

    @staticmethod
    def read_binding(path: Path) -> dict[str, object]:
        """Read the pinned public descriptor under the real Journal lock/chain check.

        Reopening must not rediscover a deleted/recreated traffic Service before
        recovery has had a chance to roll back an interrupted workload trial.
        The normal constructor still verifies all policy fingerprints afterwards.
        """
        if not path.is_file():
            raise ValueError("A controller binding has not been persisted")
        with Journal(path) as journal:
            events = journal.events
            if not events:
                raise ValueError("A controller binding has not been persisted")
            header = events[0]
            if (set(header) != {"kind", "schema", "binding", "fingerprint"} or header.get("kind") != "trial_header"
                    or type(header.get("schema")) is not int or header.get("schema") != 4):
                raise ValueError("Unsupported controller descriptor schema; explicit migration required")
            return mapping(header["binding"], "persisted controller binding")

    @property
    def pending(self) -> TrialRecord | None:
        return self._records[-1] if self._records and self._records[-1].phase != "complete" else None

    def _active(self, operation_id: str) -> TrialRecord:
        current = self.pending
        if current is None or current.operation_id != operation_id:
            raise ValueError("Operation does not match the active controller trial")
        return current

    def _decision(self, record: TrialRecord, measurement: Measurement | None,
                  failure: str | None) -> TrialDecision:
        if measurement is None:
            if failure is None:
                raise ValueError("A missing observation requires an explicit failure")
            return TrialDecision(None, False, _reason(failure))
        if failure is not None:
            raise ValueError("A measured trial uses assessment rather than an external failure")
        result = assess(record.proposal.configuration, measurement, self.slo, self.policy)
        if not result.data_valid:
            return TrialDecision(measurement, False, _reason("invalid_measurement:" + ",".join(result.reasons)))
        improve = (record.route == "baseline" or record.reference_objective is not None
                   and result.objective <= record.reference_objective + self.acceptance_tolerance)
        return TrialDecision(measurement, result.feasible and improve, None)

    def _transition(self, event: dict[str, object]) -> list[TrialRecord]:
        """Validate fully before touching the file or current record list."""
        kind = event.get("kind")
        records = self._records.copy()
        if kind == "trial_begin" and set(event) == {"kind", "proposal", "operation_id", "route", "safe_before", "reference_objective", "at"}:
            if self.pending is not None:
                raise ValueError("Resolve the previous controller trial before beginning another")
            proposal = Proposal.from_dict(mapping(event["proposal"], "proposal"))
            safe = Configuration.from_dict(cast(dict[str, int], mapping(event["safe_before"], "safe config")))
            self.space.validate(proposal.configuration)
            self.space.validate(safe)
            operation_id = planned_operation_id(cast(str, event["operation_id"]))
            if event["operation_id"] is None or any(r.operation_id == operation_id for r in records):
                raise ValueError("A new controller trial requires a unique explicit operation UUID")
            if proposal.trial_id != len(records) + 1:
                raise ValueError("Controller trial sequence must be contiguous from one")
            route, reference, at = cast(Route, event["route"]), cast(float | None, event["reference_objective"]), cast(float, event["at"])
            if route not in ("baseline", "in_place", "rollout", "unapplied"):
                raise ValueError("Unknown actuation route")
            if route == "baseline" and (proposal.mode != "baseline" or proposal.configuration != safe):
                raise ValueError("Baseline calibration must measure the actual declared safe configuration")
            if proposal.mode == "baseline" and route not in ("baseline", "unapplied"):
                raise ValueError("Baseline proposal cannot change resources")
            if reference is not None:
                finite("reference objective", reference)
            if route in ("in_place", "rollout") and reference is None:
                raise ValueError("Exploration requires an incumbent measured in the same context/epoch")
            if route in ("baseline", "unapplied") and reference is not None:
                raise ValueError("Calibration/unapplied trial must not claim an incumbent comparison")
            finite("trial begin time", at)
            if records and at < cast(float, records[-1].completed_at):
                raise ValueError("Controller wall clock moved backwards across trials")
            records.append(TrialRecord(proposal, operation_id, route, safe, reference, at))
        else:
            record = self._active(cast(str, event.get("operation_id")))
            if kind == "trial_applied" and set(event) == {"kind", "operation_id", "cohort", "restarts", "memory_events"}:
                if record.phase != "begun" or record.route == "unapplied":
                    raise ValueError("Applied stage does not follow an applicable begin")
                raw = event["cohort"]
                if not isinstance(raw, list):
                    raise ValueError("Invalid applied cohort")
                pods: list[PodIdentity] = []
                for obj in cast(list[object], raw):
                    pod = mapping(obj, "applied pod identity")
                    if set(pod) != {"name", "uid", "jvm_run_id", "container_id"}:
                        raise ValueError("Invalid applied pod schema")
                    pods.append(PodIdentity(cast(str, pod["name"]), cast(str, pod["uid"]), cast(str, pod["jvm_run_id"]), cast(str, pod["container_id"])))
                if not pods or any(len({getattr(p, key) for p in pods}) != len(pods) for key in ("name", "uid", "jvm_run_id", "container_id")):
                    raise ValueError("A nonempty unique applied cohort is required")
                raw_restarts = event["restarts"]
                if not isinstance(raw_restarts, list):
                    raise ValueError("Applied cohort requires actual restart counts")
                counts = tuple(cast(list[int], raw_restarts))
                if len(counts) != len(pods):
                    raise ValueError("Applied cohort requires actual restart counts")
                for count in counts:
                    integer("applied restart count", count, 0)
                raw_memory = event['memory_events']
                if not isinstance(raw_memory, list) or len(cast(list[object], raw_memory)) != len(pods):
                    raise ValueError('Applied cohort requires exact initial memory event counters')
                memory = tuple(MemoryEvents.from_dict(value) for value in cast(list[object], raw_memory))
                records[-1] = replace(record, phase="applied", cohort=tuple(pods), restarts=counts, memory_events=memory)
            elif kind == "trial_measuring" and set(event) == {"kind", "operation_id"}:
                if record.phase != "applied":
                    raise ValueError("Measurement must follow readiness")
                records[-1] = replace(record, phase="measuring")
            elif kind == "trial_decision" and set(event) == {"kind", "operation_id", "measurement", "accept", "failure"}:
                if record.phase not in ("begun", "applied", "measuring"):
                    raise ValueError("A durable decision cannot be replaced")
                raw = event["measurement"]
                measurement = Measurement.from_dict(mapping(raw, "measurement")) if raw is not None else None
                if measurement is not None and record.phase != "measuring":
                    raise ValueError("An observation must follow a declared measurement window")
                recorded_failure = cast(str | None, event["failure"])
                expected = self._decision(record, measurement, recorded_failure if measurement is None else None)
                if type(event["accept"]) is not bool or event["accept"] != expected.accept or recorded_failure != expected.failure:
                    raise ValueError("Decision does not match the recorded measurement and fixed policy")
                records[-1] = replace(record, phase="decided", decision=expected)
            elif kind == "trial_complete" and set(event) == {"kind", "operation_id", "actual", "at"}:
                if record.phase != "decided" or record.decision is None:
                    raise ValueError("A trial cannot complete without a durable decision")
                actual = Configuration.from_dict(cast(dict[str, int], mapping(event["actual"], "actual config")))
                expected_config = record.proposal.configuration if record.keep_candidate else record.safe_before
                if actual != expected_config:
                    raise ValueError("Actual configuration disagrees with durable accept/rollback decision")
                at = cast(float, event["at"])
                finite("completion time", at)
                if at < record.begun_at:
                    raise ValueError("Controller wall clock moved backwards within trial")
                records[-1] = replace(record, phase="complete", completed_at=at)
            elif kind == "trial_revoke" and set(event) == {"kind", "operation_id", "reason"}:
                if record.phase != "decided" or not record.keep_candidate:
                    raise ValueError("Only a pending accept decision may be revoked")
                records[-1] = replace(record, revocation=_reason(cast(str, event["reason"])))
            else:
                raise ValueError("Unknown/malformed controller journal event")
        # Replay calls this same validator; append callers validate without mutating.
        return records

    def _append(self, event: dict[str, object]) -> None:
        if self._closed:
            raise RuntimeError("Trial ledger is closed")
        records = self._transition(event)
        self._journal.append(event)
        self._records = records

    def verify_binding(self, binding: dict[str, object]) -> None:
        if canonical(binding) != self._binding:
            raise ValueError("Live environment/policy differs from controller binding")

    def begin(self, proposal: Proposal, safe_before: Configuration, route: Route, *,
              operation_id: str, reference_objective: float | None = None) -> TrialRecord:
        self._append({"kind": "trial_begin", "proposal": asdict(proposal), "operation_id": operation_id,
                      "route": route, "safe_before": safe_before.to_dict(), "reference_objective": reference_objective, "at": time.time()})
        return self._active(operation_id)

    def applied(self, operation_id: str, cohort: tuple[PodIdentity, ...], restarts: tuple[int, ...],
                memory_events: tuple[MemoryEvents, ...]) -> None:
        self._append({"kind": "trial_applied", "operation_id": operation_id,
                      "cohort": [asdict(p) for p in cohort], "restarts": list(restarts),
                      "memory_events": [value.to_dict() for value in memory_events]})

    def measuring(self, operation_id: str) -> None:
        self._append({"kind": "trial_measuring", "operation_id": operation_id})

    def decide(self, operation_id: str, measurement: Measurement | None = None, *, failure: str | None = None) -> TrialDecision:
        record = self._active(operation_id)
        decision = self._decision(record, measurement, failure)
        self._append({"kind": "trial_decision", "operation_id": operation_id,
            "measurement": asdict(measurement) if measurement is not None else None,
            "accept": decision.accept, "failure": decision.failure})
        return decision

    def _model_record(self, model: TrialOptimizer, record: TrialRecord) -> bool:
        """Return True only for an identical, already-resolved learning event."""
        decision = record.decision
        if decision is None:
            raise ValueError("No decision is available for learning")
        observed = [o for o in model.observations if o.proposal.trial_id == record.proposal.trial_id]
        failed = [(p, reason) for p, reason in model.failed_trials if p.trial_id == record.proposal.trial_id]
        if len(observed) + len(failed) > 1:
            raise ValueError("Model contains duplicate resolution of a physical trial")
        if decision.failure is None:
            if observed:
                if observed[0].proposal != record.proposal or observed[0].measurement != decision.measurement:
                    raise ValueError("Model observation differs from the durable controller decision")
                return True
            if failed:
                raise ValueError("Model failed a trial with a durable valid observation")
        else:
            if failed:
                if failed[0] != (record.proposal, decision.failure):
                    raise ValueError("Model failure differs from the durable controller decision")
                return True
            if observed:
                raise ValueError("Model learned an observation for a failed controller trial")
        return False

    def revoke(self, operation_id: str, reason: str, model: TrialOptimizer) -> None:
        """Safety veto before learning; preserve the original valid observation."""
        record = self._active(operation_id)
        self.verify_model(model)
        if model.pending != record.proposal:
            raise ValueError("Acceptance cannot be revoked after model resolution")
        self._append({"kind": "trial_revoke", "operation_id": operation_id, "reason": reason})

    def complete(self, operation_id: str, model: TrialOptimizer, actual: Configuration) -> TrialRecord:
        """Call only after remote finalization; model tell/fail precedes terminal fsync."""
        record = self._active(operation_id)
        self.verify_model(model)
        event: dict[str, object] = {"kind": "trial_complete", "operation_id": operation_id,
                                   "actual": actual.to_dict(), "at": time.time()}
        self._transition(event)  # Reject incomplete/wrong actual state before learning.
        if model.space != self.space or model.slo != self.slo or model.policy != self.policy:
            raise ValueError("Model and controller objective/search policies disagree")
        if not self._model_record(model, record):
            if model.pending != record.proposal or record.decision is None:
                raise ValueError("Model pending proposal differs from controller trial")
            if record.decision.failure is not None:
                model.fail(record.proposal.trial_id, record.decision.failure)
            elif record.decision.measurement is not None:
                model.tell(record.proposal.trial_id, record.decision.measurement)
            else:
                raise ValueError("A successful learning event requires a measurement")
        self._append(event)
        return self._records[-1]

    def verify_model(self, model: TrialOptimizer) -> None:
        """Check both streams, allowing only the documented inter-journal gaps."""
        if model.space != self.space or model.slo != self.slo or model.policy != self.policy:
            raise ValueError("Model and controller objective/search policies disagree")
        for record in self._records:
            if record.phase == "complete" and not self._model_record(model, record):
                raise ValueError("Completed physical trial is absent from model journal")
        resolved_ids = {o.proposal.trial_id for o in model.observations}
        resolved_ids.update(p.trial_id for p, _ in model.failed_trials)
        decided_ids = {r.proposal.trial_id for r in self._records if r.phase in ("decided", "complete")}
        if not resolved_ids.issubset(decided_ids):
            raise ValueError("Model resolved a trial without a durable controller decision")
        active = self.pending
        if active is not None:
            if model.pending == active.proposal:
                if active.proposal.trial_id in resolved_ids:
                    raise ValueError("Model trial is both pending and resolved")
            elif active.phase != "decided" or model.pending is not None or not self._model_record(model, active):
                raise ValueError("Pending controller/model streams disagree")
        elif model.pending is not None and model.pending.trial_id != len(self._records) + 1:
            raise ValueError("Orphan model proposal does not follow controller history")

    def close(self) -> None:
        self._journal.close()
        self._closed = True

    def __enter__(self) -> TrialLedger:
        return self

    def __exit__(self, *_exception: object) -> None:
        self.close()
