"""Cohort-bound telemetry windows; missing and stale samples are never zeros."""
from __future__ import annotations

import asyncio
import json
import math
import re
from dataclasses import dataclass
from typing import Mapping
from uuid import UUID

from jvm_load.runner import ClockSample, LoadSummary
from .domain import Measurement, finite, integer
from .prometheus import PrometheusClient, QueryResult, range_grid, timestamp_milliseconds


class TelemetryError(RuntimeError):
    """An unverifiable window must be recorded as a failed trial, not fabricated."""


def validate_dns(name: str, subdomain: bool = False) -> None:
    pieces = name.split(".") if subdomain else [name]
    if len(name) > (253 if subdomain else 63) or not all(
            re.fullmatch(r"[a-z0-9](?:[-a-z0-9]{0,61}[a-z0-9])?", p) for p in pieces):
        raise ValueError("Invalid Kubernetes DNS identifier")


@dataclass(frozen=True, slots=True)
class PodIdentity:
    name: str
    uid: str
    jvm_run_id: str
    container_id: str

    def __post_init__(self) -> None:
        validate_dns(self.name, subdomain=True)
        if str(UUID(self.uid)) != self.uid:
            raise ValueError("Pod UID must be canonical UUID")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,191}", self.jvm_run_id):
            raise ValueError("Invalid JVM process identity")
        if not re.fullmatch(r"[a-z0-9]+://[a-f0-9]{16,128}", self.container_id):
            raise ValueError("Invalid runtime container identity")


@dataclass(frozen=True, slots=True)
class MetricScope:
    namespace: str
    container: str
    pods: tuple[PodIdentity, ...]
    trial_id: int
    jvm_job: str = "target"
    container_job: str = "kubelet-cadvisor"

    def __post_init__(self) -> None:
        validate_dns(self.namespace)
        validate_dns(self.container)
        integer("trial id", self.trial_id)
        for job in (self.jvm_job, self.container_job):
            if not job or len(job) > 253 or any(ord(char) < 32 for char in job):
                raise ValueError("An explicit bounded scrape job is required")
        if not self.pods or len({p.name for p in self.pods}) != len(self.pods):
            raise ValueError("A nonempty unique pod cohort is required")
        if len({p.uid for p in self.pods}) != len(self.pods) or len({p.jvm_run_id for p in self.pods}) != len(self.pods):
            raise ValueError("UID and JVM run identities must be unique within a cohort")

    def selector(self, jvm: bool, heap: bool = False) -> str:
        fields = ["namespace=" + json.dumps(self.namespace), "job=" + json.dumps(self.jvm_job if jvm else self.container_job),
                  "pod=~" + json.dumps("|".join(re.escape(p.name) for p in self.pods))]
        if jvm:
            fields.append("jvm_run_id=~" + json.dumps("|".join(re.escape(p.jvm_run_id) for p in self.pods)))
            if heap:
                fields.append('area="heap"')
        else:
            fields.append("container=" + json.dumps(self.container))
        return "{" + ",".join(fields) + "}"


@dataclass(frozen=True, slots=True)
class RuntimeWindow:
    observed_before: float
    observed_after: float
    before: tuple[PodIdentity, ...]
    after: tuple[PodIdentity, ...]
    restarts: int
    oom_kills: int

    def __post_init__(self) -> None:
        finite("runtime before", self.observed_before)
        finite("runtime after", self.observed_after)
        integer("restarts", self.restarts, 0)
        integer("oom kills", self.oom_kills, 0)
        if self.observed_after < self.observed_before:
            raise ValueError("Runtime observation times must be ordered")

    def validate(self, scope: MetricScope, load: LoadSummary) -> None:
        expected = sorted(scope.pods, key=lambda p: p.name)
        if sorted(self.before, key=lambda p: p.name) != expected or sorted(self.after, key=lambda p: p.name) != expected:
            raise TelemetryError("Pod UID, container or JVM identity changed across the measurement window")
        if self.observed_before > load.started_at or self.observed_after < load.drain_end_at:
            raise TelemetryError("Runtime snapshots do not bracket offered traffic and drain: "
                f"observed_before={self.observed_before!r}, load_start={load.started_at!r}, "
                f"load_drain={load.drain_end_at!r}, observed_after={self.observed_after!r}")


