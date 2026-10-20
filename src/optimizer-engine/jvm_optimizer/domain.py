"""Immutable experiment inputs and a bounded, discrete resource search space."""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from itertools import product
from typing import Mapping, Sequence, cast


def finite(name: str, value: object, minimum: float = 0.0) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number")
    if not math.isfinite(value) or value < minimum:
        raise ValueError(f"{name} must be finite and >= {minimum}")


def integer(name: str, value: int, minimum: int = 1) -> None:
    if type(value) is not int or value < minimum:
        raise ValueError(f"{name} must be an integer >= {minimum}")


@dataclass(frozen=True, slots=True)
class Configuration:
    xms_mib: int
    xmx_mib: int
    cpu_request_m: int
    cpu_limit_m: int
    memory_request_mib: int
    memory_limit_mib: int

    def __post_init__(self) -> None:
        for name, value in asdict(self).items():
            integer(name, value)
        if self.xms_mib > self.xmx_mib:
            raise ValueError("Xms must not exceed Xmx")
        if self.cpu_request_m > self.cpu_limit_m:
            raise ValueError("CPU request must not exceed limit")
        if self.memory_request_mib > self.memory_limit_mib:
            raise ValueError("Memory request must not exceed limit")
        if self.xmx_mib >= self.memory_limit_mib:
            raise ValueError("Heap must leave room for non-heap memory")

    def values(self) -> tuple[int, ...]:
        return (self.xms_mib, self.xmx_mib, self.cpu_request_m, self.cpu_limit_m,
                self.memory_request_mib, self.memory_limit_mib)

    def to_dict(self) -> dict[str, int]:
        return asdict(self)

    @classmethod
    def from_dict(cls, value: Mapping[str, int]) -> Configuration:
        expected = set(cls.__dataclass_fields__)
        if set(value) != expected:
            raise ValueError(f"Configuration requires exactly {sorted(expected)}")
        return cls(**value)


@dataclass(frozen=True, slots=True)
class Axis:
    low: int
    high: int
    step: int

    def __post_init__(self) -> None:
        for name in ("low", "high", "step"):
            integer(name, getattr(self, name))
        if self.low > self.high or (self.high - self.low) % self.step:
            raise ValueError("Axis requires ordered, aligned endpoints (equal freezes the axis)")

    def contains(self, value: int) -> bool:
        return type(value) is int and self.low <= value <= self.high and (value - self.low) % self.step == 0

    def nearest(self, value: float) -> int:
        finite("axis value", value, -math.inf)
        snapped = self.low + math.floor((value - self.low) / self.step + 0.5) * self.step
        return min(self.high, max(self.low, snapped))

    def floor(self, value: float) -> int:
        finite("axis value", value, -math.inf)
        result = self.low + math.floor((min(value, self.high) - self.low) / self.step) * self.step
        if result < self.low:
            raise ValueError("No axis value satisfies this upper bound")
        return result

    def ceil(self, value: float) -> int:
        finite("axis value", value, -math.inf)
        result = self.low + math.ceil((max(value, self.low) - self.low) / self.step) * self.step
        if result > self.high:
            raise ValueError("No axis value satisfies this lower bound")
        return result


