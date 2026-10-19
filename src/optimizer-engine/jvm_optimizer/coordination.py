"""Cooperative Lease ownership and fail-closed resize/VPA capability checks."""
from __future__ import annotations

import asyncio
import json
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import cast
from uuid import uuid4

from .domain import finite, integer
from .journal import mapping
from .kubernetes import (KubernetesClient, KubernetesDataError, KubernetesError,
                         KubernetesStatusError, KubernetesWriteUncertain, WorkloadRef, object_identity)
from .telemetry import validate_dns


class LeaseBusy(KubernetesError):
    """Another cooperative controller is holding the lease."""


class LeaseLost(KubernetesError):
    """Further mutation is forbidden until ownership is reacquired."""


class CompetingController(KubernetesError):
    """VPA is managing resources in the dedicated experiment namespace."""


def _objects(value: object, name: str) -> list[dict[str, object]]:
    if not isinstance(value, list):
        raise KubernetesDataError(f"Missing or invalid {name}")
    return [mapping(item, name) for item in cast(list[object], value)]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


@dataclass(frozen=True, slots=True)
class LeasePolicy:
    duration_s: int = 60
    renew_interval_s: float = 10
    safety_margin_s: float = 5
    poll_s: float = 1

    def __post_init__(self) -> None:
        integer("lease duration", self.duration_s)
        for name in ("renew_interval_s", "safety_margin_s", "poll_s"):
            finite(name, getattr(self, name), 1e-6)
        if self.renew_interval_s + 2 * self.safety_margin_s >= self.duration_s:
            raise ValueError("Lease must outlive renew interval and safety margins")


