"""Durable cohort-wide Pod resize, rollback and post-crash reconciliation."""
from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import re
import time
from dataclasses import asdict, dataclass, replace
from typing import Literal, cast
from uuid import UUID, uuid4

from .coordination import KubernetesLease, check_capabilities
from .domain import Configuration, finite, integer
from .journal import Journal, canonical, mapping
from .kubernetes import (ContainerResources, KubernetesClient, KubernetesDataError,
    KubernetesError, KubernetesTransition, KubernetesWriteUncertain,
    KubernetesStatusError, RuntimeReader, RuntimeSnapshot, WorkloadRef, object_identity)
from .telemetry import PodIdentity

INTENT_ANNOTATION = "research.jvm-opt/resource-intent"
ROLLOUT_ANNOTATION = "research.jvm-opt/rollout-intent"
IntentState = Literal["applying", "applied", "accepted", "rolling_back", "rolled_back"]


class ActuationError(KubernetesError):
    """An operation was rejected or failed; no fabricated successful observation."""


class RolloutRequired(ActuationError):
    """This configuration cannot be applied without a measured JVM/Pod rollout."""


class RecoveryRequired(ActuationError):
    """Durable intent remains; a lease-owning controller must recover it first."""


def _objects(value: object, name: str) -> list[dict[str, object]]:
    if not isinstance(value, list):
        raise KubernetesDataError("Invalid " + name)
    return [mapping(v, name) for v in cast(list[object], value)]


def resources_for(config: Configuration) -> ContainerResources:
    return ContainerResources(config.cpu_request_m, config.cpu_limit_m,
                              config.memory_request_mib * 1024 ** 2, config.memory_limit_mib * 1024 ** 2)


def planned_operation_id(value: str | None) -> str:
    """Validate a controller's durable operation identity before any API call."""
    if value is None:
        return str(uuid4())
    if str(UUID(value)) != value:
        raise ValueError("Operation identity must be a canonical UUID")
    return value


