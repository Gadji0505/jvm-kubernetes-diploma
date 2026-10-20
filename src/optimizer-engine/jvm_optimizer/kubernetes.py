"""Bounded Kubernetes HTTP reads and verified Deployment/Pod/JVM snapshots."""
from __future__ import annotations

import asyncio
import ipaddress
import json
import math
import re
import ssl
import time
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import cast
from urllib.parse import quote, urlsplit

import aiohttp

from .domain import finite, integer
from .journal import mapping
from .memory_events import MemoryEvents
from .telemetry import PodIdentity, RuntimeWindow, validate_dns


class KubernetesError(RuntimeError):
    """Transport or API failure; the response body and credentials stay private."""


class KubernetesStatusError(KubernetesError):
    def __init__(self, status: int) -> None:
        self.status = status
        super().__init__(f"Kubernetes request rejected with HTTP {status}")


class KubernetesDataError(KubernetesError):
    """Missing, ambiguous or changing runtime state cannot support a trial."""


class KubernetesWriteUncertain(KubernetesError):
    """A write may have reached the server; read back instead of blind retry."""


class KubernetesTransition(KubernetesDataError):
    """A snapshot crossed an ongoing transition; retry observation outside a trial."""


def object_identity(resource: dict[str, object]) -> tuple[str, str]:
    meta = mapping(resource.get("metadata"), "resource metadata")
    return _text(meta.get("uid"), "resource UID"), _text(meta.get("resourceVersion"), "resourceVersion")


def conditional_changes(resource: dict[str, object], changes: list[dict[str, object]]) -> list[dict[str, object]]:
    uid, version = object_identity(resource)
    if not changes:
        raise ValueError("Conditional PATCH requires changes")
    for change in changes:
        path = change.get("path")
        if (change.get("op") not in ("add", "replace", "remove") or not isinstance(path, str)
                or not path.startswith("/") or path in ("/metadata", "/metadata/uid", "/metadata/resourceVersion")):
            raise ValueError("Changes must preserve metadata UID and resourceVersion")
    return [{"op": "test", "path": "/metadata/uid", "value": uid},
            {"op": "test", "path": "/metadata/resourceVersion", "value": version}, *changes]


def _text(value: object, name: str) -> str:
    if not isinstance(value, str) or not value or len(value) > 4096:
        raise KubernetesDataError(f"Missing or invalid {name}")
    return value


def _objects(value: object, name: str) -> list[dict[str, object]]:
    if not isinstance(value, list):
        raise KubernetesDataError(f"Missing or invalid {name}")
    return [mapping(item, name) for item in cast(list[object], value)]


def _int(value: object, name: str, minimum: int = 0) -> int:
    if type(value) is not int or value < minimum:
        raise KubernetesDataError(f"Missing or invalid {name}")
    return value


def quantity(value: object, *, cpu: bool) -> int:
    """Exact millicores/bytes for this system's integer resource contract."""
    raw = _text(value, "resource quantity")
    match = re.fullmatch(r"([+]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))([eE][+-]?[0-9]{1,3}|[numkKMGTPE]|[KMGTPE]i)?", raw)
    if match is None or len(raw) > 48:
        raise KubernetesDataError("Unsupported or negative resource quantity")
    number, suffix = Decimal(match[1]), match[2] or ""
    if suffix in ("n", "u", "m"):
        factor = {"n": Decimal("1e-9"), "u": Decimal("1e-6"), "m": Decimal("1e-3")}[suffix]
    elif suffix.endswith("i"):
        factor = Decimal(1024) ** ("KMGTPE".index(suffix[0]) + 1)
    elif suffix in ("k", "K", "M", "G", "T", "P", "E"):
        factor = Decimal(1000) ** ("kMGTPE".index("k" if suffix == "K" else suffix) + 1)
    elif suffix:
        factor = Decimal(10) ** int(suffix[1:])
    else:
        factor = Decimal(1)
    result = number * factor * (1000 if cpu else 1)
    if result != result.to_integral_value() or not 0 < result <= 2 ** 63 - 1:
        raise KubernetesDataError("Quantity is outside the positive integer millicore/byte contract")
    return int(result)


