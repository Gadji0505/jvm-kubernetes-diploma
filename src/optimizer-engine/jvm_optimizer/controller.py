"""Concrete, lease-owning online control loop over Kubernetes, HTTP and Prometheus."""
from __future__ import annotations

import asyncio
import re
import time
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Literal, Sequence, cast
from urllib.parse import urlsplit
from uuid import uuid4

from jvm_load.clock_projection import MAX_SAMPLE_GAP_S, fit_projection
from jvm_load.runner import ClockSample, RunnerOptions, run_load
from jvm_load.schedule import TrafficStage

from .actuation import (ActuationError, InPlaceActuator, RecoveryRequired, ResizePolicy,
                        RolloutRequired, configuration_of)
from .coordination import KubernetesLease, LeasePolicy, check_capabilities
from .domain import ChangeLimits, Configuration, LoadContext, finite, integer
from .journal import Journal, mapping
from .kubernetes import KubernetesClient, KubernetesError, RuntimeReader, RuntimeSnapshot, WorkloadRef, object_identity
from .objective import assess
from .optimizer import TrialOptimizer
from .rollout import RolloutActuator, RolloutPolicy, configured_spec, spec_hash
from .runtime import EngineRuntime
from .service_route import ServiceIdentity, ServiceRef, ServiceRouteReader
from .telemetry import MetricScope, TelemetryCollector, TelemetryError
from .trials import Route, TrialLedger, TrialRecord


class BaselineRejected(RuntimeError):
    """Calibration failed; there is no evidence permitting exploration in this context."""


class TrialFailureLimit(RuntimeError):
    """The declared consecutive failure budget has been exhausted."""


class StopRequested(RuntimeError):
    """A graceful stop interrupted traffic; recovery must run before releasing Lease."""


async def _sample_traffic_clock(samples: list[ClockSample], interval_s: float) -> None:
    while True:
        await asyncio.sleep(interval_s)
        samples.append(min((ClockSample.capture() for _ in range(8)),
                           key=lambda sample: sample.monotonic_after - sample.monotonic_before))


@dataclass(frozen=True, slots=True)
class TrafficProgram:
    stages: tuple[TrafficStage, ...]
    warmup_s: float = 40
    runner: RunnerOptions = RunnerOptions()

    def __post_init__(self) -> None:
        if not self.stages:
            raise ValueError("Controller requires an explicit traffic program")
        finite("warmup", self.warmup_s)
        if len({s.name for s in self.stages}) != len(self.stages):
            raise ValueError("Traffic stage names must be unique")

    def scaled(self, factor: float) -> tuple[TrafficStage, ...]:
        finite("arrival rate scale", factor, 1e-9)
        stages = tuple(replace(s, start_rps=s.start_rps * factor, end_rps=s.end_rps * factor) for s in self.stages)
        if sum(s.expected_arrivals for s in stages) > self.runner.max_requests:
            raise ValueError("Scaled program exceeds the declared request budget")
        if self.warmup_s * stages[0].start_rps > self.runner.max_requests:
            raise ValueError("Scaled warmup exceeds the declared request budget")
        return stages

    def context(self, factor: float) -> LoadContext:
        stages = self.scaled(factor)
        total = sum(s.expected_arrivals for s in stages)
        duration = sum(s.duration_s for s in stages)
        return LoadContext(total / duration, sum(s.expected_arrivals * s.allocation_kib for s in stages) / total,
                           round(sum(s.expected_arrivals * s.cpu_iterations for s in stages) / total))


@dataclass(frozen=True, slots=True)
class ControllerPolicy:
    baseline: Configuration
    route: Literal["auto", "in_place", "rollout"] = "auto"
    cooldown_s: float = 5
    max_consecutive_failures: int = 3
    shutdown_timeout_s: float = 240
    lease_acquire_timeout_s: float = 90
    route_timeout_s: float = 10
    route_poll_s: float = 0.25
    change_limits: ChangeLimits = ChangeLimits()
    resize: ResizePolicy = ResizePolicy()
    rollout: RolloutPolicy = RolloutPolicy()
    lease: LeasePolicy = LeasePolicy()

    def __post_init__(self) -> None:
        if self.route not in ("auto", "in_place", "rollout"):
            raise ValueError("Unknown controller actuation policy")
        finite("cooldown", self.cooldown_s)
        finite("shutdown timeout", self.shutdown_timeout_s, 1e-6)
        finite("Lease acquisition timeout", self.lease_acquire_timeout_s)
        finite("route timeout", self.route_timeout_s, 1e-6)
        finite("route poll", self.route_poll_s, 1e-6)
        integer("consecutive failures", self.max_consecutive_failures)


