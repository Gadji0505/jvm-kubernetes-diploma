"""SLO feasibility and explicit multiobjective scalarization, without imputing data."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from .domain import Configuration, Measurement, finite


@dataclass(frozen=True, slots=True)
class SLO:
    latency_p95_ms: float = 200.0
    error_fraction: float = 0.01
    min_completion_fraction: float = 0.99
    min_coverage_fraction: float = 0.95
    max_staleness_s: float = 30.0
    min_duration_s: float = 30.0
    min_started: int = 100

    def __post_init__(self) -> None:
        from .domain import integer
        for name in ("latency_p95_ms", "max_staleness_s", "min_duration_s"):
            finite(name, getattr(self, name), 0.000001)
        for name in ("error_fraction", "min_completion_fraction", "min_coverage_fraction"):
            value = getattr(self, name)
            finite(name, value)
            if value > 1:
                raise ValueError("SLO fractions must be <= 1")
        if self.min_completion_fraction == 0 or self.min_coverage_fraction == 0:
            raise ValueError("Completion and coverage thresholds must be positive")
        integer("min_started", self.min_started)


@dataclass(frozen=True, slots=True)
class ObjectivePolicy:
    cpu_baseline_m: float = 1000.0
    memory_baseline_mib: float = 1024.0
    latency_baseline_ms: float = 200.0
    cpu_weight: float = 0.4
    memory_weight: float = 0.4
    latency_weight: float = 0.2

    def __post_init__(self) -> None:
        for name in ("cpu_baseline_m", "memory_baseline_mib", "latency_baseline_ms"):
            finite(name, getattr(self, name), 0.000001)
        for name in ("cpu_weight", "memory_weight", "latency_weight"):
            finite(name, getattr(self, name))
        if abs(self.cpu_weight + self.memory_weight + self.latency_weight - 1) > 1e-9:
            raise ValueError("Objective weights must sum to 1")


@dataclass(frozen=True, slots=True)
class Assessment:
    objective: float
    constraints: tuple[float, ...]
    data_valid: bool
    reasons: tuple[str, ...]
    resource_cpu: float
    resource_memory: float
    latency: float

    @property
    def feasible(self) -> bool:
        return self.data_valid and all(c <= 0 for c in self.constraints)


def assess(config: Configuration, measurement: Measurement,
           slo: SLO = SLO(), policy: ObjectivePolicy = ObjectivePolicy()) -> Assessment:
    reasons: list[str] = []
    if measurement.duration_s < slo.min_duration_s:
        reasons.append("window_too_short")
    if measurement.started < slo.min_started:
        reasons.append("insufficient_requests")
    if measurement.coverage_fraction < slo.min_coverage_fraction:
        reasons.append("incomplete_telemetry")
    if measurement.max_staleness_s > slo.max_staleness_s:
        reasons.append("stale_telemetry")
    constraints = (
        measurement.latency_p95_ms / slo.latency_p95_ms - 1,
        measurement.error_fraction - slo.error_fraction,
        slo.min_completion_fraction - measurement.completion_fraction,
        float(measurement.restarts),
        float(measurement.oom_kills),
    )
    labels = ("latency_slo", "error_slo", "completion_slo", "restart", "oom_kill")
    reasons.extend(label for label, value in zip(labels, constraints, strict=True) if value > 0)
    cpu = config.cpu_request_m / policy.cpu_baseline_m
    memory = config.memory_request_mib / policy.memory_baseline_mib
    latency = measurement.latency_p95_ms / policy.latency_baseline_ms
    objective = policy.cpu_weight * cpu + policy.memory_weight * memory + policy.latency_weight * latency
    invalid = {"window_too_short", "insufficient_requests", "incomplete_telemetry", "stale_telemetry"}
    return Assessment(objective, constraints, not any(r in invalid for r in reasons),
                      tuple(reasons), cpu, memory, latency)


def pareto_indices(points: Sequence[Sequence[float]]) -> tuple[int, ...]:
    """Indices not dominated in all-minimization objectives. Equal points survive."""
    if not points:
        return ()
    dimensions = len(points[0])
    if not dimensions or any(len(p) != dimensions for p in points):
        raise ValueError("Pareto points must have a common positive dimensionality")
    for point in points:
        for value in point:
            finite("Pareto objective", value, -float("inf"))
    return tuple(i for i, p in enumerate(points) if not any(
        j != i and all(a <= b for a, b in zip(q, p, strict=True))
        and any(a < b for a, b in zip(q, p, strict=True))
        for j, q in enumerate(points)))