@dataclass(frozen=True, slots=True)
class ContainerResources:
    cpu_request_m: int
    cpu_limit_m: int
    memory_request_bytes: int
    memory_limit_bytes: int

    def __post_init__(self) -> None:
        for name in self.__dataclass_fields__:
            integer(name, getattr(self, name))
        if self.cpu_request_m > self.cpu_limit_m or self.memory_request_bytes > self.memory_limit_bytes:
            raise ValueError("Resource requests must not exceed limits")

    def to_api(self) -> dict[str, object]:
        return {"requests": {"cpu": f"{self.cpu_request_m}m", "memory": str(self.memory_request_bytes)},
                "limits": {"cpu": f"{self.cpu_limit_m}m", "memory": str(self.memory_limit_bytes)}}

    @classmethod
    def parse(cls, value: object) -> ContainerResources:
        obj = mapping(value, "container resources")
        request, limit = mapping(obj.get("requests"), "requests"), mapping(obj.get("limits"), "limits")
        result = cls(quantity(request.get("cpu"), cpu=True), quantity(limit.get("cpu"), cpu=True),
                     quantity(request.get("memory"), cpu=False), quantity(limit.get("memory"), cpu=False))
        if result.cpu_request_m > result.cpu_limit_m or result.memory_request_bytes > result.memory_limit_bytes:
            raise KubernetesDataError("Applied resource requests exceed limits")
        return result


@dataclass(frozen=True, slots=True)
class KubernetesOptions:
    request_timeout_s: float = 5.0
    total_timeout_s: float = 15.0
    attempts: int = 3
    backoff_s: float = 0.2
    max_response_bytes: int = 8388608
    page_size: int = 100
    max_pages: int = 20

    def __post_init__(self) -> None:
        for name in ("request_timeout_s", "total_timeout_s"):
            finite(name, getattr(self, name), 1e-9)
        finite("backoff_s", self.backoff_s)
        for name in ("attempts", "max_response_bytes", "page_size", "max_pages"):
            integer(name, getattr(self, name))