def _items(value: object, name: str) -> list[dict[str, object]]:
    if not isinstance(value, list):
        raise RecoveryRequired("Invalid " + name)
    return [mapping(v, name) for v in cast(list[object], value)]


def _owner(obj: dict[str, object], kind: str) -> str:
    owners = [o for o in _items(mapping(obj.get("metadata"), "metadata").get("ownerReferences"), "owners") if o.get("controller") is True]
    if len(owners) != 1 or owners[0].get("kind") != kind or not isinstance(owners[0].get("uid"), str):
        raise RecoveryRequired("Environment ownership changed")
    return cast(str, owners[0]["uid"])


async def _workload_binding(client: KubernetesClient, workload: WorkloadRef, model: TrialOptimizer,
                             collector: TelemetryCollector, service_url: str, program: TrafficProgram,
                             policy: ControllerPolicy, traffic_service: ServiceRef, engine_runtime: EngineRuntime) -> dict[str, object]:
    """Normalize ONLY six managed fields; bind the rest plus actual image identities.

    List the owned cohort directly so a surge/terminating Pod during recovery does
    not require a fully Ready RuntimeSnapshot before rollback is possible.
    """
    parsed = urlsplit(service_url)
    if (parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password
            or parsed.path not in ("", "/") or parsed.query or parsed.fragment):
        raise ValueError("Traffic service URL must be a credential-free HTTP(S) origin")
    ns = "/namespaces/" + workload.namespace
    path = "/apis/apps/v1" + ns + "/deployments/" + workload.deployment
    deployment = await client.get(path)
    meta = mapping(deployment.get("metadata"), "deployment metadata")
    if meta.get("name") != workload.deployment or meta.get("namespace") != workload.namespace:
        raise RecoveryRequired("Unexpected Deployment identity")
    uid = object_identity(deployment)[0]
    spec = mapping(deployment.get("spec"), "deployment spec")
    replicasets = await client.list("/apis/apps/v1" + ns + "/replicasets", workload.selector)
    owned = {object_identity(r)[0] for r in replicasets if _owner(r, "Deployment") == uid}
    pods = await client.list("/api/v1" + ns + "/pods", workload.selector)
    images: set[str] = set()
    if not owned or not pods:
        raise RecoveryRequired("No owned image cohort can attest the controller environment")
    for pod in pods:
        if _owner(pod, "ReplicaSet") not in owned:
            raise RecoveryRequired("Pod selector includes a foreign workload")
        targets = [c for c in _items(mapping(pod.get("status"), "status").get("containerStatuses", []), "statuses") if c.get("name") == workload.container]
        if len(targets) > 1:
            raise RecoveryRequired("Ambiguous target image identity")
        if targets and targets[0].get("imageID"):
            image = targets[0]["imageID"]
            if not isinstance(image, str):
                raise RecoveryRequired("Invalid target image identity")
            if re.search(r"(?:^|[@/:])sha256:[a-f0-9]{64}$", image) is None:
                raise RecoveryRequired("Target imageID must identify an immutable SHA-256 digest")
            images.add(image)
    if len(images) != 1:
        raise RecoveryRequired("Target image identity is missing or heterogeneous")
    latest = await client.get(path)
    if object_identity(latest)[0] != uid or spec_hash(mapping(latest.get("spec"), "latest spec")) != spec_hash(spec):
        raise RecoveryRequired("Deployment changed during environment attestation")
    model.space.validate(policy.baseline)
    if program.warmup_s < collector.policy.rate_window_s + collector.policy.step_s:
        raise ValueError("Warmup must cover rate history and one complete scrape step")
    if sum(s.duration_s for s in program.stages) < max(model.slo.min_duration_s, 2 * collector.policy.step_s):
        raise ValueError("Traffic window is shorter than the measurement protocol")
    binding: dict[str, object] = {"schema": 1, "workload": asdict(workload), "deployment_uid": uid,
        "normalized_spec": spec_hash(configured_spec(spec, workload.container, policy.baseline)), "image_ids": sorted(images),
        "kubernetes_origin": client.base_url, "prometheus_origin": collector.client.base_url,
        "service_origin": service_url.rstrip("/"), "program": asdict(program), "controller_policy": asdict(policy),
        "window_policy": asdict(collector.policy),
        "traffic_service_ref": asdict(traffic_service), "engine_runtime": asdict(engine_runtime)}
    options = model.binding_options
    if set(options) & set(binding):
        raise ValueError("Optimizer policy cannot override workload or runtime binding fields")
    return {**binding, **options}