@dataclass(frozen=True, slots=True)
class SearchSpace:
    axes: tuple[Axis, ...] = field(default_factory=lambda: (
        Axis(64, 1024, 64), Axis(128, 2048, 64),
        Axis(100, 2000, 50), Axis(100, 2000, 50),
        Axis(256, 3072, 64), Axis(384, 4096, 64),
    ))
    native_reserve_mib: int = 128

    def __post_init__(self) -> None:
        integer("native reserve", self.native_reserve_mib)
        if len(self.axes) != 6 or not all(isinstance(a, Axis) for a in cast(tuple[object, ...], self.axes)):
            raise ValueError("Search space must have six resource axes")
        xms, xmx, cr, cl, mr, ml = self.axes
        if (xms.low > xmx.low or cr.low > cl.low or mr.low > ml.low
                or xmx.low + self.native_reserve_mib > ml.low):
            raise ValueError("Lower endpoints must form a feasible configuration")

    def validate(self, config: Configuration) -> None:
        for axis, value in zip(self.axes, config.values(), strict=True):
            if not axis.contains(value):
                raise ValueError("Configuration is outside the discrete search space")
        if config.xmx_mib + self.native_reserve_mib > config.memory_limit_mib:
            raise ValueError("Configuration violates the native memory reserve policy")

    def encode(self, config: Configuration) -> tuple[float, ...]:
        self.validate(config)
        return tuple((value - axis.low) / (axis.high - axis.low) if axis.high != axis.low else 0.0
                     for axis, value in zip(self.axes, config.values(), strict=True))

    def contains(self, config: Configuration) -> bool:
        try:
            self.validate(config)
        except ValueError:
            return False
        return True

    def validate_region(self, region: SearchSpace) -> None:
        if region.native_reserve_mib != self.native_reserve_mib:
            raise ValueError("A local region cannot change the global native reserve policy")
        for parent, local in zip(self.axes, region.axes, strict=True):
            if local.step != parent.step or not parent.contains(local.low) or not parent.contains(local.high):
                raise ValueError("Local region must be an aligned subset of the global lattice")

    @property
    def lattice_size(self) -> int:
        """Upper bound before coupling constraints, used only to bound enumeration."""
        return math.prod((axis.high - axis.low) // axis.step + 1 for axis in self.axes)

    def configurations(self, max_lattice_size: int) -> tuple[Configuration, ...]:
        integer("enumeration budget", max_lattice_size)
        if self.lattice_size > max_lattice_size:
            raise ValueError("Discrete lattice exceeds the declared enumeration budget")
        configs: list[Configuration] = []
        grids = [range(axis.low, axis.high + 1, axis.step) for axis in self.axes]
        for values in product(*grids):
            try:
                config = Configuration(*values)
                self.validate(config)
            except ValueError:
                continue
            configs.append(config)
        return tuple(configs)

    def decode(self, unit: Sequence[float]) -> Configuration:
        if len(unit) != 6:
            raise ValueError("Six normalized coordinates are required")
        for coordinate in unit:
            finite("normalized coordinate", coordinate)
            if coordinate > 1:
                raise ValueError("Normalized coordinates must be in [0, 1]")
        values = [a.nearest(a.low + float(u) * (a.high - a.low))
                  for a, u in zip(self.axes, unit, strict=True)]
        values[1] = self.axes[1].floor(min(values[1], values[5] - self.native_reserve_mib))
        values[0] = self.axes[0].floor(min(values[0], values[1]))
        values[2] = self.axes[2].floor(min(values[2], values[3]))
        values[4] = self.axes[4].floor(min(values[4], values[5]))
        config = Configuration(*values)
        self.validate(config)
        return config


@dataclass(frozen=True, slots=True)
class ChangeLimits:
    """Maximum absolute change per physical trial, in the six configuration units.

    Zero freezes an axis, supporting genuine JVM-only/resources-only ablations.
    Coupled lower bounds remove only configurations that were already invalid.
    """
    max_delta: tuple[int, ...] = (256, 512, 500, 1000, 512, 1024)

    def __post_init__(self) -> None:
        if len(self.max_delta) != 6:
            raise ValueError("Change limits require six explicit deltas")
        for delta in self.max_delta:
            integer("maximum configuration delta", delta, 0)

    def region(self, space: SearchSpace, current: Configuration) -> SearchSpace:
        space.validate(current)
        axes = [Axis(axis.ceil(max(axis.low, value - delta)), axis.floor(min(axis.high, value + delta)), axis.step)
                for axis, value, delta in zip(space.axes, current.values(), self.max_delta, strict=True)]
        xms, xmx, cr, cl, mr, ml = axes
        axes[1] = Axis(xmx.ceil(max(xmx.low, xms.low)), xmx.high, xmx.step)
        axes[3] = Axis(cl.ceil(max(cl.low, cr.low)), cl.high, cl.step)
        axes[5] = Axis(ml.ceil(max(ml.low, mr.low, axes[1].low + space.native_reserve_mib)), ml.high, ml.step)
        region = SearchSpace(tuple(axes), space.native_reserve_mib)
        space.validate_region(region)
        region.validate(current)
        return region

    def validate_change(self, space: SearchSpace, current: Configuration, candidate: Configuration) -> None:
        self.region(space, current).validate(candidate)


@dataclass(frozen=True, slots=True)
class LoadContext:
    arrival_rps: float
    allocation_kib: float
    cpu_iterations: int

    def __post_init__(self) -> None:
        finite("arrival_rps", self.arrival_rps, 0.001)
        finite("allocation_kib", self.allocation_kib)
        integer("cpu_iterations", self.cpu_iterations, 0)

    def features(self) -> tuple[float, float, float]:
        """Log coordinates; GP length scales are calibrated in this feature space."""
        return (math.log1p(self.arrival_rps), math.log1p(self.allocation_kib),
                math.log1p(self.cpu_iterations))


@dataclass(frozen=True, slots=True)
class Measurement:
    started_at: float
    ended_at: float
    scheduled: int
    started: int
    succeeded: int
    failed: int
    dropped: int
    latency_p95_ms: float
    latency_p99_ms: float
    cpu_mean_cores: float
    memory_peak_mib: float
    heap_peak_mib: float
    gc_pause_p99_ms: float
    throttled_fraction: float
    coverage_fraction: float
    max_staleness_s: float
    restarts: int = 0
    oom_kills: int = 0

    @classmethod
    def from_dict(cls, value: Mapping[str, object]) -> Measurement:
        if set(value) != set(cls.__dataclass_fields__):
            raise ValueError("Measurement schema mismatch")
        return cls(
            started_at=cast(float, value["started_at"]), ended_at=cast(float, value["ended_at"]),
            scheduled=cast(int, value["scheduled"]), started=cast(int, value["started"]),
            succeeded=cast(int, value["succeeded"]), failed=cast(int, value["failed"]),
            dropped=cast(int, value["dropped"]), latency_p95_ms=cast(float, value["latency_p95_ms"]),
            latency_p99_ms=cast(float, value["latency_p99_ms"]), cpu_mean_cores=cast(float, value["cpu_mean_cores"]),
            memory_peak_mib=cast(float, value["memory_peak_mib"]), heap_peak_mib=cast(float, value["heap_peak_mib"]),
            gc_pause_p99_ms=cast(float, value["gc_pause_p99_ms"]), throttled_fraction=cast(float, value["throttled_fraction"]),
            coverage_fraction=cast(float, value["coverage_fraction"]), max_staleness_s=cast(float, value["max_staleness_s"]),
            restarts=cast(int, value["restarts"]), oom_kills=cast(int, value["oom_kills"]),
        )

    def __post_init__(self) -> None:
        for name in ("started_at", "ended_at", "latency_p95_ms", "latency_p99_ms",
                     "cpu_mean_cores", "memory_peak_mib", "heap_peak_mib", "gc_pause_p99_ms",
                     "throttled_fraction", "coverage_fraction", "max_staleness_s"):
            finite(name, getattr(self, name))
        for name in ("scheduled", "started", "succeeded", "failed", "dropped", "restarts", "oom_kills"):
            integer(name, getattr(self, name), 0)
        if self.ended_at <= self.started_at:
            raise ValueError("Measurement window must have positive duration")
        if self.scheduled != self.started + self.dropped or self.started != self.succeeded + self.failed:
            raise ValueError("Arrival accounting must balance after requests have drained")
        if self.latency_p99_ms < self.latency_p95_ms:
            raise ValueError("Latency percentiles are not ordered")
        if self.throttled_fraction > 1 or self.coverage_fraction > 1:
            raise ValueError("Fractions must be <= 1")

    @property
    def duration_s(self) -> float:
        return self.ended_at - self.started_at

    @property
    def error_fraction(self) -> float:
        return self.failed / self.started if self.started else 1.0

    @property
    def completion_fraction(self) -> float:
        return self.succeeded / self.scheduled if self.scheduled else 0.0
