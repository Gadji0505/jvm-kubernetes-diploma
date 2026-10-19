"""Piecewise-linear arrival intensity with exact inverse integrated intensity."""
from __future__ import annotations

import math
import random
from dataclasses import dataclass
from typing import Iterator, Literal, Mapping, Sequence, cast

from jvm_optimizer.domain import finite, integer


@dataclass(frozen=True, slots=True)
class TrafficStage:
    name: str
    duration_s: float
    start_rps: float
    end_rps: float
    profile: Literal["CPU", "ALLOCATION", "MIXED", "RETENTION"] = "MIXED"
    allocation_kib: int = 1024
    block_kib: int = 64
    cpu_iterations: int = 10000
    retain_kib: int = 0

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("Stage name is required")
        for name in ("duration_s", "start_rps", "end_rps"):
            finite(name, getattr(self, name), 0.000001)
        for name in ("allocation_kib", "cpu_iterations", "retain_kib"):
            integer(name, getattr(self, name), 0)
        integer("block_kib", self.block_kib)
        if self.profile not in ("CPU", "ALLOCATION", "MIXED", "RETENTION"):
            raise ValueError("Unknown traffic profile")
        if self.retain_kib > self.allocation_kib or self.profile != "RETENTION" and self.retain_kib:
            raise ValueError("Retention requires RETENTION profile and enough allocated bytes")

    @property
    def expected_arrivals(self) -> float:
        return self.duration_s * (self.start_rps + self.end_rps) / 2

    def time_at_intensity(self, intensity: float) -> float:
        finite("integrated intensity", intensity)
        if intensity > self.expected_arrivals:
            raise ValueError("Intensity lies beyond stage duration")
        slope = (self.end_rps - self.start_rps) / self.duration_s
        if abs(slope) < 1e-12:
            return intensity / self.start_rps
        discriminant = self.start_rps ** 2 + 2 * slope * intensity
        return 2 * intensity / (self.start_rps + math.sqrt(max(0, discriminant)))

    def query(self, seed: int) -> dict[str, str]:
        return {"profile": self.profile, "allocationKib": str(self.allocation_kib),
                "blockKib": str(self.block_kib), "cpuIterations": str(self.cpu_iterations),
                "retainKib": str(self.retain_kib), "seed": str(seed)}

    @classmethod
    def from_dict(cls, value: Mapping[str, object]) -> TrafficStage:
        required = {"name", "duration_s", "start_rps", "end_rps"}
        if not required.issubset(value) or not set(value).issubset(cls.__dataclass_fields__):
            raise ValueError("Traffic stage schema mismatch")
        return cls(cast(str, value["name"]), cast(float, value["duration_s"]),
                   cast(float, value["start_rps"]), cast(float, value["end_rps"]),
                   cast(Literal["CPU", "ALLOCATION", "MIXED", "RETENTION"], value.get("profile", "MIXED")),
                   cast(int, value.get("allocation_kib", 1024)), cast(int, value.get("block_kib", 64)),
                   cast(int, value.get("cpu_iterations", 10000)), cast(int, value.get("retain_kib", 0)))


@dataclass(frozen=True, slots=True)
class Arrival:
    sequence: int
    offset_s: float
    stage_index: int


def arrivals(stages: Sequence[TrafficStage], process: Literal["deterministic", "poisson"] = "deterministic",
             seed: int = 17, max_requests: int = 1000000) -> Iterator[Arrival]:
    if not stages or process not in ("deterministic", "poisson"):
        raise ValueError("A nonempty valid traffic schedule is required")
    integer("seed", seed, 0)
    integer("max_requests", max_requests)
    if sum(stage.expected_arrivals for stage in stages) > max_requests:
        raise ValueError("Schedule exceeds the configured expected request budget")
    rng = random.Random(seed)
    total = sum(stage.expected_arrivals for stage in stages)
    # A single intensity clock across all stage boundaries prevents per-stage phase resets.
    intensity = 0.5 if process == "deterministic" else rng.expovariate(1)
    stage_index, stage_start, intensity_start, sequence = 0, 0.0, 0.0, 0
    while intensity < total:
        if sequence >= max_requests:
            raise ValueError("Realized Poisson arrivals exceed the configured request budget")
        while intensity >= intensity_start + stages[stage_index].expected_arrivals:
            intensity_start += stages[stage_index].expected_arrivals
            stage_start += stages[stage_index].duration_s
            stage_index += 1
        yield Arrival(sequence, stage_start + stages[stage_index].time_at_intensity(intensity - intensity_start), stage_index)
        sequence += 1
        intensity += 1 if process == "deterministic" else rng.expovariate(1)


def percentile(values: Sequence[float], q: float) -> float | None:
    finite("percentile", q)
    if q > 1:
        raise ValueError("Percentile must be in [0, 1]")
    if not values:
        return None
    for value in values:
        finite("latency", value)
    ordered = sorted(values)
    index = q * (len(ordered) - 1)
    low = math.floor(index)
    high = math.ceil(index)
    return ordered[low] + (ordered[high] - ordered[low]) * (index - low)
