"""Durable JVM/template rollouts, promotion and restoration of actual safe config."""
from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import time
from dataclasses import asdict, dataclass, replace
from typing import cast
from uuid import UUID

from .actuation import (INTENT_ANNOTATION, ROLLOUT_ANNOTATION, ActuationError, InPlaceActuator,
    IntentState, RecoveryRequired, ResizePolicy, ResourceIntent, configuration_of, resources_for, planned_operation_id)
from .coordination import KubernetesLease, check_capabilities
from .domain import Configuration, finite, integer
from .journal import Journal, canonical, mapping
from .kubernetes import (KubernetesClient, KubernetesStatusError, KubernetesTransition,
    KubernetesWriteUncertain, RuntimeReader, RuntimeSnapshot, WorkloadRef, object_identity)
from .telemetry import PodIdentity


def _objects(value: object, name: str) -> list[dict[str, object]]:
    if not isinstance(value, list):
        raise RecoveryRequired("Invalid " + name)
    return [mapping(v, name) for v in cast(list[object], value)]


def spec_hash(spec: dict[str, object]) -> str:
    return hashlib.sha256(canonical(spec)).hexdigest()


def heap_options(value: str, config: Configuration) -> str:
    """Preserve raw non-heap tokens/quotes; this is JVM option parsing, not a shell."""
    tokens: list[tuple[str, str]] = []
    start, quote, decoded = 0, "", ""
    active = False
    for index, char in enumerate(value):
        whitespace = char in " \t\r\n\v\f"
        if not active and whitespace:
            continue
        if not active:
            start, active = index, True
        if char in ("'", '"') and (not quote or char == quote):
            quote = "" if quote else char
        elif whitespace and not quote:
            tokens.append((value[start:index], decoded))
            decoded, active = "", False
        else:
            decoded += char
    if quote:
        raise ActuationError("JAVA_TOOL_OPTIONS has an unmatched quote")
    if active:
        tokens.append((value[start:], decoded))
    kept: list[str] = []
    seen: set[str] = set()
    desired = {"-Xms": f"-Xms{config.xms_mib}m", "-Xmx": f"-Xmx{config.xmx_mib}m"}
    for raw, token in tokens:
        key = next((k for k in desired if token.startswith(k)), None)
        if key is None:
            kept.append(raw)
        elif key not in seen:
            kept.append(desired[key])
            seen.add(key)
    kept.extend(value for key, value in desired.items() if key not in seen)
    return " ".join(kept)


def configured_spec(original: dict[str, object], container_name: str, config: Configuration) -> dict[str, object]:
    spec = copy.deepcopy(original)
    pod = mapping(mapping(spec.get("template"), "template").get("spec"), "Pod template spec")
    containers = _objects(pod.get("containers"), "template containers")
    selected = [c for c in containers if c.get("name") == container_name]
    if len(selected) != 1:
        raise ActuationError("Rollout target container is missing or ambiguous")
    container = selected[0]
    env = _objects(container.get("env", []), "environment")
    options = [e for e in env if e.get("name") == "JAVA_TOOL_OPTIONS"]
    if len(options) > 1 or options and ("valueFrom" in options[0] or not isinstance(options[0].get("value"), str)):
        raise ActuationError("Literal unambiguous JAVA_TOOL_OPTIONS is required")
    for entry in env:
        if entry.get("name") in ("JDK_JAVA_OPTIONS", "_JAVA_OPTIONS"):
            raise ActuationError("Competing JVM option environment requires explicit integration")
    for key in ("command", "args"):
        raw = container.get(key)
        if raw is None:
            continue
        if not isinstance(raw, list) or any(not isinstance(v, str) for v in cast(list[object], raw)):
            raise ActuationError("Container command/args must be a string array")
        if any("-Xms" in v or "-Xmx" in v for v in cast(list[str], raw)):
            raise ActuationError("Heap flags in container command/args conflict with JAVA_TOOL_OPTIONS")
    old = cast(str, options[0]["value"]) if options else ""
    if options:
        options[0]["value"] = heap_options(old, config)
    else:
        env.append({"name": "JAVA_TOOL_OPTIONS", "value": heap_options(old, config)})
    container["env"] = env
    resources = copy.deepcopy(mapping(container.get("resources"), "template resources"))
    for group, values in resources_for(config).to_api().items():
        merged = dict(mapping(resources.get(group), group))
        merged.update(mapping(values, group))
        resources[group] = merged
    container["resources"] = resources
    return spec