class KubernetesClient:
    def __init__(self, base_url: str, options: KubernetesOptions = KubernetesOptions(), *,
                 token_file: Path | None = None, ca_file: Path | None = None,
                 allow_loopback_http: bool = False) -> None:
        url = urlsplit(base_url)
        if (url.scheme not in ("https", "http") or not url.hostname or url.username or url.password
                or url.path not in ("", "/") or url.query or url.fragment):
            raise ValueError("Kubernetes API base URL must be an origin without embedded credentials")
        if url.scheme == "http":
            try:
                local = ipaddress.ip_address(url.hostname).is_loopback
            except ValueError:
                local = False
            if not allow_loopback_http or not local or token_file is not None or ca_file is not None:
                raise ValueError("Plain HTTP is only allowed for an explicit credential-free loopback proxy")
        self.base_url, self.options = base_url.rstrip("/"), options
        self._token_file, self._ca_file = token_file, ca_file
        self._session: aiohttp.ClientSession | None = None

    async def __aenter__(self) -> KubernetesClient:
        if self._session is not None:
            raise RuntimeError("Kubernetes client context already opened")
        context = ssl.create_default_context(cafile=str(self._ca_file) if self._ca_file else None)
        self._session = aiohttp.ClientSession(connector=aiohttp.TCPConnector(ssl=context), trust_env=False,
            timeout=aiohttp.ClientTimeout(total=self.options.request_timeout_s, ceil_threshold=math.inf))
        return self

    async def __aexit__(self, *_exception: object) -> None:
        if self._session is not None:
            await self._session.close()
            self._session = None

    def _headers(self) -> dict[str, str]:
        headers = {"Accept": "application/json"}
        if self._token_file is not None:
            try:
                token = self._token_file.read_text(encoding="utf-8").strip()
            except OSError:
                raise KubernetesError("Service-account token cannot be read") from None
            if not token or any(c.isspace() for c in token):
                raise KubernetesError("Service-account token is missing or malformed")
            headers["Authorization"] = "Bearer " + token
        return headers

    async def get(self, path: str, params: dict[str, str] | None = None) -> dict[str, object]:
        if not path.startswith(("/api/", "/apis/")) or ".." in path or "?" in path or "#" in path:
            raise ValueError("A Kubernetes API path without traversal/query is required")
        session = self._session
        if session is None:
            raise RuntimeError("KubernetesClient must be used in async with")
        try:
            async with asyncio.timeout(self.options.total_timeout_s):
                for attempt in range(self.options.attempts):
                    headers = self._headers()  # projected token can rotate between attempts
                    try:
                        async with session.get(self.base_url + path, params=params, headers=headers,
                                               allow_redirects=False) as response:
                            if response.status not in (429, 500, 502, 503, 504):
                                if response.status != 200:
                                    raise KubernetesStatusError(response.status)
                                body = bytearray()
                                async for chunk in response.content.iter_chunked(16384):
                                    body.extend(chunk)
                                    if len(body) > self.options.max_response_bytes:
                                        raise KubernetesDataError("Kubernetes response exceeds byte limit")
                                try:
                                    payload: object = json.loads(body)
                                    return mapping(payload, "Kubernetes response")
                                except (ValueError, UnicodeDecodeError) as exc:
                                    raise KubernetesDataError("Kubernetes returned invalid JSON object") from exc
                    except (aiohttp.ClientError, OSError, TimeoutError):
                        if attempt + 1 == self.options.attempts:
                            raise KubernetesError("Kubernetes transport unavailable after bounded retries") from None
                    if attempt + 1 < self.options.attempts:
                        await asyncio.sleep(self.options.backoff_s * 2 ** attempt)
                raise KubernetesError("Kubernetes unavailable after bounded retries")
        except TimeoutError as exc:
            raise KubernetesError("Kubernetes read exceeded total retry deadline") from exc

    async def create(self, path: str, resource: dict[str, object]) -> dict[str, object]:
        return await self._write("POST", path, resource)

    async def patch(self, path: str, resource: dict[str, object],
                    changes: list[dict[str, object]]) -> dict[str, object]:
        return await self._write("PATCH", path, conditional_changes(resource, changes))

    async def preview_patch(self, path: str, resource: dict[str, object],
                            changes: list[dict[str, object]]) -> dict[str, object]:
        """Server validation/defaulting/canonicalization without persisting the patch."""
        return await self._write("PATCH", path, conditional_changes(resource, changes), {"dryRun": "All"})

    async def _write(self, method: str, path: str, payload: object,
                     params: dict[str, str] | None = None) -> dict[str, object]:
        if not path.startswith(("/api/", "/apis/")) or ".." in path or "?" in path or "#" in path:
            raise ValueError("A Kubernetes API path without traversal/query is required")
        session = self._session
        if session is None:
            raise RuntimeError("KubernetesClient must be used in async with")
        body = json.dumps(payload, allow_nan=False, separators=(",", ":")).encode("utf-8")
        if len(body) > self.options.max_response_bytes:
            raise ValueError("Write payload exceeds configured byte budget")
        headers = self._headers()
        headers["Content-Type"] = "application/json-patch+json" if method == "PATCH" else "application/json"
        try:
            # Writes deliberately have ONE attempt; even a timeout/5xx can follow a committed write.
            async with asyncio.timeout(self.options.total_timeout_s):
                async with session.request(method, self.base_url + path, headers=headers, data=body,
                                           params=params, allow_redirects=False) as response:
                    if 500 <= response.status < 600:
                        raise KubernetesWriteUncertain("Write returned server failure; read back authoritative state")
                    if response.status not in (200, 201):
                        raise KubernetesStatusError(response.status)
                    content = bytearray()
                    async for chunk in response.content.iter_chunked(16384):
                        content.extend(chunk)
                        if len(content) > self.options.max_response_bytes:
                            raise KubernetesWriteUncertain("Write response exceeds byte budget; read back state")
                    try:
                        result: object = json.loads(content)
                        return mapping(result, "write response")
                    except (ValueError, UnicodeDecodeError):
                        raise KubernetesWriteUncertain("Write response is invalid; read back state") from None
        except (aiohttp.ClientError, OSError, TimeoutError):
            raise KubernetesWriteUncertain("Write transport failed; outcome unknown, read back state") from None

    async def list(self, path: str, selector: str) -> tuple[dict[str, object], ...]:
        result: list[dict[str, object]] = []
        token, resource_version = "", None
        seen: set[str] = set()
        for _ in range(self.options.max_pages):
            params = {"labelSelector": selector, "limit": str(self.options.page_size)}
            if token:
                params["continue"] = token
            page = await self.get(path, params)
            metadata = mapping(page.get("metadata"), "list metadata")
            version = _text(metadata.get("resourceVersion"), "list resourceVersion")
            if resource_version is not None and version != resource_version:
                raise KubernetesDataError("Paginated list changed resourceVersion")
            resource_version = version
            result.extend(_objects(page.get("items"), "list items"))
            continuation = metadata.get("continue", "")
            if not isinstance(continuation, str):
                raise KubernetesDataError("Invalid list continuation")
            if not continuation:
                return tuple(result)
            if continuation in seen:
                raise KubernetesDataError("Repeated list continuation")
            seen.add(continuation)
            token = continuation
        raise KubernetesDataError("Kubernetes list exceeds page budget")


@dataclass(frozen=True, slots=True)
class WorkloadRef:
    namespace: str
    deployment: str
    container: str
    selector: str
    port: int = 8080

    def __post_init__(self) -> None:
        for value in (self.namespace, self.deployment, self.container):
            validate_dns(value)
        if not self.selector.strip() or len(self.selector) > 2048:
            raise ValueError("An explicit bounded workload label selector is required")
        integer("target port", self.port)
        if self.port > 65535:
            raise ValueError("Target port exceeds TCP range")


