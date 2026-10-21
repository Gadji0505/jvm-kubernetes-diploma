"""Strict, bounded JSON configuration. No executable imports or implicit coercion."""
from __future__ import annotations

import json
import ipaddress
import math
from dataclasses import MISSING, asdict, dataclass, fields, is_dataclass
from pathlib import Path
from typing import Callable, Literal, cast, get_args, get_origin, get_type_hints
from urllib.parse import urlsplit

from jvm_load.runner import RunnerOptions
from jvm_load.schedule import TrafficStage

from .actuation import ResizePolicy
from .controller import ControllerPolicy, TrafficProgram
from .coordination import LeasePolicy
from .domain import Axis, ChangeLimits, Configuration, SearchSpace
from .direct import DirectOptimizer, DirectOptions
from .journal import canonical, mapping
from .kubernetes import KubernetesOptions, WorkloadRef
from .objective import ObjectivePolicy, SLO
from .online import OnlineOptimizer, OnlineOptions
from .prometheus import ClientOptions
from .rollout import RolloutPolicy
from .search import SearchOptions
from .service_route import ServiceRef
from .surrogate import GPParameters
from .telemetry import WindowPolicy

MAX_CONFIG_BYTES = 1024 * 1024


@dataclass(frozen=True, slots=True)
class RunConfiguration:
    schema: Literal[1]
    workload: WorkloadRef
    service: ServiceRef
    service_url: str
    prometheus_url: str
    traffic: TrafficProgram
    controller: ControllerPolicy
    space: SearchSpace = SearchSpace()
    slo: SLO = SLO()
    objective: ObjectivePolicy = ObjectivePolicy()
    online: OnlineOptions = OnlineOptions()
    gp: GPParameters = GPParameters()
    window: WindowPolicy = WindowPolicy()
    kubernetes_options: KubernetesOptions = KubernetesOptions()
    prometheus_options: ClientOptions = ClientOptions()

    def __post_init__(self) -> None:
        if type(self.schema) is not int or self.schema != 1:
            raise ValueError('Unsupported run configuration schema')
        if self.workload.namespace != self.service.namespace:
            raise ValueError('Workload and Service must share the dedicated namespace')
        for name, value in (('service_url', self.service_url), ('prometheus_url', self.prometheus_url)):
            parsed = urlsplit(value)
            if (parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or parsed.password
                    or parsed.query or parsed.fragment or parsed.path not in ('', '/')):
                raise ValueError(name + ' must be a credential-free HTTP(S) origin')
            if parsed.port is not None and not 1 <= parsed.port <= 65535:
                raise ValueError(name + ' has an invalid port')
        target = urlsplit(self.service_url)
        if target.scheme != 'http':
            raise ValueError('The declared target Service protocol is HTTP')
        hostname = cast(str, target.hostname).rstrip('.')
        allowed_dns = {self.service.name + '.' + self.service.namespace + '.svc',
                       self.service.name + '.' + self.service.namespace + '.svc.' + self.service.cluster_domain}
        proxy = False
        if hostname not in allowed_dns:
            try:
                address = ipaddress.ip_address(hostname)
            except ValueError as exc:
                raise ValueError('service_url must name the declared Service DNS or a verifiable ClusterIP') from exc
            proxy = self.service.allow_loopback_proxy and address.is_loopback
            if address.is_loopback and not proxy:
                raise ValueError('Loopback Service origin requires explicit proxy mode')
        if not proxy and (target.port if target.port is not None else 80) != self.service.port:
            raise ValueError('service_url port differs from the declared Service port')
        if not self.prometheus_options.reject_warnings:
            raise ValueError('Optimization requires Prometheus warnings to invalidate the observation')
        self.space.validate(self.controller.baseline)
        self.controller.change_limits.region(self.space, self.controller.baseline)
        if self.traffic.warmup_s < self.window.rate_window_s + self.window.step_s:
            raise ValueError('Warmup must cover the rate window and one complete query step')
        if sum(s.duration_s for s in self.traffic.stages) < max(self.slo.min_duration_s, 2 * self.window.step_s):
            raise ValueError('Measured traffic is shorter than the declared SLO/telemetry protocol')
        self.traffic.scaled(1)
        if sum(s.expected_arrivals for s in self.traffic.stages) < self.slo.min_started:
            raise ValueError('Expected traffic is below the minimum measurement request count')

    def to_dict(self) -> dict[str, object]:
        return asdict(self)

    @property
    def canonical_bytes(self) -> bytes:
        return canonical(self.to_dict())


@dataclass(frozen=True, slots=True)
class DirectRunConfiguration:
    """Explicit strategy envelope; the legacy execution canonical form is intact."""
    schema: Literal[2]
    execution: RunConfiguration
    strategy: DirectOptions

    def __post_init__(self) -> None:
        if type(self.schema) is not int or self.schema != 2:
            raise ValueError('Unsupported direct configuration schema')
        if (not isinstance(cast(object, self.execution), RunConfiguration)
                or not isinstance(cast(object, self.strategy), DirectOptions)):
            raise ValueError('Direct configuration requires typed execution and strategy')

    def to_dict(self) -> dict[str, object]:
        return asdict(self)

    @property
    def canonical_bytes(self) -> bytes:
        return canonical(self.to_dict())


CampaignConfiguration = RunConfiguration | DirectRunConfiguration