class KubernetesLease:
    """Lease uses local monotonic observations of renewals, never remote clock expiry.

    This is cooperative leader election, not server-side fencing across objects.
    Every actuator write must check ownership and use its own object UID/RV CAS.
    """

    def __init__(self, client: KubernetesClient, namespace: str, *, name: str = "jvm-optimizer",
                 holder: str | None = None, policy: LeasePolicy = LeasePolicy(), acquire_timeout_s: float = 0) -> None:
        validate_dns(namespace)
        validate_dns(name)
        self.holder = holder or "optimizer-" + uuid4().hex
        if not re.fullmatch(r"[a-zA-Z0-9_.-]{1,128}", self.holder):
            raise ValueError("Lease holder must be a bounded process identity")
        if policy.duration_s <= client.options.total_timeout_s + client.options.request_timeout_s + 2 * policy.safety_margin_s:
            raise ValueError("Lease duration must exceed read/write deadlines and safety margins")
        self.client, self.namespace, self.name, self.policy = client, namespace, name, policy
        finite("acquire timeout", acquire_timeout_s)
        self.acquire_timeout_s = acquire_timeout_s
        self.collection = f"/apis/coordination.k8s.io/v1/namespaces/{namespace}/leases"
        self.path = self.collection + "/" + name
        self._uid: str | None = None
        self._held_until = 0.0
        self._held = False
        self._lost_reason: str | None = None
        self._lock = asyncio.Lock()
        self.operation_lock = asyncio.Lock()
        self._task: asyncio.Task[None] | None = None
        self._observed_record: str | None = None
        self._observed_at = 0.0

    def _spec(self, current: dict[str, object], *, released: bool = False) -> dict[str, object]:
        spec = mapping(current.get("spec", {}), "lease spec")
        transitions = spec.get("leaseTransitions", 0)
        if type(transitions) is not int or transitions < 0:
            raise KubernetesDataError("Invalid lease transition count")
        retained = spec.get("holderIdentity") == self.holder
        return {"holderIdentity": "" if released else self.holder,
                "leaseDurationSeconds": self.policy.duration_s,
                "acquireTime": spec.get("acquireTime", _now()) if retained else _now(),
                "renewTime": _now(), "leaseTransitions": transitions + (0 if retained or released else 1)}

    def _observe(self, lease: dict[str, object]) -> tuple[str, float]:
        spec = mapping(lease.get("spec", {}), "lease spec")
        holder = spec.get("holderIdentity")
        if holder is None:
            holder = ""
        if not isinstance(holder, str):
            raise KubernetesDataError("Invalid lease holder")
        if not holder:
            return "", 0
        duration, renewed = spec.get("leaseDurationSeconds"), spec.get("renewTime")
        if type(duration) is not int or duration <= 0 or not isinstance(renewed, str):
            raise KubernetesDataError("Held lease lacks duration or renewal observation")
        try:
            stamp = datetime.fromisoformat(renewed.replace("Z", "+00:00"))
            if stamp.tzinfo is None:
                raise ValueError("timezone required")
        except ValueError:
            raise KubernetesDataError("Lease renewal timestamp is invalid") from None
        record = json.dumps(spec, sort_keys=True, allow_nan=False)
        now = time.monotonic()
        if record != self._observed_record:
            self._observed_record, self._observed_at = record, now
        return holder, max(0.0, duration + self.policy.safety_margin_s - (now - self._observed_at))

    def _confirm(self, lease: dict[str, object], sent_at: float) -> None:
        spec = mapping(lease.get("spec"), "lease spec")
        if spec.get("holderIdentity") != self.holder or spec.get("leaseDurationSeconds") != self.policy.duration_s:
            raise LeaseLost("Lease write did not confirm ownership")
        self._uid, _ = object_identity(lease)
        self._held_until, self._held = sent_at + self.policy.duration_s, True
        self._lost_reason = None
        self.check_local()

    async def acquire(self, wait_timeout_s: float = 0) -> None:
        finite("acquire timeout", wait_timeout_s)
        async with self._lock:
            if self._held:
                raise RuntimeError("This lease instance already owns the lock")
            deadline = time.monotonic() + wait_timeout_s
            while True:
                try:
                    current = await self.client.get(self.path)
                except KubernetesStatusError as exc:
                    if exc.status != 404:
                        raise
                    body: dict[str, object] = {"apiVersion": "coordination.k8s.io/v1", "kind": "Lease",
                        "metadata": {"name": self.name, "namespace": self.namespace,
                                     "labels": {"research.jvm-opt/owner": "diploma"}},
                        "spec": self._spec({})}
                    sent = time.monotonic()
                    try:
                        created = await self.client.create(self.collection, body)
                    except KubernetesWriteUncertain:
                        created = await self.client.get(self.path)  # read-back, never POST retry
                        if mapping(created.get("spec"), "lease spec").get("holderIdentity") != self.holder:
                            raise LeaseBusy("Uncertain create resolved to another lease holder") from None
                        self._confirm(created, sent)
                        return
                    except KubernetesStatusError as conflict:
                        if conflict.status != 409:
                            raise
                        current = await self.client.get(self.path)
                    else:
                        self._confirm(created, sent)
                        return
                holder, remaining = self._observe(current)
                if holder == self.holder:
                    raise LeaseLost("Holder identity was reused without live local ownership")
                if not holder or remaining == 0:
                    sent = time.monotonic()
                    try:
                        updated = await self.client.patch(self.path, current,
                            [{"op": "add", "path": "/spec", "value": self._spec(current)}])
                        self._confirm(updated, sent)
                        return
                    except KubernetesWriteUncertain:
                        updated = await self.client.get(self.path)
                        if mapping(updated.get("spec"), "lease spec").get("holderIdentity") == self.holder:
                            self._confirm(updated, sent)
                            return
                        raise LeaseBusy("Uncertain lease acquisition resolved to another owner") from None
                    except KubernetesStatusError as conflict:
                        if conflict.status not in (409, 422):
                            raise
                if time.monotonic() >= deadline:
                    raise LeaseBusy("Another controller owns the lease; no mutation allowed")
                await asyncio.sleep(min(self.policy.poll_s, max(0, deadline - time.monotonic())))

    def check_local(self) -> None:
        if not self._held or time.monotonic() >= self._held_until - self.policy.safety_margin_s:
            self._held = False
            raise LeaseLost(self._lost_reason or "Lease renewal deadline expired")

    async def renew(self) -> None:
        async with self._lock:
            self.check_local()
            current = await self.client.get(self.path)
            if object_identity(current)[0] != self._uid or mapping(current.get("spec"), "lease spec").get("holderIdentity") != self.holder:
                self._held = False
                raise LeaseLost("Lease UID or holder changed")
            self.check_local()
            sent = time.monotonic()
            try:
                updated = await self.client.patch(self.path, current,
                    [{"op": "add", "path": "/spec", "value": self._spec(current)}])
            except KubernetesError:
                # Unknown renewal outcome does not authorize resource writes.
                self._held = False
                raise
            self._confirm(updated, sent)

    async def ensure_held(self) -> None:
        await self.renew()
        self.check_local()

    async def release(self) -> bool:
        async with self._lock:
            self._held = False
            if self._uid is None:
                return False
            current = await self.client.get(self.path)
            if object_identity(current)[0] != self._uid or mapping(current.get("spec"), "lease spec").get("holderIdentity") != self.holder:
                return False
            await self.client.patch(self.path, current,
                [{"op": "add", "path": "/spec", "value": self._spec(current, released=True)}])
            self._uid = None
            return True

    async def _heartbeat(self) -> None:
        try:
            while True:
                await asyncio.sleep(self.policy.renew_interval_s)
                await self.renew()
        except (KubernetesError, ValueError, TypeError) as exc:
            self._lost_reason, self._held = type(exc).__name__, False

    async def __aenter__(self) -> KubernetesLease:
        await self.acquire(self.acquire_timeout_s)
        self._task = asyncio.create_task(self._heartbeat(), name="jvm-optimizer-lease-renew")
        return self

    async def __aexit__(self, *_exception: object) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
        await self.release()