@dataclass(frozen=True, slots=True)
class PodRuntime:
    identity: PodIdentity
    restarts: int
    last_termination_reason: str | None
    initial_heap_bytes: int
    maximum_heap_bytes: int
    available_processors: int
    desired_resources: ContainerResources
    applied_resources: ContainerResources | None
    node: str
    qos_class: str
    memory_events: MemoryEvents | None = field(compare=False)
    # Raw API/config data is retained for audit, excluded from equality of snapshots.
    raw_pod: dict[str, object] = field(compare=False, repr=False)
    raw_configuration: dict[str, object] = field(compare=False, repr=False)


@dataclass(frozen=True, slots=True)
class RuntimeSnapshot:
    started_at: float
    completed_at: float
    deployment_uid: str
    deployment_generation: int
    pods: tuple[PodRuntime, ...]

    @property
    def identities(self) -> tuple[PodIdentity, ...]:
        return tuple(p.identity for p in self.pods)

    @property
    def memory_events(self) -> tuple[MemoryEvents, ...]:
        result: list[MemoryEvents] = []
        for pod in self.pods:
            if pod.memory_events is None:
                raise KubernetesDataError('Missing or invalid exact cgroup memory event counters')
            result.append(pod.memory_events)
        return tuple(result)

    def window_to(self, after: RuntimeSnapshot) -> RuntimeWindow:
        if (self.deployment_uid != after.deployment_uid or self.deployment_generation != after.deployment_generation
                or self.completed_at > after.started_at or self.identities != after.identities):
            raise KubernetesDataError("Workload or process changed between runtime snapshots")
        if self.pods != after.pods:
            # A ready cohort alone is insufficient: heap/resources/restart count must also stay fixed.
            raise KubernetesDataError("Runtime configuration changed within measurement window")
        # A killed child can leave the main JVM/container/restart counter unchanged.
        try:
            kills = sum(before.delta(later) for before, later in zip(self.memory_events, after.memory_events, strict=True))
        except ValueError as exc:
            raise KubernetesDataError(str(exc)) from exc
        return RuntimeWindow(self.completed_at, after.started_at, self.identities, after.identities, 0, kills)


def _controller_uid(obj: dict[str, object], kind: str) -> str:
    metadata = mapping(obj.get("metadata"), "metadata")
    owners = [o for o in _objects(metadata.get("ownerReferences"), "owner references") if o.get("controller") is True]
    if len(owners) != 1 or owners[0].get("kind") != kind:
        raise KubernetesDataError("Workload controller ownership mismatch")
    return _text(owners[0].get("uid"), "controller UID")