def _cohort(value: object) -> tuple[PodIdentity, ...]:
    entries = _objects(value, "recorded cohort")
    if any(set(e) != {"name", "uid", "jvm_run_id", "container_id"} or not all(isinstance(v, str) for v in e.values()) for e in entries):
        raise ValueError("Invalid cohort fields")
    return tuple(PodIdentity(**cast(dict[str, str], e)) for e in entries)


@dataclass(frozen=True, slots=True)
class RolloutPolicy:
    timeout_s: float = 180
    poll_s: float = 0.5
    native_reserve_mib: int = 128

    def __post_init__(self) -> None:
        finite("rollout timeout", self.timeout_s, 1e-6)
        finite("rollout poll", self.poll_s, 1e-6)
        integer("native reserve", self.native_reserve_mib)


@dataclass(frozen=True, slots=True)
class RolloutIntent:
    operation_id: str
    deployment_uid: str
    trial_id: int
    holder: str
    state: IntentState
    previous: Configuration
    candidate: Configuration
    baseline_spec: dict[str, object]
    candidate_spec: dict[str, object]
    rollback_spec: dict[str, object]
    archived_resource_intent: str | None
    original_cohort: tuple[PodIdentity, ...]
    applied_cohort: tuple[PodIdentity, ...] = ()
    applied_restarts: tuple[int, ...] = ()
    schema: int = 1

    def __post_init__(self) -> None:
        if str(UUID(self.operation_id)) != self.operation_id or not self.deployment_uid or not self.holder:
            raise ValueError("Invalid rollout identity")
        integer("trial id", self.trial_id)
        if type(self.schema) is not int or self.schema != 1 or self.state not in ("applying", "applied", "accepted", "rolling_back", "rolled_back"):
            raise ValueError("Unsupported rollout state/schema")
        if not self.original_cohort or len(self.applied_cohort) != len(self.applied_restarts):
            raise ValueError("Rollout must retain original/applied cohorts")
        for count in self.applied_restarts:
            integer("applied restart count", count, 0)
        for spec in (self.baseline_spec, self.candidate_spec, self.rollback_spec):
            mapping(spec, "recorded Deployment spec")

    def encode(self) -> str:
        result = json.dumps(asdict(self), allow_nan=False, sort_keys=True, separators=(",", ":"))
        if len(result.encode("utf-8")) > 131072:
            raise ActuationError("Rollout intent exceeds its annotation byte budget")
        return result

    @classmethod
    def decode(cls, value: object) -> RolloutIntent:
        try:
            if not isinstance(value, str) or len(value.encode("utf-8")) > 131072:
                raise ValueError("Rollout intent is not bounded JSON")
            obj = mapping(json.loads(value), "rollout intent")
            if set(obj) != set(cls.__dataclass_fields__):
                raise ValueError("Rollout fields differ from schema")
            for k in ("operation_id", "deployment_uid", "holder", "state"):
                if not isinstance(obj[k], str):
                    raise ValueError("Rollout identity/state must be strings")
            if obj["archived_resource_intent"] is not None and not isinstance(obj["archived_resource_intent"], str):
                raise ValueError("Archived resource intent must be a string or null")
            if not isinstance(obj["applied_restarts"], list):
                raise ValueError("Restart counts must be an array")
            return cls(cast(str, obj["operation_id"]), cast(str, obj["deployment_uid"]), cast(int, obj["trial_id"]),
                cast(str, obj["holder"]), cast(IntentState, obj["state"]),
                Configuration.from_dict(cast(dict[str, int], mapping(obj["previous"], "previous config"))),
                Configuration.from_dict(cast(dict[str, int], mapping(obj["candidate"], "candidate config"))),
                mapping(obj["baseline_spec"], "baseline spec"), mapping(obj["candidate_spec"], "candidate spec"),
                mapping(obj["rollback_spec"], "rollback spec"), obj["archived_resource_intent"],
                _cohort(obj["original_cohort"]), _cohort(obj["applied_cohort"]),
                tuple(cast(list[int], obj["applied_restarts"])), cast(int, obj["schema"]))
        except (ValueError, TypeError, KeyError) as exc:
            raise RecoveryRequired("Rollout intent cannot be verified") from exc


@dataclass(frozen=True, slots=True)
class RolloutSample:
    observed_at: float
    generation: int
    observed_generation: int | None
    ready: int | None
    updated: int | None
    available: int | None