@dataclass(frozen=True, slots=True)
class Capabilities:
    resize: bool
    vpa_api: bool


async def check_capabilities(client: KubernetesClient, workload: WorkloadRef) -> Capabilities:
    core = await client.get("/api/v1")
    resources = _objects(core.get("resources"), "core API discovery resources")
    resize_entries = [r for r in resources if r.get("name") == "pods/resize"]
    if len(resize_entries) > 1:
        raise KubernetesDataError("Duplicate pods/resize discovery")
    resize = False
    if resize_entries:
        verbs = resize_entries[0].get("verbs")
        if not isinstance(verbs, list) or not all(isinstance(v, str) for v in cast(list[object], verbs)):
            raise KubernetesDataError("Invalid resize discovery verbs")
        resize = resize_entries[0].get("namespaced") is True and "patch" in cast(list[str], verbs)
    try:
        vpa = await client.get("/apis/autoscaling.k8s.io/v1")
    except KubernetesStatusError as exc:
        if exc.status == 404:
            return Capabilities(resize, False)
        raise  # Forbidden/unavailable is NOT evidence that no VPA exists.
    if not any(r.get("name") == "verticalpodautoscalers" for r in _objects(vpa.get("resources"), "VPA discovery resources")):
        return Capabilities(resize, False)
    # The research namespace is dedicated to this single experiment platform.
    # Fail closed for any active VPA here, including Pod/ReplicaSet targets.
    vpas = await client.list(f"/apis/autoscaling.k8s.io/v1/namespaces/{workload.namespace}/verticalpodautoscalers", "")
    for vpa in vpas:
        spec = mapping(vpa.get("spec"), "VPA spec")
        policy = mapping(spec.get("updatePolicy", {}), "VPA update policy")
        if policy.get("updateMode", "Auto") != "Off":
            raise CompetingController("An active VPA exists in the dedicated experiment namespace")
    return Capabilities(resize, True)