class RuntimeReader:
    def __init__(self, client: KubernetesClient, workload: WorkloadRef) -> None:
        self.client, self.workload = client, workload

    async def cohort(self, *, require_ready: bool = True) -> tuple[str, int, tuple[dict[str, object], ...]]:
        """Read ownership even when unready, so a failed configuration can be restored."""
        ref = self.workload
        ns = "/namespaces/" + ref.namespace
        deployment = await self.client.get("/apis/apps/v1" + ns + "/deployments/" + ref.deployment)
        metadata = mapping(deployment.get("metadata"), "deployment metadata")
        spec, status = mapping(deployment.get("spec"), "deployment spec"), mapping(deployment.get("status"), "deployment status")
        uid = _text(metadata.get("uid"), "deployment UID")
        generation, count = _int(metadata.get("generation"), "generation", 1), _int(spec.get("replicas"), "replicas", 1)
        ready_fields = ("replicas", "readyReplicas", "updatedReplicas", "availableReplicas")
        if require_ready:
            if status.get("observedGeneration") is None or any(status.get(k) is None for k in ready_fields):
                raise KubernetesTransition("Deployment readiness counters have not converged")
            if (_int(status["observedGeneration"], "observedGeneration") < generation
                    or any(_int(status[k], k) != count for k in ready_fields)):
                raise KubernetesTransition("Deployment is not fully rolled out and Ready")
        replicasets = await self.client.list("/apis/apps/v1" + ns + "/replicasets", ref.selector)
        owned = {_text(mapping(r.get("metadata"), "ReplicaSet metadata").get("uid"), "ReplicaSet UID")
                 for r in replicasets if _controller_uid(r, "Deployment") == uid}
        if not owned:
            raise KubernetesDataError("No ReplicaSet belongs to the target Deployment")
        pods = await self.client.list("/api/v1" + ns + "/pods", ref.selector)
        if any(_controller_uid(p, "ReplicaSet") not in owned for p in pods):
            raise KubernetesDataError("Pod selector does not identify exactly the Deployment cohort")
        if len(pods) != count or any(mapping(p.get("metadata"), "Pod metadata").get("deletionTimestamp") for p in pods):
            raise KubernetesTransition("Pod cohort is terminating or has not converged to Deployment replicas")
        return uid, generation, tuple(sorted(pods, key=lambda p: _text(mapping(p.get("metadata"), "pod metadata").get("name"), "pod name")))

    def _pod(self, pod: dict[str, object], config: dict[str, object]) -> PodRuntime:
        ref = self.workload
        meta, spec, status = (mapping(pod.get(k), "pod " + k) for k in ("metadata", "spec", "status"))
        labels = mapping(meta.get("labels"), "pod labels")
        if meta.get("namespace") != ref.namespace or labels.get("research.jvm-opt/owner") != "diploma" or meta.get("deletionTimestamp"):
            raise KubernetesDataError("Pod is outside the owned namespace/cohort or terminating")
        if status.get("phase") != "Running" or not any(c.get("type") == "Ready" and c.get("status") == "True"
                                                      for c in _objects(status.get("conditions"), "pod conditions")):
            raise KubernetesTransition("Pod is not Ready and Running")
        candidates = [c for c in _objects(status.get("containerStatuses"), "container statuses") if c.get("name") == ref.container]
        containers = [c for c in _objects(spec.get("containers"), "pod containers") if c.get("name") == ref.container]
        if len(candidates) != 1 or len(containers) != 1:
            raise KubernetesDataError("Target container is missing or duplicated")
        container = candidates[0]
        if container.get("ready") is not True or "running" not in mapping(container.get("state"), "container state"):
            raise KubernetesTransition("Target container is not running and Ready")
        last = mapping(container.get("lastState"), "last container state")
        terminated = mapping(last["terminated"], "termination") if "terminated" in last else None
        reason = _text(terminated.get("reason"), "termination reason") if terminated is not None else None
        identity = PodIdentity(_text(meta.get("name"), "pod name"), _text(meta.get("uid"), "pod UID"),
                               _text(config.get("jvmRunId"), "JVM run ID"), _text(container.get("containerID"), "container ID"))
        initial, maximum = _int(config.get("initialHeapBytes"), "initial heap", 1), _int(config.get("maximumHeapBytes"), "maximum heap", 1)
        if initial > maximum:
            raise KubernetesDataError("JVM reports inconsistent heap bounds")
        return PodRuntime(identity, _int(container.get("restartCount"), "restart count"), reason, initial, maximum,
                          _int(config.get("availableProcessors"), "available processors", 1),
                          ContainerResources.parse(containers[0].get("resources")),
                          ContainerResources.parse(container["resources"]) if "resources" in container else None,
                          _text(spec.get("nodeName"), "node name"), _text(status.get("qosClass"), "QoS class"),
                          MemoryEvents.from_target(config.get('memoryEvents')), pod, config)

    def pod_proxy_path(self, pod: str, endpoint: str = "configuration") -> str:
        validate_dns(pod, subdomain=True)
        if endpoint not in ("configuration", "work"):
            raise ValueError("Unsupported target endpoint")
        return f"/api/v1/namespaces/{self.workload.namespace}/pods/{quote(pod)}:{self.workload.port}/proxy/{endpoint}"

    async def snapshot(self) -> RuntimeSnapshot:
        start = time.time()
        try:
            uid, generation, before = await self.cohort()
            names = [_text(mapping(p.get("metadata"), "pod metadata").get("name"), "pod name") for p in before]
            try:
                configs = await asyncio.gather(*(self.client.get(self.pod_proxy_path(name)) for name in names))
            except KubernetesStatusError as exc:
                if exc.status == 404:
                    raise KubernetesTransition("A listed Pod endpoint disappeared during snapshot") from exc
                raise
            first = tuple(self._pod(p, config) for p, config in zip(before, configs, strict=True))
            after_uid, after_generation, after = await self.cohort()
            second = tuple(self._pod(p, config) for p, config in zip(after, configs, strict=True))
            if (uid, generation, first) != (after_uid, after_generation, second):
                raise KubernetesTransition("Runtime changed while collecting its snapshot")
            return RuntimeSnapshot(start, time.time(), uid, generation, second)
        except (ValueError, TypeError) as exc:
            raise KubernetesDataError("Invalid runtime API contract: " + str(exc)) from exc
