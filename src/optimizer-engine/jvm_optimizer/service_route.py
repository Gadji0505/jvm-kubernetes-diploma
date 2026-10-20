"""Attest the declared ClusterIP Service and its exact measured Pod endpoints.

These are bracketed control-plane observations, not a packet trace or a proof of
equal request distribution. A proxy opt-in is only for loopback protocol tests.
"""
from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import re
import time
from dataclasses import asdict, dataclass
from typing import cast
from urllib.parse import urlsplit

from .domain import finite, integer
from .journal import canonical, mapping
from .kubernetes import KubernetesClient, KubernetesError, RuntimeSnapshot, WorkloadRef, object_identity
from .telemetry import validate_dns


class ServiceRouteError(KubernetesError):
    """Traffic cannot be attributed to the declared Service and workload cohort."""


class ServiceRouteTransition(ServiceRouteError):
    """The endpoint controller has not converged to the measured ready cohort."""


def _objects(value: object, name: str) -> list[dict[str, object]]:
    if not isinstance(value, list):
        raise ServiceRouteError("Invalid " + name)
    return [mapping(v, name) for v in cast(list[object], value)]


def _text(value: object, name: str) -> str:
    if not isinstance(value, str) or not value:
        raise ServiceRouteError("Missing " + name)
    return value


def _condition(conditions: dict[str, object], name: str, default: bool) -> bool:
    value = conditions.get(name)
    if value is None:
        return default
    if type(value) is not bool:
        raise ServiceRouteError("Endpoint condition is not a boolean: " + name)
    return value


@dataclass(frozen=True, slots=True)
class ServiceRef:
    namespace: str
    name: str
    port: int = 8080
    port_name: str = "http"
    cluster_domain: str = "cluster.local"
    allow_loopback_proxy: bool = False

    def __post_init__(self) -> None:
        for name in (self.namespace, self.name, self.port_name):
            validate_dns(name)
        validate_dns(self.cluster_domain, subdomain=True)
        integer("Service port", self.port)
        if self.port > 65535 or type(self.allow_loopback_proxy) is not bool:
            raise ValueError("Invalid Service route policy")


@dataclass(frozen=True, slots=True)
class ServiceIdentity:
    uid: str
    spec_sha256: str

    def __post_init__(self) -> None:
        if not self.uid or re.fullmatch(r"[a-f0-9]{64}", self.spec_sha256) is None:
            raise ValueError("Invalid pinned Service identity")

    @classmethod
    def from_dict(cls, obj: dict[str, object]) -> ServiceIdentity:
        if set(obj) != {"uid", "spec_sha256"}:
            raise ValueError("Invalid Service identity schema")
        return cls(_text(obj["uid"], "Service UID"), _text(obj["spec_sha256"], "Service digest"))


@dataclass(frozen=True, slots=True)
class Endpoint:
    pod_name: str
    pod_uid: str
    ip: str
    port: int


@dataclass(frozen=True, slots=True)
class RouteProof:
    service: ServiceIdentity
    observed_at: float
    slices: tuple[tuple[str, str, str], ...]  # name, UID, resourceVersion
    endpoints: tuple[Endpoint, ...]
    loopback_proxy: bool

    def verify_bracket(self, after: RouteProof) -> None:
        if (self.service != after.service or self.slices != after.slices or self.endpoints != after.endpoints
                or self.loopback_proxy != after.loopback_proxy or self.observed_at > after.observed_at):
            raise ServiceRouteError("Service/EndpointSlice changed across the traffic window")