@dataclass(frozen=True, slots=True)
class WindowPolicy:
    step_s: float = 5.0
    rate_window_s: int = 30
    max_sample_age_s: float = 15.0
    alignment_tolerance_s: float = 0.002

    def __post_init__(self) -> None:
        for name in ("step_s", "max_sample_age_s", "alignment_tolerance_s"):
            finite(name, getattr(self, name), 1e-9)
        integer("rate window", self.rate_window_s)
        if self.alignment_tolerance_s >= self.step_s / 2:
            raise ValueError("Timestamp alignment tolerance must be less than half a step")

    @property
    def clock_offset_budget_s(self) -> float:
        """Budget at most a quarter of one grid step and never above 50 ms."""
        return min(self.step_s / 4, 0.05)


def traffic_runtime_bounds(start: ClockSample, end: ClockSample, policy: WindowPolicy) -> tuple[float, float]:
    offset_bound = start.offset_change_bound(end)
    if offset_bound > policy.clock_offset_budget_s:
        raise TelemetryError(f"Traffic clock offset change bound {offset_bound:.9f}s exceeds "
                             f"{policy.clock_offset_budget_s:.9f}s")
    return start.wall, start.project(end.monotonic_before)


@dataclass(frozen=True, slots=True)
class TelemetryReport:
    scope: MetricScope
    runtime: RuntimeWindow
    measurement: Measurement
    expected_steps: int
    complete_steps: int
    queries: tuple[tuple[str, str], ...]
    results: tuple[tuple[str, QueryResult], ...]
    query_window_utc: tuple[float, float] | None = None


def histogram_quantile(buckets: Mapping[float, float], q: float) -> float:
    """Classic cumulative histogram interpolation, matching the +Inf tail convention."""
    finite("quantile", q)
    if q > 1 or len(buckets) < 2 or math.inf not in buckets:
        raise TelemetryError("A quantile requires [0,1] and a complete cumulative histogram")
    ordered = sorted(buckets.items())
    previous = 0.0
    for bound, count in ordered:
        if math.isnan(bound) or bound <= 0:
            raise TelemetryError("Duration histogram bounds must be positive")
        finite("histogram count", count)
        if count < previous:
            raise TelemetryError("Cumulative histogram is not monotone")
        previous = count
    total = buckets[math.inf]
    if total == 0:
        return 0.0
    target = q * total
    lower, cumulative = 0.0, 0.0
    for upper, count in ordered:
        if count >= target:
            if math.isinf(upper):
                return lower
            fraction = (target - cumulative) / (count - cumulative) if count > cumulative else 0.0
            return lower + (upper - lower) * fraction
        lower, cumulative = upper, count
    raise TelemetryError("Histogram does not contain its declared total")