async def controller_binding(client: KubernetesClient, workload: WorkloadRef, model: TrialOptimizer,
                             collector: TelemetryCollector, service_url: str, program: TrafficProgram,
                             policy: ControllerPolicy, *, traffic_service: ServiceRef,
                             engine_runtime: EngineRuntime | None = None) -> dict[str, object]:
    runtime = EngineRuntime.discover() if engine_runtime is None else engine_runtime
    binding = await _workload_binding(client, workload, model, collector, service_url, program, policy, traffic_service, runtime)
    identity = await ServiceRouteReader(client, workload, traffic_service, service_url).identity()
    binding["traffic_service_identity"] = asdict(identity)
    return binding


class OnlineController:
    """Caller owns opened clients/journals; run owns one Lease until recovery ends."""

    def __init__(self, client: KubernetesClient, workload: WorkloadRef, model: TrialOptimizer,
                 ledger: TrialLedger, operations: Journal, collector: TelemetryCollector,
                 service_url: str, program: TrafficProgram, policy: ControllerPolicy, raw_directory: Path, *,
                 traffic_service: ServiceRef, engine_runtime: EngineRuntime | None = None) -> None:
        self.client, self.workload, self.model, self.ledger = client, workload, model, ledger
        self.operations, self.collector = operations, collector
        self.service_url, self.program, self.policy, self.raw_directory = service_url, program, policy, raw_directory
        self.reader = RuntimeReader(client, workload)
        self.traffic_service = traffic_service
        self.route_reader = ServiceRouteReader(client, workload, traffic_service, service_url)
        self.service_identity = ServiceIdentity.from_dict(mapping(ledger.binding["traffic_service_identity"], "pinned Service"))
        self.engine_runtime = EngineRuntime.discover() if engine_runtime is None else engine_runtime
        self._failure_reset_after = 0
        for event in operations.events:
            if event.get("kind") != "controller_failure_budget_reset":
                continue
            if (set(event) != {"kind", "schema", "after_trial", "holder", "at"}
                    or type(event["schema"]) is not int or event["schema"] != 1
                    or type(event["after_trial"]) is not int or not isinstance(event["holder"], str) or not event["holder"]):
                raise ValueError("Malformed durable failure-budget reset")
            after_trial = event["after_trial"]
            if not self._failure_reset_after <= after_trial <= len(ledger.records):
                raise ValueError("Failure-budget reset disagrees with trial history")
            finite("failure-budget reset time", event["at"])
            self._failure_reset_after = after_trial
        self._running = False

    async def _guard(self, lease: KubernetesLease) -> None:
        await lease.ensure_held()
        await check_capabilities(self.client, self.workload)
        # A failed/recreated traffic Service must not prevent a safe workload rollback.
        # Its live identity and endpoints are checked before traffic and before learning.
        binding = await _workload_binding(self.client, self.workload, self.model, self.collector,
                                           self.service_url, self.program, self.policy, self.traffic_service, self.engine_runtime)
        binding["traffic_service_identity"] = asdict(self.service_identity)
        try:
            self.ledger.verify_binding(binding)
        except ValueError as exc:
            raise RecoveryRequired("Controller environment fingerprint changed") from exc

    async def _no_foreign_pending(self, resize: InPlaceActuator, rollout: RolloutActuator, operation_id: str | None) -> None:
        for intent in (await resize.intent(), await rollout.intent()):
            if intent is not None and intent.state not in ("accepted", "rolled_back") and intent.operation_id != operation_id:
                raise RecoveryRequired("An unrelated remote intent is still pending")

    async def _finalize(self, lease: KubernetesLease, resize: InPlaceActuator, rollout: RolloutActuator) -> TrialRecord:
        record = self.ledger.pending
        if record is None or record.phase != "decided" or record.decision is None:
            raise RecoveryRequired("Finalize requires a durable controller decision")
        await self._guard(lease)
        await self._no_foreign_pending(resize, rollout, record.operation_id)
        if record.route in ("baseline", "unapplied"):
            await self._no_foreign_pending(resize, rollout, None)
            after = await self.reader.snapshot()
        else:
            actor = resize if record.route == "in_place" else rollout
            intent = await actor.intent()
            if intent is None or intent.operation_id != record.operation_id:
                if record.cohort or record.keep_candidate:
                    raise RecoveryRequired("Remote operation disappeared after controller readiness")
                after = await self.reader.snapshot()  # BEGIN persisted, no remote intent was written.
            else:
                if (intent.trial_id != record.proposal.trial_id or intent.candidate != record.proposal.configuration
                        or intent.previous != record.safe_before):
                    raise RecoveryRequired("Remote intent disagrees with the physical trial")
                if record.keep_candidate:
                    if intent.state == "applied":
                        try:
                            after = await actor.accept(record.operation_id)
                        except ActuationError:
                            observed = await actor.intent()
                            if observed is None or observed.operation_id != record.operation_id or observed.state != "applied":
                                raise RecoveryRequired("Acceptance outcome requires a fresh recovery") from None
                            self.ledger.revoke(record.operation_id, "acceptance_cohort_or_state_verification_failed", self.model)
                            after = await actor.rollback(record.operation_id)
                    elif intent.state == "accepted":
                        after = await actor.recover()
                    else:
                        raise RecoveryRequired("A durable accept decision cannot match an unapplied/rolled-back intent")
                elif intent.state == "rolled_back":
                    after = await actor.recover()
                else:
                    after = await actor.rollback(record.operation_id)
        await self._guard(lease)
        after = await self.reader.snapshot()
        pending = self.ledger.pending
        if pending is not None and pending.keep_candidate and self.model.pending == pending.proposal:
            try:
                await self.route_reader.wait_ready(after, self.service_identity,
                    timeout_s=self.policy.route_timeout_s, poll_s=self.policy.route_poll_s)
            except KubernetesError as exc:
                self.ledger.revoke(record.operation_id, "route_verification_failed:" + type(exc).__name__, self.model)
                if record.route not in ("baseline", "unapplied"):
                    actor = resize if record.route == "in_place" else rollout
                    after = await actor.rollback(record.operation_id)
                pending = self.ledger.pending
        if (pending is not None and pending.keep_candidate and self.model.pending == pending.proposal
                and (after.identities != pending.cohort or tuple(p.restarts for p in after.pods) != pending.restarts)):
            self.ledger.revoke(record.operation_id, "cohort_changed_before_learning", self.model)
            if record.route not in ("baseline", "unapplied"):
                actor = resize if record.route == "in_place" else rollout
                after = await actor.rollback(record.operation_id)
        pending = self.ledger.pending
        if pending is not None and pending.keep_candidate and self.model.pending == pending.proposal:
            try:
                kills = sum(before.delta(later) for before, later in zip(pending.memory_events, after.memory_events, strict=True))
                if kills:
                    raise ValueError('Kernel OOM kills increased after applied readiness')
            except (KubernetesError, ValueError) as exc:
                self.ledger.revoke(record.operation_id, 'memory_event_safety_veto:' + type(exc).__name__, self.model)
                if record.route not in ('baseline', 'unapplied'):
                    actor = resize if record.route == 'in_place' else rollout
                    after = await actor.rollback(record.operation_id)
        actual = configuration_of(after)
        completed = self.ledger.complete(record.operation_id, self.model, actual)
        self.operations.append({"kind": "controller_trial_finalized", "operation_id": record.operation_id,
            "actual": actual.to_dict(), "after": asdict(after), "keep_candidate": completed.keep_candidate})
        return completed

    async def _recover(self, lease: KubernetesLease, resize: InPlaceActuator, rollout: RolloutActuator,
                       reason: str = "interrupted_before_durable_decision") -> TrialRecord | None:
        await self._guard(lease)
        self.ledger.verify_model(self.model)
        record = self.ledger.pending
        if record is None and self.model.pending is not None:
            await self._no_foreign_pending(resize, rollout, None)
            actual = configuration_of(await rollout.recover())
            expected = self._expected_safe()
            if actual != expected:
                raise RecoveryRequired("Actual state differs before orphan proposal recovery")
            record = self.ledger.begin(self.model.pending, actual, "unapplied", operation_id=str(uuid4()))
        if record is None:
            await self._no_foreign_pending(resize, rollout, None)
            return None
        if record.decision is None:
            self.ledger.decide(record.operation_id, failure=reason)
        return await self._finalize(lease, resize, rollout)

    def _expected_safe(self) -> Configuration:
        if not self.ledger.records:
            return self.policy.baseline
        previous = self.ledger.records[-1]
        if previous.phase != "complete":
            raise RecoveryRequired("Resolve the current trial before selecting a safe configuration")
        return previous.proposal.configuration if previous.keep_candidate else previous.safe_before

    def _reference(self, context: LoadContext, actual: Configuration) -> float | None:
        epoch = self.model.epoch_for(context)
        for record in reversed(self.ledger.records):
            if record.proposal.trial_id <= self._failure_reset_after:
                break
            if (record.phase == "complete" and record.keep_candidate and record.proposal.configuration == actual
                    and record.proposal.context == context and record.proposal.epoch == epoch
                    and record.decision is not None and record.decision.measurement is not None):
                result = assess(actual, record.decision.measurement, self.model.slo, self.model.policy)
                if result.feasible:
                    return result.objective
        return None

    async def _route(self, resize: InPlaceActuator, before: RuntimeSnapshot) -> Route:
        proposal = self.model.pending
        if proposal is None:
            raise RecoveryRequired("Routing requires a pending proposal")
        if proposal.mode == "baseline":
            return "baseline"
        if self.policy.route != "auto":
            return self.policy.route
        capabilities = await check_capabilities(self.client, self.workload)
        if not capabilities.resize:
            return "rollout"
        try:
            resize.validate_candidate(proposal.configuration, before)
        except RolloutRequired:
            return "rollout"
        return "in_place"

    async def _measure(self, lease: KubernetesLease, resize: InPlaceActuator, rollout: RolloutActuator,
                       record: TrialRecord, scale: float) -> TrialRecord:
        await self._guard(lease)
        region = self.policy.change_limits.region(self.model.space, record.safe_before)
        self.operations.append({"kind": "controller_change_region", "operation_id": record.operation_id,
                                "safe_before": record.safe_before.to_dict(), "region": asdict(region)})
        self.policy.change_limits.validate_change(self.model.space, record.safe_before, record.proposal.configuration)
        current = await self.reader.snapshot()
        if configuration_of(current) != record.safe_before:
            raise RecoveryRequired("Actual configuration changed before the bounded trial apply")
        _ = current.memory_events  # Require the sensor before any new resource mutation.
        self.operations.append({'kind': 'controller_pre_apply_runtime', 'operation_id': record.operation_id,
                                'runtime': asdict(current)})
        if record.route == "baseline":
            before = current
        else:
            actor = resize if record.route == "in_place" else rollout
            applied = await actor.apply(record.proposal.configuration, record.proposal.trial_id, operation_id=record.operation_id)
            before = applied.after
        if configuration_of(before) != record.proposal.configuration:
            raise RecoveryRequired("Actual configuration differs before measurement")
        prior = {pod.identity: (pod.restarts, events) for pod, events in zip(current.pods, current.memory_events, strict=True)}
        for pod, events in zip(before.pods, before.memory_events, strict=True):
            previous = prior.get(pod.identity)
            if previous is not None:
                if pod.restarts != previous[0] or previous[1].delta(events):
                    raise RecoveryRequired('Kernel OOM kill or restart occurred while applying the candidate')
            elif record.route != 'rollout' or pod.restarts or events.oom_kills:
                raise RecoveryRequired('New trial container already restarted or suffered a kernel OOM kill')
        route_before = await self.route_reader.wait_ready(before, self.service_identity,
            timeout_s=self.policy.route_timeout_s, poll_s=self.policy.route_poll_s)
        self.operations.append({"kind": "controller_route_before", "operation_id": record.operation_id, "proof": asdict(route_before)})
        self.ledger.applied(record.operation_id, before.identities, tuple(p.restarts for p in before.pods), before.memory_events)
        self.ledger.measuring(record.operation_id)
        raw_log = self.raw_directory / f"trial-{record.proposal.trial_id}-{record.operation_id}.requests.jsonl"
        stages = self.program.scaled(scale)
        traffic_duration_s = self.program.warmup_s + sum(stage.duration_s for stage in stages)
        clock_before = ClockSample.capture()
        intermediate_clocks: list[ClockSample] = []
        sampler = asyncio.create_task(_sample_traffic_clock(intermediate_clocks, min(1.0, traffic_duration_s / 3)))
        try:
            warmup, load = await run_load(self.service_url, stages, self.program.runner,
                                         raw_log, warmup_s=self.program.warmup_s, clock=clock_before)
        finally:
            clock_after = ClockSample.capture()
            sampler.cancel()
            traffic_clock = {"before": asdict(clock_before), "after": asdict(clock_after)}
            try:
                self.operations.append({"kind": "controller_traffic_clock", "operation_id": record.operation_id,
                    "trial_id": record.proposal.trial_id, "traffic_clock": traffic_clock,
                    "intermediate_clocks": [asdict(sample) for sample in intermediate_clocks],
                    "offset_change_bound_s": clock_before.offset_change_bound(clock_after),
                    "offset_budget_s": self.collector.policy.clock_offset_budget_s})
            finally:
                await asyncio.gather(sampler, return_exceptions=True)
        after = await self.reader.snapshot()
        route_after = await self.route_reader.prove(after, self.service_identity)
        self.operations.append({"kind": "controller_route_after", "operation_id": record.operation_id, "proof": asdict(route_after)})
        route_before.verify_bracket(route_after)
        scope = MetricScope(self.workload.namespace, self.workload.container, before.identities, record.proposal.trial_id)
        if not (max(before.completed_at, route_before.observed_at) <= clock_before.wall
                and clock_after.wall <= min(after.started_at, route_after.observed_at)):
            raise TelemetryError("Runtime or route snapshot is outside its local clock boundary")
        try:
            projection = fit_projection([clock_before, *intermediate_clocks, clock_after],
                max_gap_s=MAX_SAMPLE_GAP_S, residual_budget_s=self.collector.policy.clock_offset_budget_s)
            query_window = (projection.traffic_time_to_utc(load.started_at),
                            projection.traffic_time_to_utc(load.offered_end_at))
            warmup_window = ((projection.traffic_time_to_utc(warmup.started_at),
                              projection.traffic_time_to_utc(warmup.offered_end_at)) if warmup is not None else None)
        except ValueError as error:
            raise TelemetryError(f"Traffic UTC projection rejected: {error}") from error
        runtime = replace(before.window_to(after), observed_before=clock_before.wall,
                          observed_after=clock_before.project(clock_after.monotonic_before))
        report = await self.collector.collect(scope, load, runtime, query_window_utc=query_window)
        # Retain raw telemetry and traffic provenance before recording the decision.
        self.operations.append({"kind": "controller_measurement", "operation_id": record.operation_id,
            "raw_log": str(raw_log.resolve()), "warmup": asdict(warmup) if warmup is not None else None,
            "load": asdict(load), "report": asdict(report), "runtime_before": asdict(before), "runtime_after": asdict(after),
            "traffic_clock": traffic_clock, "warmup_window_utc": warmup_window,
            "route_before": asdict(route_before), "route_after": asdict(route_after)})
        await self._guard(lease)
        self.ledger.decide(record.operation_id, report.measurement)
        return await self._finalize(lease, resize, rollout)

    async def _with_stop(self, lease: KubernetesLease, resize: InPlaceActuator, rollout: RolloutActuator,
                         record: TrialRecord, scale: float, stop: asyncio.Event | None) -> TrialRecord:
        trial = asyncio.create_task(self._measure(lease, resize, rollout, record, scale))
        waiter = asyncio.create_task(stop.wait()) if stop is not None else None
        try:
            if waiter is None:
                return await trial
            done, _ = await asyncio.wait((trial, waiter), return_when=asyncio.FIRST_COMPLETED)
            if trial in done:
                return await trial
            trial.cancel()
            await asyncio.gather(trial, return_exceptions=True)
            raise StopRequested("Stop requested during physical trial")
        finally:
            trial.cancel()
            pending: list[asyncio.Task[object]] = [cast(asyncio.Task[object], trial)]
            if waiter is not None:
                waiter.cancel()
                pending.append(cast(asyncio.Task[object], waiter))
            await asyncio.gather(*pending, return_exceptions=True)

    async def _bounded_recovery(self, lease: KubernetesLease, resize: InPlaceActuator,
                                rollout: RolloutActuator, reason: str) -> TrialRecord | None:
        async with asyncio.timeout(self.policy.shutdown_timeout_s):
            return await self._recover(lease, resize, rollout, reason)

    async def run(self, scales: Sequence[float], *, stop: asyncio.Event | None = None,
                  reset_failure_budget: bool = False) -> tuple[TrialRecord, ...]:
        """Each scale consumes one physical trial, including required calibration.

        A fixed normalized traffic shape is bound to history. Only its overall
        arrival intensity varies here; distinct programs require distinct runs.
        """
        if self._running:
            raise RuntimeError("Controller is already running")
        if type(reset_failure_budget) is not bool:
            raise ValueError("Failure-budget reset must be an explicit boolean")
        for scale in scales:
            self.program.scaled(scale)
        self._running = True
        initial_count = len(self.ledger.records) - int(self.ledger.pending is not None)
        try:
            async with KubernetesLease(self.client, self.workload.namespace, policy=self.policy.lease,
                                       acquire_timeout_s=self.policy.lease_acquire_timeout_s) as lease:
                resize = InPlaceActuator(self.client, self.workload, lease, self.operations, self.policy.resize)
                rollout = RolloutActuator(self.client, self.workload, lease, self.operations, self.policy.rollout)
                await self._recover(lease, resize, rollout)
                if configuration_of(await rollout.recover()) != self._expected_safe():
                    raise RecoveryRequired("Startup actual configuration differs from durable safe state")
                if reset_failure_budget:
                    self.operations.append({"kind": "controller_failure_budget_reset", "schema": 1,
                        "after_trial": len(self.ledger.records), "holder": lease.holder, "at": time.time()})
                    self._failure_reset_after = len(self.ledger.records)
                failures = 0
                for previous in reversed(self.ledger.records):
                    if previous.proposal.trial_id <= self._failure_reset_after:
                        break
                    if previous.decision is not None and previous.decision.failure is None and previous.revocation is None:
                        break
                    failures += 1
                if failures >= self.policy.max_consecutive_failures and scales:
                    raise TrialFailureLimit("Persisted consecutive failure budget exhausted")
                for scale in scales:
                    if stop is not None and stop.is_set():
                        break
                    await self._guard(lease)
                    before = await rollout.recover()  # Reconcile an accepted resize onto replacement Pods.
                    actual = configuration_of(before)
                    if actual != self._expected_safe():
                        raise RecoveryRequired("Actual configuration differs from the last completed trial")
                    await self.route_reader.wait_ready(before, self.service_identity,
                        timeout_s=self.policy.route_timeout_s, poll_s=self.policy.route_poll_s)
                    context = self.program.context(scale)
                    reference = self._reference(context, actual)
                    region = self.policy.change_limits.region(self.model.space, actual)
                    proposal = self.model.ask(context, baseline=actual if reference is None else None, region=region)
                    try:
                        route = await self._route(resize, before)
                        record = self.ledger.begin(proposal, actual, route, operation_id=str(uuid4()),
                                                   reference_objective=reference if route != "baseline" else None)
                        result = await self._with_stop(lease, resize, rollout, record, scale, stop)
                    except asyncio.CancelledError:
                        recovery = asyncio.create_task(self._bounded_recovery(lease, resize, rollout, "controller_cancelled"))
                        try:
                            await asyncio.shield(recovery)
                        except asyncio.CancelledError:
                            await recovery
                        raise
                    except Exception as exc:
                        self.operations.append({"kind": "controller_trial_error", "trial_id": proposal.trial_id,
                                                "error_type": type(exc).__name__, "error": str(exc)[:2048]})
                        recovered = await self._bounded_recovery(lease, resize, rollout, "trial_error:" + type(exc).__name__)
                        if isinstance(exc, StopRequested):
                            break
                        if recovered is None:
                            raise
                        result = recovered
                    if result.route == "baseline" and not result.keep_candidate:
                        raise BaselineRejected("Baseline did not pass calibration; exploration is disabled")
                    failures = failures + 1 if result.decision is None or result.decision.failure is not None or result.revocation is not None else 0
                    if failures >= self.policy.max_consecutive_failures:
                        raise TrialFailureLimit("Consecutive failed trial budget exhausted")
                    if self.policy.cooldown_s:
                        if stop is None:
                            await asyncio.sleep(self.policy.cooldown_s)
                        else:
                            try:
                                await asyncio.wait_for(stop.wait(), self.policy.cooldown_s)
                            except TimeoutError:
                                continue
                return self.ledger.records[initial_count:]
        finally:
            self._running = False