def configuration_of(snapshot: RuntimeSnapshot) -> Configuration:
    values: list[Configuration] = []
    for pod in snapshot.pods:
        r = pod.desired_resources
        if r != pod.applied_resources:
            raise ActuationError("Desired resources are not fully applied")
        sizes = (pod.initial_heap_bytes, pod.maximum_heap_bytes, r.memory_request_bytes, r.memory_limit_bytes)
        if any(v % 1024 ** 2 for v in sizes):
            raise ActuationError("Actual heap/resources are outside the whole-MiB experiment contract")
        values.append(Configuration(sizes[0] // 1024 ** 2, sizes[1] // 1024 ** 2,
                                    r.cpu_request_m, r.cpu_limit_m, sizes[2] // 1024 ** 2, sizes[3] // 1024 ** 2))
    if not values or any(value != values[0] for value in values):
        raise ActuationError("A stable homogeneous configuration is required before a new trial")
    return values[0]


@dataclass(frozen=True, slots=True)
class ResizePolicy:
    timeout_s: float = 90
    poll_s: float = 0.25
    native_reserve_mib: int = 128

    def __post_init__(self) -> None:
        finite("resize timeout", self.timeout_s, 1e-6)
        finite("resize poll", self.poll_s, 1e-6)
        integer("native reserve", self.native_reserve_mib)


@dataclass(frozen=True, slots=True)
class ResourceIntent:
    operation_id: str
    deployment_uid: str
    generation: int
    spec_fingerprint: str
    trial_id: int
    holder: str
    state: IntentState
    previous: Configuration
    candidate: Configuration
    cohort: tuple[PodIdentity, ...]
    restarts: tuple[int, ...]
    schema: int = 1

    def __post_init__(self) -> None:
        if str(UUID(self.operation_id)) != self.operation_id or not self.deployment_uid or not self.holder:
            raise ValueError("Intent identity is invalid")
        integer("generation", self.generation)
        if not re.fullmatch(r"[a-f0-9]{64}", self.spec_fingerprint):
            raise ValueError("Intent requires a Deployment spec fingerprint")
        integer("trial id", self.trial_id)
        if type(self.schema) is not int or self.schema != 1 or self.state not in ("applying", "applied", "accepted", "rolling_back", "rolled_back"):
            raise ValueError("Unsupported intent schema/state")
        if (self.previous.xms_mib, self.previous.xmx_mib) != (self.candidate.xms_mib, self.candidate.xmx_mib):
            raise ValueError("In-place intent cannot change JVM heap flags")
        if not self.cohort or len(self.cohort) != len(self.restarts) or len({p.uid for p in self.cohort}) != len(self.cohort):
            raise ValueError("Intent must retain its unique original process cohort")
        for count in self.restarts:
            integer("recorded restart count", count, 0)

    def encode(self) -> str:
        return json.dumps(asdict(self), allow_nan=False, sort_keys=True, separators=(",", ":"))

    @classmethod
    def decode(cls, value: object) -> ResourceIntent:
        if not isinstance(value, str) or len(value) > 32768:
            raise RecoveryRequired("Resource intent is not a bounded JSON string")
        try:
            obj = mapping(json.loads(value), "resource intent")
            if set(obj) != set(cls.__dataclass_fields__):
                raise ValueError("Intent fields differ from schema")
            for key in ("operation_id", "deployment_uid", "spec_fingerprint", "holder", "state"):
                if not isinstance(obj[key], str):
                    raise ValueError("Intent identity/state must be strings")
            previous = Configuration.from_dict(cast(dict[str, int], mapping(obj["previous"], "previous config")))
            candidate = Configuration.from_dict(cast(dict[str, int], mapping(obj["candidate"], "candidate config")))
            pods = _objects(obj["cohort"], "intent cohort")
            if any(set(pod) != {"name", "uid", "jvm_run_id", "container_id"} or not all(isinstance(v, str) for v in pod.values()) for pod in pods):
                raise ValueError("Intent cohort requires exact string identity fields")
            cohort = tuple(PodIdentity(**cast(dict[str, str], pod)) for pod in pods)
            if not isinstance(obj["restarts"], list):
                raise ValueError("Intent restart counts must be an array")
            return cls(cast(str, obj["operation_id"]), cast(str, obj["deployment_uid"]),
                cast(int, obj["generation"]), cast(str, obj["spec_fingerprint"]), cast(int, obj["trial_id"]), cast(str, obj["holder"]),
                cast(IntentState, obj["state"]), previous, candidate, cohort,
                tuple(cast(list[int], obj["restarts"])), cast(int, obj["schema"]))
        except (ValueError, TypeError, KeyError) as exc:
            raise RecoveryRequired("Resource intent cannot be verified") from exc


@dataclass(frozen=True, slots=True)
class ResizeResult:
    intent: ResourceIntent
    before: RuntimeSnapshot
    after: RuntimeSnapshot
    elapsed_s: float


class InPlaceActuator:
    def __init__(self, client: KubernetesClient, workload: WorkloadRef, lease: KubernetesLease,
                 journal: Journal, policy: ResizePolicy = ResizePolicy()) -> None:
        if lease.client is not client or lease.namespace != workload.namespace:
            raise ValueError("Actuator must share its namespace/client with the active Lease")
        self.client, self.workload, self.lease, self.journal, self.policy = client, workload, lease, journal, policy
        self.reader = RuntimeReader(client, workload)
        self.deployment_path = f"/apis/apps/v1/namespaces/{workload.namespace}/deployments/{workload.deployment}"
        self._lock = lease.operation_lock

    async def _guard(self) -> None:
        cap = await check_capabilities(self.client, self.workload)
        if not cap.resize:
            raise RolloutRequired("pods/resize PATCH is unavailable; use an explicit rollout")
        await self.lease.ensure_held()
        deployment = await self._deployment()
        annotations = mapping(mapping(deployment.get("metadata"), "metadata").get("annotations", {}), "annotations")
        if ROLLOUT_ANNOTATION in annotations:
            raw = annotations[ROLLOUT_ANNOTATION]
            if not isinstance(raw, str):
                raise RecoveryRequired("Rollout intent is malformed")
            try:
                rollout = mapping(json.loads(raw), "rollout intent")
            except ValueError as exc:
                raise RecoveryRequired("Rollout intent is malformed") from exc
            if type(rollout.get("schema")) is not int or rollout.get("schema") != 1 or rollout.get("state") not in ("accepted", "rolled_back"):
                raise RecoveryRequired("Recover or assess the pending rollout before in-place mutation")

    async def _deployment(self) -> dict[str, object]:
        obj = await self.client.get(self.deployment_path)
        meta = mapping(obj.get("metadata"), "Deployment metadata")
        if meta.get("name") != self.workload.deployment or meta.get("namespace") != self.workload.namespace:
            raise RecoveryRequired("Unexpected Deployment identity")
        return obj

    @staticmethod
    def _intent(obj: dict[str, object]) -> ResourceIntent | None:
        meta = mapping(obj.get("metadata"), "Deployment metadata")
        annotations = mapping(meta.get("annotations", {}), "Deployment annotations")
        return ResourceIntent.decode(annotations[INTENT_ANNOTATION]) if INTENT_ANNOTATION in annotations else None

    async def intent(self) -> ResourceIntent | None:
        return self._intent(await self._deployment())

    @staticmethod
    def _spec_hash(obj: dict[str, object]) -> str:
        return hashlib.sha256(canonical(mapping(obj.get("spec"), "Deployment spec"))).hexdigest()

    def _binding(self, obj: dict[str, object], intent: ResourceIntent) -> None:
        # Deployment annotation changes also increment generation, without a Pod rollout.
        if object_identity(obj)[0] != intent.deployment_uid or self._spec_hash(obj) != intent.spec_fingerprint:
            raise RecoveryRequired("Deployment spec/UID changed outside the recorded resource operation")

    async def _persist(self, desired: ResourceIntent, expected: ResourceIntent | None) -> None:
        for attempt in range(3):
            await self._guard()
            obj = await self._deployment()
            self._binding(obj, desired)
            if self._intent(obj) != expected:
                raise RecoveryRequired("Durable intent changed concurrently")
            meta = mapping(obj.get("metadata"), "Deployment metadata")
            annotations = dict(mapping(meta.get("annotations", {}), "annotations"))
            annotations[INTENT_ANNOTATION] = desired.encode()
            self.journal.append({"kind": "intent_write_pending", "intent": asdict(desired), "attempt": attempt})
            self.lease.check_local()
            try:
                await self.client.patch(self.deployment_path, obj,
                    [{"op": "add", "path": "/metadata/annotations", "value": annotations}])
            except KubernetesWriteUncertain:
                observed = await self._deployment()
                self._binding(observed, desired)
                if self._intent(observed) != desired:
                    raise RecoveryRequired("Intent write outcome is not confirmed") from None
            except KubernetesStatusError as exc:
                if exc.status not in (409, 422):
                    raise
                observed = await self._deployment()
                self._binding(observed, desired)
                if object_identity(observed)[1] != object_identity(obj)[1] and self._intent(observed) == expected:
                    self.journal.append({"kind": "intent_cas_conflict_reread", "operation_id": desired.operation_id})
                    continue  # Revalidate the new version; never resend the stale PATCH.
                raise
            self.journal.append({"kind": "intent_write_confirmed", "intent": asdict(desired)})
            return
        raise RecoveryRequired("Intent CAS conflict budget exhausted; recover before further mutation")

    async def _snapshot(self) -> RuntimeSnapshot:
        try:
            async with asyncio.timeout(self.policy.timeout_s):
                while True:
                    try:
                        return await self.reader.snapshot()
                    except KubernetesTransition:
                        await asyncio.sleep(self.policy.poll_s)
        except TimeoutError as exc:
            raise ActuationError("Runtime snapshot did not settle before deadline") from exc

    def _target(self, raw: dict[str, object]) -> tuple[int, dict[str, object]]:
        meta, spec = mapping(raw.get("metadata"), "Pod metadata"), mapping(raw.get("spec"), "Pod spec")
        if (meta.get("namespace") != self.workload.namespace or meta.get("deletionTimestamp")
                or mapping(meta.get("labels"), "Pod labels").get("research.jvm-opt/owner") != "diploma"):
            raise RecoveryRequired("Pod is not an active owned target")
        entries = [(i, c) for i, c in enumerate(_objects(spec.get("containers"), "containers")) if c.get("name") == self.workload.container]
        if len(entries) != 1:
            raise RecoveryRequired("Target container is missing or ambiguous")
        return entries[0]

    def _validate_resize(self, raw: dict[str, object], target: Configuration) -> None:
        if target.xmx_mib + self.policy.native_reserve_mib > target.memory_limit_mib:
            raise ActuationError("Candidate violates the explicit native memory reserve")
        spec, status = mapping(raw.get("spec"), "Pod spec"), mapping(raw.get("status"), "Pod status")
        if "resources" in spec:
            raise RolloutRequired("Pod-level resources need an explicit rollout policy")
        _, container = self._target(raw)
        desired, current = resources_for(target), ContainerResources.parse(container.get("resources"))
        policies = {p.get("resourceName"): p.get("restartPolicy") for p in _objects(container.get("resizePolicy", []), "resize policies")}
        for resource, changed in (("cpu", (desired.cpu_request_m, desired.cpu_limit_m) != (current.cpu_request_m, current.cpu_limit_m)),
                                  ("memory", (desired.memory_request_bytes, desired.memory_limit_bytes) != (current.memory_request_bytes, current.memory_limit_bytes))):
            if changed and policies.get(resource, "NotRequired") != "NotRequired":
                raise RolloutRequired("Container resize policy requires a restart")
        guaranteed = True
        containers = _objects(spec.get("containers"), "containers") + _objects(spec.get("initContainers", []), "init containers")
        for c in containers:
            if c is container:
                r = desired
            else:
                try:
                    r = ContainerResources.parse(c.get("resources"))
                except (ValueError, KubernetesDataError):
                    guaranteed = False
                    continue
            guaranteed = guaranteed and r.cpu_request_m == r.cpu_limit_m and r.memory_request_bytes == r.memory_limit_bytes
        if status.get("qosClass") != ("Guaranteed" if guaranteed else "Burstable"):
            raise RolloutRequired("In-place resize cannot change the Pod QoS class")

    @staticmethod
    def _same_processes(before: RuntimeSnapshot, after: RuntimeSnapshot) -> None:
        if (before.deployment_uid, before.identities) != (after.deployment_uid, after.identities):
            raise ActuationError("Pod/container/JVM changed during in-place operation")
        if any(a.restarts != b.restarts for a, b in zip(before.pods, after.pods, strict=True)):
            raise ActuationError("Container restarted during in-place operation")

    def _check_heap(self, snapshot: RuntimeSnapshot, config: Configuration) -> None:
        if any((p.initial_heap_bytes, p.maximum_heap_bytes) != (config.xms_mib * 1024 ** 2, config.xmx_mib * 1024 ** 2) for p in snapshot.pods):
            raise RolloutRequired("Changing heap flags requires a new JVM process")

    async def _wait(self, intent: ResourceIntent, config: Configuration,
                    before: RuntimeSnapshot | None) -> RuntimeSnapshot:
        try:
            async with asyncio.timeout(self.policy.timeout_s):
                while True:
                    snapshot = await self._snapshot()
                    if snapshot.deployment_uid != intent.deployment_uid:
                        raise RecoveryRequired("Deployment changed while waiting for resources")
                    self._binding(await self._deployment(), intent)
                    if before is not None:
                        self._same_processes(before, snapshot)
                    self._check_heap(snapshot, config)
                    active = [c for p in snapshot.pods for c in _objects(mapping(p.raw_pod.get("status"), "Pod status").get("conditions"), "conditions")
                              if c.get("type") in ("PodResizePending", "PodResizeInProgress") and c.get("status") == "True"]
                    if any(c.get("reason") == "Infeasible" for c in active):
                        raise ActuationError("Kubelet declared the resource candidate Infeasible")
                    desired = resources_for(config)
                    if not active and all(p.desired_resources == desired and p.applied_resources == desired for p in snapshot.pods):
                        return snapshot
                    self.lease.check_local()
                    await asyncio.sleep(self.policy.poll_s)
        except TimeoutError as exc:
            raise ActuationError("Actual container resources did not converge before deadline") from exc

    async def _resize(self, intent: ResourceIntent, config: Configuration,
                      before: RuntimeSnapshot | None) -> RuntimeSnapshot:
        try:
            async with asyncio.timeout(self.policy.timeout_s):
                while True:
                    try:
                        uid, _, pods = await self.reader.cohort(require_ready=False)
                        break
                    except KubernetesTransition:
                        await asyncio.sleep(self.policy.poll_s)
        except TimeoutError as exc:
            raise RecoveryRequired("Owned cohort did not settle before resize deadline") from exc
        if uid != intent.deployment_uid:
            raise RecoveryRequired("Cannot resize a different Deployment generation")
        self._binding(await self._deployment(), intent)
        for pod in pods:
            self._validate_resize(pod, config)
        allowed = (resources_for(intent.previous), resources_for(intent.candidate))
        for original in pods:
            await self._guard()
            deployment = await self._deployment()
            self._binding(deployment, intent)
            if self._intent(deployment) != intent:
                raise RecoveryRequired("Resource operation changed before Pod mutation")
            meta = mapping(original.get("metadata"), "Pod metadata")
            name = meta.get("name")
            if not isinstance(name, str):
                raise RecoveryRequired("Pod name is missing")
            path = f"/api/v1/namespaces/{self.workload.namespace}/pods/{name}"
            current = await self.client.get(path)
            if object_identity(current)[0] != object_identity(original)[0]:
                raise RecoveryRequired("Pod was replaced before conditional resize")
            if mapping(current.get("metadata"), "metadata").get("ownerReferences") != meta.get("ownerReferences"):
                raise RecoveryRequired("Pod controller ownership changed before resize")
            self._validate_resize(current, config)
            index, container = self._target(current)
            actual = ContainerResources.parse(container.get("resources"))
            if actual not in allowed:
                raise RecoveryRequired("Pod resources were changed outside this intent")
            if before is not None:
                expected = next((p for p in before.pods if p.identity.name == name), None)
                statuses = _objects(mapping(current.get("status"), "status").get("containerStatuses"), "container statuses")
                selected = [c for c in statuses if c.get("name") == self.workload.container]
                if expected is None or len(selected) != 1 or object_identity(current)[0] != expected.identity.uid or selected[0].get("containerID") != expected.identity.container_id or selected[0].get("restartCount") != expected.restarts:
                    raise ActuationError("Target container changed before resize")
            if actual == resources_for(config):
                continue
            proposed = copy.deepcopy(mapping(container.get("resources"), "container resources"))
            for group, values in resources_for(config).to_api().items():
                preserved = dict(mapping(proposed.get(group), group))
                preserved.update(mapping(values, group))
                proposed[group] = preserved
            self.journal.append({"kind": "pod_resize_pending", "operation_id": intent.operation_id, "pod": name,
                                 "uid": object_identity(current)[0], "resources": proposed})
            self.lease.check_local()
            try:
                await self.client.patch(path + "/resize", current,
                    [{"op": "add", "path": f"/spec/containers/{index}/resources", "value": proposed}])
            except KubernetesWriteUncertain:
                observed = await self.client.get(path)
                _, observed_container = self._target(observed)
                if object_identity(observed)[0] != object_identity(current)[0] or ContainerResources.parse(observed_container.get("resources")) != resources_for(config):
                    raise RecoveryRequired("Pod resize write outcome cannot be verified") from None
            self.journal.append({"kind": "pod_resize_desired_confirmed", "operation_id": intent.operation_id, "pod": name})
        return await self._wait(intent, config, before)

    def validate_candidate(self, config: Configuration, before: RuntimeSnapshot) -> None:
        """Pure preflight; apply repeats this against freshly observed state."""
        self._check_heap(before, config)
        for pod in before.pods:
            self._validate_resize(pod.raw_pod, config)

    async def apply(self, config: Configuration, trial_id: int, *, operation_id: str | None = None) -> ResizeResult:
        integer("trial id", trial_id)
        planned = planned_operation_id(operation_id)
        async with self._lock:
            started = time.perf_counter()
            await self._guard()
            original_deployment = await self._deployment()
            before = await self._snapshot()
            if (object_identity(original_deployment)[0] != before.deployment_uid
                    or self._spec_hash(original_deployment) != self._spec_hash(await self._deployment())):
                raise RecoveryRequired("Deployment spec changed while preparing the trial")
            previous = configuration_of(before)
            self.validate_candidate(config, before)
            old = await self.intent()
            if old is not None:
                stable = old.candidate if old.state == "accepted" else old.previous if old.state == "rolled_back" else None
                if stable is None or previous != stable:
                    raise RecoveryRequired("Resolve or reconcile the existing resource intent first")
            if old is not None and old.operation_id == planned:
                raise RecoveryRequired("Operation identity already exists; recover it instead of reapplying")
            intent = ResourceIntent(planned, before.deployment_uid, before.deployment_generation, self._spec_hash(original_deployment), trial_id,
                                    self.lease.holder, "applying", previous, config, before.identities, tuple(p.restarts for p in before.pods))
            self.journal.append({"kind": "resize_trial_begin", "intent": asdict(intent), "before": asdict(before)})
            await self._persist(intent, old)
            try:
                await self._resize(intent, config, before)
                applied = replace(intent, state="applied")
                await self._persist(applied, intent)
                settled = await self._wait(applied, config, before)
                return ResizeResult(applied, before, settled, time.perf_counter() - started)
            except Exception as exc:
                self.journal.append({"kind": "resize_trial_failed", "operation_id": intent.operation_id, "error_type": type(exc).__name__})
                try:
                    await self._rollback(intent.operation_id)
                except Exception as rollback_error:
                    raise RecoveryRequired("Apply failed and rollback needs a lease-owning recovery") from rollback_error
                raise

    async def _rollback(self, operation_id: str) -> RuntimeSnapshot:
        old = await self.intent()
        if old is None or old.operation_id != operation_id:
            raise RecoveryRequired("Rollback operation does not match durable intent")
        rolling = replace(old, state="rolling_back", holder=self.lease.holder)
        await self._persist(rolling, old)
        after = await self._resize(rolling, rolling.previous, None)
        completed = replace(rolling, state="rolled_back")
        await self._persist(completed, rolling)
        settled = await self._wait(completed, completed.previous, after)
        self.journal.append({"kind": "rollback_confirmed", "operation_id": operation_id, "after": asdict(settled)})
        return settled

    async def rollback(self, operation_id: str) -> RuntimeSnapshot:
        async with self._lock:
            return await self._rollback(operation_id)

    async def accept(self, operation_id: str) -> RuntimeSnapshot:
        async with self._lock:
            old = await self.intent()
            if old is None or old.operation_id != operation_id or old.state != "applied":
                raise RecoveryRequired("Only the matching fully applied trial can be accepted")
            after = await self._wait(old, old.candidate, None)
            if after.identities != old.cohort or tuple(p.restarts for p in after.pods) != old.restarts:
                raise ActuationError("The trial cohort changed before acceptance")
            accepted = replace(old, state="accepted", holder=self.lease.holder)
            await self._persist(accepted, old)
            return await self._wait(accepted, accepted.candidate, after)

    async def recover(self) -> RuntimeSnapshot:
        async with self._lock:
            old = await self.intent()
            if old is None:
                return await self._snapshot()
            if old.state not in ("accepted", "rolled_back"):
                return await self._rollback(old.operation_id)
            effective = old.candidate if old.state == "accepted" else old.previous
            after = await self._resize(old, effective, None)
            self.journal.append({"kind": "resources_reconciled", "operation_id": old.operation_id, "after": asdict(after)})
            return after