class ServiceRouteReader:
    def __init__(self, client: KubernetesClient, workload: WorkloadRef, service: ServiceRef,
                 origin: str) -> None:
        if workload.namespace != service.namespace:
            raise ValueError("Traffic Service must belong to the dedicated workload namespace")
        self.client, self.workload, self.service, self.origin = client, workload, service, origin
        self.path = "/api/v1/namespaces/" + service.namespace + "/services/" + service.name
        self.slices_path = "/apis/discovery.k8s.io/v1/namespaces/" + service.namespace + "/endpointslices"

    def _service(self, obj: dict[str, object]) -> tuple[ServiceIdentity, dict[str, object], bool]:
        meta, spec = mapping(obj.get("metadata"), "Service metadata"), mapping(obj.get("spec"), "Service spec")
        if (meta.get("name") != self.service.name or meta.get("namespace") != self.service.namespace
                or meta.get("deletionTimestamp") is not None or obj.get("kind") != "Service" or obj.get("apiVersion") != "v1"):
            raise ServiceRouteError("Unexpected Service identity")
        if (spec.get("type", "ClusterIP") != "ClusterIP" or spec.get("publishNotReadyAddresses", False) is not False
                or spec.get("internalTrafficPolicy", "Cluster") != "Cluster" or spec.get("sessionAffinity", "None") != "None"
                or spec.get("trafficDistribution") is not None or spec.get("externalName") is not None):
            raise ServiceRouteError("Service routing policy is outside the declared experiment protocol")
        raw_ips = spec.get("clusterIPs")
        if not isinstance(raw_ips, list) or not raw_ips:
            raise ServiceRouteError("A routable ClusterIP Service is required")
        ips = {str(ipaddress.ip_address(_text(v, "ClusterIP"))) for v in cast(list[object], raw_ips)}
        if _text(spec.get("clusterIP"), "primary ClusterIP") not in ips:
            raise ServiceRouteError("Inconsistent Service ClusterIP fields")
        selector = mapping(spec.get("selector"), "Service selector")
        if not selector or not all(isinstance(v, str) and v for v in selector.values()):
            raise ServiceRouteError("An explicit nonempty Service selector is required")
        ports = [p for p in _objects(spec.get("ports"), "Service ports") if p.get("name") == self.service.port_name]
        if (len(ports) != 1 or type(ports[0].get("port")) is not int or ports[0].get("port") != self.service.port
                or ports[0].get("protocol", "TCP") != "TCP"):
            raise ServiceRouteError("Service HTTP port differs from the declared route")
        parsed = urlsplit(self.origin)
        if (parsed.scheme != "http" or not parsed.hostname or parsed.username or parsed.password
                or parsed.path not in ("", "/") or parsed.query or parsed.fragment):
            raise ServiceRouteError("Target HTTP origin must be a credential-free Service root")
        actual_port = parsed.port if parsed.port is not None else 80
        if not 1 <= actual_port <= 65535:
            raise ServiceRouteError("Invalid target origin port")
        proxy = False
        try:
            proxy = self.service.allow_loopback_proxy and ipaddress.ip_address(parsed.hostname).is_loopback
        except ValueError:
            proxy = False
        allowed = {self.service.name + "." + self.service.namespace + ".svc",
                   self.service.name + "." + self.service.namespace + ".svc." + self.service.cluster_domain} | ips
        if not proxy and (parsed.hostname.rstrip(".") not in allowed or actual_port != self.service.port):
            raise ServiceRouteError("HTTP origin does not identify the declared Kubernetes Service")
        identity = ServiceIdentity(object_identity(obj)[0], hashlib.sha256(canonical(spec)).hexdigest())
        return identity, ports[0], proxy

    async def identity(self) -> ServiceIdentity:
        try:
            return self._service(await self.client.get(self.path))[0]
        except (ValueError, TypeError, KeyError) as exc:
            raise ServiceRouteError("Malformed Service identity: " + type(exc).__name__) from exc

    def validate(self, obj: dict[str, object], slices: tuple[dict[str, object], ...], runtime: RuntimeSnapshot,
                 expected: ServiceIdentity) -> RouteProof:
        try:
            return self._validate(obj, slices, runtime, expected)
        except (ValueError, TypeError, KeyError) as exc:
            raise ServiceRouteError("Malformed endpoint route: " + type(exc).__name__) from exc

    def _validate(self, obj: dict[str, object], slices: tuple[dict[str, object], ...], runtime: RuntimeSnapshot,
                  expected: ServiceIdentity) -> RouteProof:
        identity, port, proxy = self._service(obj)
        if identity != expected:
            raise ServiceRouteError("Service UID/spec differs from the pinned experiment binding")
        selector = mapping(mapping(obj["spec"], "Service spec")["selector"], "selector")
        families = {ipaddress.ip_address(_text(v, "ClusterIP")).version
                    for v in cast(list[object], mapping(obj["spec"], "spec")["clusterIPs"])}
        pods: dict[str, tuple[str, set[str]]] = {}
        for pod in runtime.pods:
            labels = mapping(mapping(pod.raw_pod.get("metadata"), "Pod metadata").get("labels"), "Pod labels")
            if any(labels.get(k) != v for k, v in selector.items()):
                raise ServiceRouteError("Service selector does not match the measured Pod cohort")
            status = mapping(pod.raw_pod.get("status"), "Pod status")
            ips = {str(ipaddress.ip_address(_text(v.get("ip"), "Pod IP"))) for v in _objects(status.get("podIPs"), "Pod IPs")}
            if not ips:
                raise ServiceRouteError("Measured Pod has no actual IP addresses")
            pods[pod.identity.name] = (pod.identity.uid, ips)
            containers = [c for c in _objects(mapping(pod.raw_pod.get("spec"), "Pod spec").get("containers"), "containers") if c.get("name") == self.workload.container]
            if len(containers) != 1:
                raise ServiceRouteError("Target container is missing or ambiguous")
            target = port.get("targetPort", port["port"])
            if isinstance(target, str):
                named = [p for p in _objects(containers[0].get("ports"), "container ports") if p.get("name") == target]
                if (len(named) != 1 or named[0].get("protocol", "TCP") != "TCP"
                        or type(named[0].get("containerPort")) is not int or named[0]["containerPort"] != self.workload.port):
                    raise ServiceRouteError("Named targetPort does not identify the measured HTTP container")
            elif type(target) is not int or target != self.workload.port:
                raise ServiceRouteError("Service targetPort differs from measured workload port")
        if len(pods) != len(runtime.pods) or len({uid for uid, _ in pods.values()}) != len(pods):
            raise ServiceRouteError("Measured Pod cohort contains duplicate identities")
        all_ips = [ip for _, ips in pods.values() for ip in ips]
        if len(set(all_ips)) != len(all_ips):
            raise ServiceRouteError("Measured Pods share an ambiguous backend IP")
        expected_endpoints = {Endpoint(name, uid, ip, self.workload.port) for name, (uid, ips) in pods.items()
                              for ip in ips if ipaddress.ip_address(ip).version in families}
        if not pods or not slices:
            raise ServiceRouteTransition("Service endpoints have not converged")
        endpoints: set[Endpoint] = set()
        versions: list[tuple[str, str, str]] = []
        for item in slices:
            meta = mapping(item.get("metadata"), "EndpointSlice metadata")
            labels = mapping(meta.get("labels"), "EndpointSlice labels")
            owners = [o for o in _objects(meta.get("ownerReferences"), "EndpointSlice owners") if o.get("controller") is True]
            # Typed list items omit TypeMeta on the real API wire; the GVR is
            # fixed by slices_path. Reject contradictory TypeMeta if supplied.
            if (item.get("kind") not in (None, "EndpointSlice") or item.get("apiVersion") not in (None, "discovery.k8s.io/v1")
                    or meta.get("namespace") != self.service.namespace or meta.get("deletionTimestamp") is not None
                    or labels.get("kubernetes.io/service-name") != self.service.name
                    or labels.get("endpointslice.kubernetes.io/managed-by") != "endpointslice-controller.k8s.io"
                    or len(owners) != 1 or owners[0].get("kind") != "Service" or owners[0].get("uid") != expected.uid
                    or owners[0].get("name") != self.service.name):
                raise ServiceRouteError("EndpointSlice is not managed by the pinned Service")
            uid, version = object_identity(item)
            versions.append((_text(meta.get("name"), "EndpointSlice name"), uid, version))
            address_type = item.get("addressType")
            if address_type not in ("IPv4", "IPv6") or int(str(address_type)[-1]) not in families:
                raise ServiceRouteError("Unsupported endpoint address family")
            selected = [p for p in _objects(item.get("ports"), "EndpointSlice ports") if p.get("name") == self.service.port_name]
            if (len(selected) != 1 or selected[0].get("protocol", "TCP") != "TCP"
                    or type(selected[0].get("port")) is not int or selected[0]["port"] != self.workload.port):
                raise ServiceRouteError("EndpointSlice routes to a different backend port")
            for endpoint in _objects(item.get("endpoints"), "endpoints"):
                raw_conditions = endpoint.get("conditions")
                conditions = mapping(raw_conditions, "endpoint conditions") if raw_conditions is not None else {}
                if (not _condition(conditions, "ready", True) or not _condition(conditions, "serving", True)
                        or _condition(conditions, "terminating", False)):
                    raise ServiceRouteTransition("An endpoint is not ready/serving/nonterminating")
                target_ref = mapping(endpoint.get("targetRef"), "endpoint targetRef")
                name = _text(target_ref.get("name"), "endpoint Pod name")
                if (name not in pods or target_ref.get("kind") != "Pod" or target_ref.get("namespace") != self.service.namespace
                        or target_ref.get("uid") != pods[name][0]):
                    raise ServiceRouteTransition("Endpoint Pod UID does not match the measured cohort")
                addresses = endpoint.get("addresses")
                if not isinstance(addresses, list) or len(cast(list[object], addresses)) != 1:
                    raise ServiceRouteError("Controller-managed endpoint must identify exactly one backend IP")
                for raw in cast(list[object], addresses):
                    ip = ipaddress.ip_address(_text(raw, "endpoint IP"))
                    if str(ip) not in pods[name][1] or str(ip.version) != str(address_type)[-1]:
                        raise ServiceRouteError("Endpoint IP differs from actual Pod IP/address family")
                    endpoints.add(Endpoint(name, pods[name][0], str(ip), self.workload.port))
        if len({uid for _, uid, _ in versions}) != len(versions):
            raise ServiceRouteError("Duplicate EndpointSlice identity")
        if endpoints != expected_endpoints or {e.pod_name for e in endpoints} != set(pods):
            raise ServiceRouteTransition("Service endpoints omit part of the measured Pod cohort")
        return RouteProof(identity, time.time(), tuple(sorted(versions)),
                          tuple(sorted(endpoints, key=lambda e: (e.pod_name, e.ip, e.port))), proxy)

    async def prove(self, runtime: RuntimeSnapshot, expected: ServiceIdentity) -> RouteProof:
        try:
            before = await self.client.get(self.path)
            slices = await self.client.list(self.slices_path, "kubernetes.io/service-name=" + self.service.name)
            proof = self.validate(before, slices, runtime, expected)
            if self._service(await self.client.get(self.path))[0] != expected:
                raise ServiceRouteError("Service changed while reading its endpoints")
            return proof
        except (ValueError, TypeError, KeyError) as exc:
            raise ServiceRouteError("Malformed Service route: " + type(exc).__name__) from exc

    async def wait_ready(self, runtime: RuntimeSnapshot, expected: ServiceIdentity, *, timeout_s: float = 10,
                         poll_s: float = 0.25) -> RouteProof:
        finite("route readiness timeout", timeout_s, 1e-6)
        finite("route readiness poll", poll_s, 1e-6)
        try:
            async with asyncio.timeout(timeout_s):
                while True:
                    try:
                        return await self.prove(runtime, expected)
                    except ServiceRouteTransition:
                        await asyncio.sleep(poll_s)
        except TimeoutError as exc:
            raise ServiceRouteError("EndpointSlice readiness budget exhausted") from exc

    def binding(self, identity: ServiceIdentity) -> dict[str, object]:
        return {"ref": asdict(self.service), "identity": asdict(identity)}