def execution_configuration(config: CampaignConfiguration) -> RunConfiguration:
    return config.execution if isinstance(config, DirectRunConfiguration) else config


def validate_trial_budget(config: CampaignConfiguration, total: int) -> None:
    """A partial invocation may stop early but cannot extend a direct campaign."""
    if type(total) is not int or total < 1:
        raise ValueError('Positive total trial budget required')
    if isinstance(config, DirectRunConfiguration) and total > config.strategy.total_trials:
        raise ValueError('Requested schedule exceeds the immutable direct physical trial budget')


def make_optimizer(path: Path, config: CampaignConfiguration) -> OnlineOptimizer | DirectOptimizer:
    execution = execution_configuration(config)
    if isinstance(config, DirectRunConfiguration):
        return DirectOptimizer(path, execution.space, execution.slo, execution.objective, config.strategy)
    return OnlineOptimizer(path, execution.space, execution.slo, execution.objective, execution.online, execution.gp)


# Only these local dataclasses can be constructed; JSON never names a module/class.
_CONSTRUCTORS: dict[object, Callable[..., object]] = {cls: cls for cls in (
    RunConfiguration, DirectRunConfiguration, DirectOptions, WorkloadRef, ServiceRef, TrafficProgram, TrafficStage, RunnerOptions,
    ControllerPolicy, Configuration, SearchSpace, Axis, ChangeLimits, ResizePolicy, RolloutPolicy,
    LeasePolicy, SLO, ObjectivePolicy, OnlineOptions, SearchOptions, GPParameters,
    WindowPolicy, KubernetesOptions, ClientOptions)}


def _default_json(value: object) -> object:
    """Dataclass defaults obey the same JSON field types as explicit values."""
    if is_dataclass(value) and not isinstance(value, type):
        return _default_json(asdict(value))
    if isinstance(value, (tuple, list)):
        return [_default_json(item) for item in cast(tuple[object, ...] | list[object], value)]
    if isinstance(value, dict):
        return {key: _default_json(item) for key, item in mapping(cast(object, value), 'default object').items()}
    return value


def _decode(value: object, hint: object, path: str) -> object:
    constructor = _CONSTRUCTORS.get(hint)
    if constructor is not None:
        obj = mapping(value, path)
        cls = cast(type[object], hint)
        hints = cast(dict[str, object], get_type_hints(cls))
        declared = tuple(field for field in fields(cast(type[RunConfiguration], cls)) if field.init)
        allowed = {field.name for field in declared}
        if not set(obj) <= allowed:
            raise ValueError(path + ': unknown fields ' + ','.join(sorted(set(obj) - allowed)))
        kwargs: dict[str, object] = {}
        for field in declared:
            if field.name in obj:
                raw = obj[field.name]
            elif field.default is not MISSING:
                raw = _default_json(field.default)
            elif field.default_factory is not MISSING:
                raw = _default_json(field.default_factory())
            else:
                raise ValueError(path + ': missing required field ' + field.name)
            kwargs[field.name] = _decode(raw, hints[field.name], path + '.' + field.name)
        try:
            return constructor(**kwargs)
        except (TypeError, ValueError) as exc:
            raise ValueError(path + ': invalid or incomplete ' + cls.__name__ + ' (' + str(exc) + ')') from exc
    origin = get_origin(hint)
    arguments = cast(tuple[object, ...], get_args(hint))
    if origin is Literal:
        if not any(type(value) is type(option) and value == option for option in arguments):
            raise ValueError(path + ': value is outside the declared enum')
        return value
    if origin is tuple and len(arguments) == 2 and arguments[1] is Ellipsis:
        if not isinstance(value, list):
            raise ValueError(path + ': expected a JSON array')
        return tuple(_decode(item, arguments[0], path + '[' + str(i) + ']')
                     for i, item in enumerate(cast(list[object], value)))
    if hint is str and isinstance(value, str):
        return value
    if hint is bool and type(value) is bool:
        return value
    if hint is int and type(value) is int:
        return value
    if hint is float and type(value) in (int, float) and math.isfinite(cast(float, value)):
        return float(cast(float, value))
    raise ValueError(path + ': JSON type does not match the declared field')


def _pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Duplicate JSON key: ' + key)
        result[key] = value
    return result


def _nonfinite(value: str) -> object:
    raise ValueError('Nonfinite JSON number is not allowed: ' + value)


def parse_configuration(content: bytes) -> CampaignConfiguration:
    if len(content) > MAX_CONFIG_BYTES:
        raise ValueError('Run configuration exceeds the 1MiB parser budget')
    try:
        raw: object = json.loads(content.decode('utf-8-sig'), object_pairs_hook=_pairs, parse_constant=_nonfinite)
        obj = mapping(raw, 'configuration')
        schema = obj.get('schema')
        if type(schema) is not int or schema not in (1, 2):
            raise ValueError('Unsupported run configuration schema')
        kind = RunConfiguration if schema == 1 else DirectRunConfiguration
        return cast(CampaignConfiguration, _decode(obj, kind, 'configuration'))
    except (OverflowError, RecursionError) as exc:
        raise ValueError('Configuration exceeds finite numeric or JSON nesting limits') from exc


def load_configuration(path: Path) -> CampaignConfiguration:
    if path.stat().st_size > MAX_CONFIG_BYTES:
        raise ValueError('Run configuration exceeds the 1MiB parser budget')
    return parse_configuration(path.read_bytes())