class TelemetryCollector:
    def __init__(self, client: PrometheusClient, policy: WindowPolicy = WindowPolicy()) -> None:
        self.client, self.policy = client, policy

    def queries(self, scope: MetricScope) -> dict[str, str]:
        c, j, heap = scope.selector(False), scope.selector(True), scope.selector(True, heap=True)
        rate = f"[{self.policy.rate_window_s}s]"
        cpu = "container_cpu_usage_seconds_total" + c
        memory = "container_memory_working_set_bytes" + c
        periods = "container_cpu_cfs_periods_total" + c
        throttled = "container_cpu_cfs_throttled_periods_total" + c
        heap_metric = "jvm_memory_used_bytes" + heap
        return {
            "cpu": f"sum by(pod)(rate({cpu}{rate}))",
            "memory": f"sum by(pod)({memory})",
            "heap": f"sum by(pod)({heap_metric})",
            "throttle": f"sum by(pod)(rate({throttled}{rate})) / clamp_min(sum by(pod)(rate({periods}{rate})), 1e-12)",
            "jvm_age": f"max by(pod)(time() - timestamp({heap_metric}))",
            "memory_age": f"max by(pod)(time() - timestamp({memory}))",
            "cpu_age": f"max by(pod)(time() - timestamp({cpu}))",
            "periods_age": f"max by(pod)(time() - timestamp({periods}))",
            "throttled_age": f"max by(pod)(time() - timestamp({throttled}))",
            "identity": f"count by(pod,pod_uid,jvm_run_id,instance)(jvm_memory_used_bytes{j})",
        }

    def _aligned(self, result: QueryResult, scope: MetricScope, start: float,
                 step: float, steps: int, identity: bool = False) -> dict[tuple[str, int], float]:
        if result.kind != "matrix" or result.warnings or result.infos:
            raise TelemetryError("An unannotated matrix result is required for a measurement window")
        expected = {p.name: p for p in scope.pods}
        cells: dict[tuple[str, int], float] = {}
        for series in result.series:
            pod = series.label("pod")
            if pod not in expected:
                raise TelemetryError("Telemetry includes an unexpected or unidentified pod")
            if identity and (series.label("pod_uid") != expected[pod].uid or series.label("jvm_run_id") != expected[pod].jvm_run_id):
                raise TelemetryError("JVM metric labels do not match the runtime cohort")
            if identity and not series.label("instance"):
                raise TelemetryError("The JVM scrape endpoint instance is missing")
            for sample in series.samples:
                index = round((sample.timestamp - start) / step)
                if not 0 <= index < steps or abs(sample.timestamp - start - index * step) > self.policy.alignment_tolerance_s:
                    raise TelemetryError("Metric timestamp does not align with the requested query grid")
                finite("telemetry value", sample.value)
                key = (pod, index)
                if key in cells:
                    raise TelemetryError("More than one aggregate series addresses the same pod and time")
                cells[key] = sample.value
        return cells

    @staticmethod
    def _pod_values(result: QueryResult, scope: MetricScope, at: float) -> dict[str, float]:
        if result.kind != "vector" or result.warnings or result.infos:
            raise TelemetryError("An unannotated instant vector is required")
        values: dict[str, float] = {}
        for series in result.series:
            pod = series.label("pod")
            if pod not in {p.name for p in scope.pods} or pod in values or len(series.samples) != 1:
                raise TelemetryError("GC counter does not cover the expected unique pod cohort")
            sample = series.samples[0]
            if abs(sample.timestamp - at) > 0.002:
                raise TelemetryError("GC counter is evaluated at the wrong time")
            finite("GC events", sample.value)
            values[pod] = sample.value
        if set(values) != {p.name for p in scope.pods}:
            raise TelemetryError("GC counters are missing for one or more pods")
        return values

    def _gc_quantile(self, result: QueryResult, scope: MetricScope,
                     counts: Mapping[str, float], at: float) -> float:
        if result.kind != "vector" or result.warnings or result.infos:
            raise TelemetryError("GC buckets must be an unannotated vector")
        per_pod: dict[str, dict[float, float]] = {p.name: {} for p in scope.pods}
        for series in result.series:
            pod, upper = series.label("pod"), series.label("le")
            if pod not in per_pod or upper is None or len(series.samples) != 1:
                raise TelemetryError("GC histogram labels or sample count are invalid")
            bound = float(upper)
            sample = series.samples[0]
            if abs(sample.timestamp - at) > 0.002 or bound in per_pod[pod]:
                raise TelemetryError("GC bucket timestamp or uniqueness mismatch")
            per_pod[pod][bound] = sample.value
        boundaries: set[float] | None = None
        aggregate: dict[float, float] = {}
        for pod, buckets in per_pod.items():
            histogram_quantile(buckets, 0.99)  # Validate every pod before aggregation.
            if not math.isclose(buckets[math.inf], counts[pod], rel_tol=1e-6, abs_tol=1e-6):
                raise TelemetryError("GC histogram total disagrees with the event counter")
            if boundaries is not None and set(buckets) != boundaries:
                raise TelemetryError("Pod histograms use incompatible bucket boundaries")
            boundaries = set(buckets)
            for bound, count in buckets.items():
                aggregate[bound] = aggregate.get(bound, 0.0) + count
        return histogram_quantile(aggregate, 0.99) * 1000

    async def collect(self, scope: MetricScope, load: LoadSummary,
                      runtime: RuntimeWindow, *,
                      query_window_utc: tuple[float, float] | None = None) -> TelemetryReport:
        runtime.validate(scope, load)
        if load.phase != "measure" or load.p95_ms is None or load.p99_ms is None:
            raise TelemetryError("Completed measured traffic and actual latency samples are required")
        load_start, load_end = load.started_at, load.offered_end_at
        if load_end <= load_start or load.drain_end_at < load_end:
            raise TelemetryError("Offered and drain window boundaries are inconsistent")
        start, end = query_window_utc if query_window_utc is not None else (load_start, load_end)
        if not (math.isfinite(start) and math.isfinite(end) and 0 <= start < end):
            raise TelemetryError("Prometheus requires finite, ordered UTC boundaries")
        grid_start, grid_step = start, self.policy.step_s
        if query_window_utc is not None:
            first_ms, interval_ms, steps = range_grid(start, end, self.policy.step_s)
            grid_start, grid_step = first_ms / 1000, interval_ms / 1000
            last_ms = timestamp_milliseconds(end)
            gc_at, gc_duration_ms = last_ms / 1000, last_ms - first_ms
        else:
            steps = math.floor((end - start) / grid_step) + 1
            gc_at, gc_duration_ms = end, math.ceil((end - start) * 1000)
        if steps < 2:
            raise TelemetryError("Telemetry window is too short for the query resolution")
        queries = self.queries(scope)
        results_list = await asyncio.gather(*(self.client.query_range(q, start, end, self.policy.step_s) for q in queries.values()))
        results = dict(zip(queries, results_list, strict=True))
        matrices = {key: self._aligned(value, scope, grid_start, grid_step, steps, key == "identity")
                    for key, value in results.items()}
        ages = tuple(k for k in matrices if k.endswith("_age"))
        complete: list[int] = []
        seen_ages: list[float] = []
        for index in range(steps):
            keys = [(p.name, index) for p in scope.pods]
            if not all(cell in values for values in matrices.values() for cell in keys):
                continue
            sample_ages = [matrices[name][cell] for name in ages for cell in keys]
            seen_ages.extend(sample_ages)
            if max(sample_ages) > self.policy.max_sample_age_s or any(matrices["identity"][cell] <= 0 for cell in keys):
                continue
            if any(matrices["throttle"][cell] > 1 for cell in keys):
                raise TelemetryError("CPU throttle period fraction is outside [0,1]")
            complete.append(index)
        if not complete:
            raise TelemetryError("No fully attributed, fresh telemetry step exists; missing data cannot be zero")
        window = f"[{gc_duration_ms}ms]"
        gc_query = "sum by(pod)(increase(jvm_gc_pause_seconds_count" + scope.selector(True) + window + "))"
        gc_result = await self.client.query(gc_query, gc_at)
        counts = self._pod_values(gc_result, scope, gc_at)
        queries["gc_count"], results["gc_count"] = gc_query, gc_result
        gc_p99 = 0.0
        if sum(counts.values()) > 0:
            bucket_query = "sum by(pod,le)(increase(jvm_gc_pause_seconds_bucket" + scope.selector(True) + window + "))"
            buckets = await self.client.query(bucket_query, gc_at)
            gc_p99 = self._gc_quantile(buckets, scope, counts, gc_at)
            queries["gc_buckets"], results["gc_buckets"] = bucket_query, buckets

        def total(name: str, index: int) -> float:
            return sum(matrices[name][(p.name, index)] for p in scope.pods)

        measurement = Measurement(
            started_at=load_start, ended_at=load_end, scheduled=load.scheduled, started=load.started,
            succeeded=load.succeeded, failed=load.failed, dropped=load.dropped,
            latency_p95_ms=load.p95_ms, latency_p99_ms=load.p99_ms,
            cpu_mean_cores=sum(total("cpu", i) for i in complete) / len(complete),
            memory_peak_mib=max(total("memory", i) for i in complete) / 1024 ** 2,
            heap_peak_mib=max(total("heap", i) for i in complete) / 1024 ** 2,
            gc_pause_p99_ms=gc_p99,
            throttled_fraction=max(matrices["throttle"][(p.name, i)] for p in scope.pods for i in complete),
            coverage_fraction=len(complete) / steps, max_staleness_s=max(seen_ages),
            restarts=runtime.restarts, oom_kills=runtime.oom_kills,
        )
        return TelemetryReport(scope, runtime, measurement, steps, len(complete),
                               tuple(queries.items()), tuple(results.items()), query_window_utc)