@dataclass(frozen=True, slots=True)
class RolloutResult:
    intent: RolloutIntent
    before: RuntimeSnapshot
    after: RuntimeSnapshot
    elapsed_s: float
    requires_new_pods: bool
    availability: tuple[RolloutSample, ...]


class RolloutActuator:
    def __init__(self, client: KubernetesClient, workload: WorkloadRef, lease: KubernetesLease,
                 journal: Journal, policy: RolloutPolicy = RolloutPolicy()) -> None:
        if lease.client is not client or lease.namespace != workload.namespace:
            raise ValueError("Rollout must share client/namespace with its active Lease")
        self.client, self.workload, self.lease, self.journal, self.policy = client, workload, lease, journal, policy
        self.reader = RuntimeReader(client, workload)
        self.path = f"/apis/apps/v1/namespaces/{workload.namespace}/deployments/{workload.deployment}"
        self._lock = lease.operation_lock

    async def _guard(self) -> None:
        await check_capabilities(self.client, self.workload)  # VPA interlock; resize need not exist.
        await self.lease.ensure_held()

    async def _deployment(self) -> dict[str, object]:
        obj = await self.client.get(self.path)
        meta = mapping(obj.get("metadata"), "metadata")
        if meta.get("name") != self.workload.deployment or meta.get("namespace") != self.workload.namespace:
            raise RecoveryRequired("Rollout Deployment identity differs")
        return obj

    @staticmethod
    def _annotations(obj: dict[str, object]) -> dict[str, object]:
        return mapping(mapping(obj.get("metadata"), "metadata").get("annotations", {}), "annotations")

    def _intent(self, obj: dict[str, object]) -> RolloutIntent | None:
        a = self._annotations(obj)
        return RolloutIntent.decode(a[ROLLOUT_ANNOTATION]) if ROLLOUT_ANNOTATION in a else None

    async def intent(self) -> RolloutIntent | None:
        return self._intent(await self._deployment())

    def _bind(self, obj: dict[str, object], intent: RolloutIntent, hashes: set[str]) -> None:
        if object_identity(obj)[0] != intent.deployment_uid or spec_hash(mapping(obj.get("spec"), "spec")) not in hashes:
            raise RecoveryRequired("Deployment spec/UID changed outside rollout intent")

    async def _mutate(self, desired: RolloutIntent, expected: RolloutIntent | None, hashes: set[str],
                      target_spec: dict[str, object] | None = None, resource: str | None = None) -> None:
        for attempt in range(3):
            await self._guard()
            obj = await self._deployment()
            self._bind(obj, desired, hashes)
            annotations = dict(self._annotations(obj))
            if self._intent(obj) != expected or annotations.get(INTENT_ANNOTATION) != resource:
                raise RecoveryRequired("A resource/rollout operation changed before atomic handoff")
            annotations.pop(INTENT_ANNOTATION, None)
            annotations[ROLLOUT_ANNOTATION] = desired.encode()
            changes: list[dict[str, object]] = [{"op": "add", "path": "/metadata/annotations", "value": annotations}]
            if target_spec is not None:
                changes.append({"op": "add", "path": "/spec", "value": target_spec})
            target_hash = spec_hash(target_spec) if target_spec is not None else spec_hash(mapping(obj.get("spec"), "spec"))
            self.journal.append({"kind": "rollout_write_pending", "intent": asdict(desired), "attempt": attempt})
            self.lease.check_local()
            try:
                await self.client.patch(self.path, obj, changes)
            except KubernetesWriteUncertain:
                observed = await self._deployment()
                self._bind(observed, desired, {target_hash})
                if self._intent(observed) != desired or INTENT_ANNOTATION in self._annotations(observed):
                    raise RecoveryRequired("Atomic rollout write outcome is unknown") from None
            except KubernetesStatusError as exc:
                if exc.status not in (409, 422):
                    raise
                observed = await self._deployment()
                self._bind(observed, desired, hashes)
                if (object_identity(observed)[1] != object_identity(obj)[1] and self._intent(observed) == expected
                        and self._annotations(observed).get(INTENT_ANNOTATION) == resource):
                    continue
                raise
            self.journal.append({"kind": "rollout_write_confirmed", "operation_id": desired.operation_id, "state": desired.state})
            return
        raise RecoveryRequired("Rollout CAS budget exhausted")

    def _sample(self, obj: dict[str, object]) -> RolloutSample:
        meta, status = mapping(obj.get("metadata"), "metadata"), mapping(obj.get("status"), "status")
        def count(value: object) -> int | None:
            if value is None:
                return None
            if type(value) is not int or value < 0:
                raise ActuationError("Invalid rollout availability counter")
            return value
        generation = meta.get("generation")
        if type(generation) is not int or generation < 1:
            raise ActuationError("Invalid rollout generation")
        return RolloutSample(time.time(), generation, count(status.get("observedGeneration")),
            count(status.get("readyReplicas")), count(status.get("updatedReplicas")), count(status.get("availableReplicas")))

    async def _wait(self, intent: RolloutIntent, spec: dict[str, object], config: Configuration,
                    samples: list[RolloutSample], *, require_new: bool = False, fail_fast: bool = False) -> RuntimeSnapshot:
        try:
            async with asyncio.timeout(self.policy.timeout_s):
                while True:
                    obj = await self._deployment()
                    self._bind(obj, intent, {spec_hash(spec)})
                    sample = self._sample(obj)
                    samples.append(sample)
                    self.lease.check_local()
                    try:
                        snapshot = await self.reader.snapshot()
                        actual = configuration_of(snapshot)
                    except KubernetesTransition:
                        snapshot, actual = None, None
                    except ActuationError:
                        snapshot, actual = None, None
                    if snapshot is not None and actual == config:
                        old_uids = {p.uid for p in intent.original_cohort}
                        old_jvms = {p.jvm_run_id for p in intent.original_cohort}
                        if not require_new or not any(p.uid in old_uids or p.jvm_run_id in old_jvms for p in snapshot.identities):
                            return snapshot
                    status = mapping(obj.get("status"), "status")
                    if fail_fast and sample.observed_generation is not None and sample.observed_generation >= sample.generation:
                        conditions = _objects(status.get("conditions", []), "Deployment conditions")
                        if any((c.get("type"), c.get("status")) == ("ReplicaFailure", "True")
                               or (c.get("type"), c.get("status"), c.get("reason")) == ("Progressing", "False", "ProgressDeadlineExceeded") for c in conditions):
                            raise ActuationError("Deployment controller reported failed rollout")
                    await asyncio.sleep(self.policy.poll_s)
        except TimeoutError as exc:
            raise ActuationError("Rollout did not reach the actual candidate before deadline") from exc

    async def apply(self, config: Configuration, trial_id: int, *, operation_id: str | None = None) -> RolloutResult:
        integer("trial id", trial_id)
        planned = planned_operation_id(operation_id)
        if config.xmx_mib + self.policy.native_reserve_mib > config.memory_limit_mib:
            raise ActuationError("Rollout violates native memory reserve")
        async with self._lock:
            started = time.perf_counter()
            await self._guard()
            obj = await self._deployment()
            old = self._intent(obj)
            if old is not None and old.state not in ("accepted", "rolled_back"):
                raise RecoveryRequired("Recover or assess the existing rollout first")
            raw_resource = self._annotations(obj).get(INTENT_ANNOTATION)
            resource = ResourceIntent.decode(raw_resource) if raw_resource is not None else None
            if resource is not None and resource.state not in ("accepted", "rolled_back"):
                raise RecoveryRequired("Recover or assess the in-place trial before rollout")
            before = await self.reader.snapshot()
            previous = configuration_of(before)
            baseline = copy.deepcopy(mapping(obj.get("spec"), "baseline spec"))
            if object_identity(obj)[0] != before.deployment_uid or spec_hash(baseline) != spec_hash(mapping((await self._deployment()).get("spec"), "spec")):
                raise RecoveryRequired("Deployment changed while preparing rollout")
            if resource is not None and (resource.deployment_uid != before.deployment_uid or resource.spec_fingerprint != spec_hash(baseline)
                    or previous != (resource.candidate if resource.state == "accepted" else resource.previous)):
                raise RecoveryRequired("Actual in-place config differs from durable accepted state")
            candidate_raw = configured_spec(baseline, self.workload.container, config)
            rollback_raw = configured_spec(baseline, self.workload.container, previous)
            candidate_preview = await self.client.preview_patch(self.path, obj,
                [{"op": "add", "path": "/spec", "value": candidate_raw}])
            rollback_preview = await self.client.preview_patch(self.path, obj,
                [{"op": "add", "path": "/spec", "value": rollback_raw}])
            candidate = mapping(candidate_preview.get("spec"), "canonical candidate spec")
            rollback = mapping(rollback_preview.get("spec"), "canonical rollback spec")
            if old is not None and old.operation_id == planned:
                raise RecoveryRequired("Operation identity already exists; recover it instead of reapplying")
            if resource is not None and resource.operation_id == planned:
                raise RecoveryRequired("Operation identity belongs to a resource intent")
            intent = RolloutIntent(planned, before.deployment_uid, trial_id, self.lease.holder, "applying",
                previous, config, baseline, candidate, rollback, cast(str | None, raw_resource), before.identities)
            samples: list[RolloutSample] = []
            self.journal.append({"kind": "rollout_trial_begin", "intent": asdict(intent), "before": asdict(before)})
            await self._mutate(intent, old, {spec_hash(baseline)}, candidate, cast(str | None, raw_resource))
            try:
                novel = mapping(candidate.get("template"), "candidate template") != mapping(baseline.get("template"), "baseline template")
                after = await self._wait(intent, candidate, config, samples, require_new=novel, fail_fast=True)
                applied = replace(intent, state="applied", applied_cohort=after.identities, applied_restarts=tuple(p.restarts for p in after.pods))
                await self._mutate(applied, intent, {spec_hash(candidate)})
                settled = await self._wait(applied, candidate, config, samples, require_new=novel)
                return RolloutResult(applied, before, settled, time.perf_counter() - started, novel, tuple(samples))
            except Exception as exc:
                self.journal.append({"kind": "rollout_trial_failed", "operation_id": intent.operation_id,
                    "error_type": type(exc).__name__, "availability": [asdict(s) for s in samples],
                    "elapsed_s": time.perf_counter() - started})
                try:
                    await self._rollback(intent.operation_id)
                except Exception as rollback_error:
                    raise RecoveryRequired("Rollout failed; durable rollback needs recovery") from rollback_error
                raise

    async def _rollback(self, operation_id: str) -> RuntimeSnapshot:
        old = await self.intent()
        if old is None or old.operation_id != operation_id:
            raise RecoveryRequired("Rollback does not match current rollout intent")
        hashes = {spec_hash(s) for s in (old.baseline_spec, old.candidate_spec, old.rollback_spec)}
        rolling = replace(old, state="rolling_back", holder=self.lease.holder)
        await self._mutate(rolling, old, hashes, old.rollback_spec)
        samples: list[RolloutSample] = []
        await self._wait(rolling, old.rollback_spec, old.previous, samples)
        completed = replace(rolling, state="rolled_back")
        await self._mutate(completed, rolling, {spec_hash(old.rollback_spec)})
        after = await self._wait(completed, old.rollback_spec, old.previous, samples)
        self.journal.append({"kind": "rollout_rollback_confirmed", "operation_id": operation_id, "after": asdict(after), "availability": [asdict(s) for s in samples]})
        return after

    async def rollback(self, operation_id: str) -> RuntimeSnapshot:
        async with self._lock:
            return await self._rollback(operation_id)

    async def accept(self, operation_id: str) -> RuntimeSnapshot:
        async with self._lock:
            old = await self.intent()
            if old is None or old.operation_id != operation_id or old.state != "applied":
                raise RecoveryRequired("Only the matching applied rollout can be accepted")
            after = await self._wait(old, old.candidate_spec, old.candidate, [])
            if after.identities != old.applied_cohort or tuple(p.restarts for p in after.pods) != old.applied_restarts:
                raise ActuationError("Rollout trial cohort changed before acceptance")
            accepted = replace(old, state="accepted", holder=self.lease.holder)
            await self._mutate(accepted, old, {spec_hash(old.candidate_spec)})
            return await self._wait(accepted, old.candidate_spec, old.candidate, [])

    async def recover(self) -> RuntimeSnapshot:
        async with self._lock:
            obj = await self._deployment()
            old = self._intent(obj)
            if INTENT_ANNOTATION not in self._annotations(obj):
                if old is None:
                    return await self.reader.snapshot()
                if old.state not in ("accepted", "rolled_back"):
                    return await self._rollback(old.operation_id)
                spec, config = (old.candidate_spec, old.candidate) if old.state == "accepted" else (old.rollback_spec, old.previous)
                return await self._wait(old, spec, config, [])
            if old is not None and old.state not in ("accepted", "rolled_back"):
                raise RecoveryRequired("Mixed pending resource and rollout intents are inconsistent")
        # Delegate outside the shared operation lock; the in-place actor rechecks guards.
        delegated_policy = ResizePolicy(self.policy.timeout_s, self.policy.poll_s, self.policy.native_reserve_mib)
        return await InPlaceActuator(self.client, self.workload, self.lease, self.journal, delegated_policy).recover()
