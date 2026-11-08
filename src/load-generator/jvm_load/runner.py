"""Bounded open-loop traffic; end-to-end latency starts at the intended arrival."""
from __future__ import annotations

import asyncio
import json
import os
import time
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Literal, Sequence, TextIO
from urllib.parse import urlsplit

import aiohttp

from jvm_optimizer.domain import finite, integer
from .schedule import Arrival, TrafficStage, arrivals, percentile


@dataclass(frozen=True, slots=True)
class RunnerOptions:
    concurrency: int = 32
    timeout_s: float = 5.0
    max_scheduler_lag_s: float = 0.05
    max_response_bytes: int = 65536
    max_requests: int = 1000000
    seed: int = 17
    arrival_process: Literal["deterministic", "poisson"] = "deterministic"

    def __post_init__(self) -> None:
        for name in ("concurrency", "max_response_bytes", "max_requests"):
            integer(name, getattr(self, name))
        integer("seed", self.seed, 0)
        for name in ("timeout_s", "max_scheduler_lag_s"):
            finite(name, getattr(self, name), 1e-9)
        if self.arrival_process not in ("deterministic", "poisson"):
            raise ValueError("Unknown arrival process")


@dataclass(frozen=True, slots=True)
class RequestSample:
    sequence: int
    phase: str
    stage: str
    scheduled_at: float
    started_at: float | None
    finished_at: float
    status: int | None
    outcome: str
    latency_ms: float | None
    scheduler_lag_ms: float


@dataclass(frozen=True, slots=True)
class LoadSummary:
    phase: str
    started_at: float
    offered_end_at: float
    drain_end_at: float
    scheduled: int
    started: int
    succeeded: int
    failed: int
    dropped: int
    p95_ms: float | None
    p99_ms: float | None
    goodput_rps: float
    actual_start_rps: float
    error_fraction: float
    completion_fraction: float
    peak_inflight: int


@dataclass(frozen=True, slots=True)
class ClockSample:
    """An epoch reading bounded by two reads of the same monotonic clock."""

    wall: float
    monotonic_before: float
    monotonic_after: float

    def __post_init__(self) -> None:
        finite("wall clock", self.wall)
        finite("monotonic clock before", self.monotonic_before, -float("inf"))
        finite("monotonic clock after", self.monotonic_after, self.monotonic_before)

    @classmethod
    def capture(cls) -> ClockSample:
        before = time.perf_counter()
        return cls(time.time(), before, time.perf_counter())

    @property
    def monotonic(self) -> float:
        return self.monotonic_before + (self.monotonic_after - self.monotonic_before) / 2

    def project(self, monotonic: float) -> float:
        return self.wall + (monotonic - self.monotonic)

    def offset_change_bound(self, after: ClockSample) -> float:
        """Bound the observed endpoint offset change including read uncertainty."""
        if after.monotonic_before < self.monotonic_after:
            raise ValueError("Clock samples overlap or are reversed")
        epoch_delta = after.wall - self.wall
        min_delta = after.monotonic_before - self.monotonic_after
        max_delta = after.monotonic_after - self.monotonic_before
        return max(abs(epoch_delta - min_delta), abs(epoch_delta - max_delta))


class _Accumulator:
    def __init__(self, phase: str, output: TextIO, wall_start: float,
                 monotonic_start: float, duration: float) -> None:
        self.phase, self.output = phase, output
        self.wall_start, self.monotonic_start, self.duration = wall_start, monotonic_start, duration
        self.scheduled, self.started, self.succeeded, self.failed, self.dropped = 0, 0, 0, 0, 0
        self.latencies: list[float] = []
        self.peak_inflight = 0

    def wall(self, monotonic: float) -> float:
        return self.wall_start + (monotonic - self.monotonic_start)

    def record(self, sample: RequestSample) -> None:
        self.scheduled += 1
        if sample.started_at is None:
            self.dropped += 1
        else:
            self.started += 1
            if sample.outcome == "success":
                self.succeeded += 1
            else:
                self.failed += 1
            if sample.latency_ms is None:
                raise RuntimeError("Started requests require an observed latency")
            self.latencies.append(sample.latency_ms)
        self.output.write(json.dumps({"kind": "request", **asdict(sample)}, ensure_ascii=False, allow_nan=False) + "\n")

    def summarize(self, finished: float) -> LoadSummary:
        if self.scheduled != self.started + self.dropped or self.started != self.succeeded + self.failed:
            raise RuntimeError("Load request accounting failed")
        return LoadSummary(self.phase, self.wall_start, self.wall_start + self.duration, self.wall(finished),
                           self.scheduled, self.started, self.succeeded, self.failed, self.dropped,
                           percentile(self.latencies, 0.95), percentile(self.latencies, 0.99),
                           self.succeeded / self.duration, self.started / self.duration,
                           self.failed / self.started if self.started else 1.0,
                           self.succeeded / self.scheduled if self.scheduled else 0.0, self.peak_inflight)


async def _run_phase(session: aiohttp.ClientSession, endpoint: str, stages: Sequence[TrafficStage],
                     options: RunnerOptions, phase: str, output: TextIO,
                     timeline: ClockSample) -> LoadSummary:
    clock = time.perf_counter()
    wall = timeline.project(clock)
    duration = sum(s.duration_s for s in stages)
    accumulator = _Accumulator(phase, output, wall, clock, duration)
    active: set[asyncio.Task[None]] = set()

    async def request(arrival: Arrival) -> None:
        stage = stages[arrival.stage_index]
        started = time.perf_counter()
        status: int | None = None
        outcome = "transport_error"
        try:
            async with session.get(endpoint, params=stage.query(options.seed + arrival.sequence)) as response:
                status = response.status
                # Stream the complete bounded response; ClientTimeout.total covers all chunks.
                size = 0
                async for chunk in response.content.iter_chunked(16384):
                    size += len(chunk)
                    if size > options.max_response_bytes:
                        outcome = "response_too_large"
                        break
                else:
                    outcome = "success" if 200 <= status < 300 else "http_error"
        except TimeoutError:
            outcome = "timeout"
        except (aiohttp.ClientError, OSError):
            outcome = "transport_error"
        ended = time.perf_counter()
        accumulator.record(RequestSample(arrival.sequence, phase, stage.name, wall + arrival.offset_s,
                                         accumulator.wall(started), accumulator.wall(ended), status, outcome,
                                         (ended - clock - arrival.offset_s) * 1000,
                                         max(0, started - clock - arrival.offset_s) * 1000))

    async with asyncio.TaskGroup() as group:
        for arrival in arrivals(stages, options.arrival_process, options.seed, options.max_requests):
            target = clock + arrival.offset_s
            # On Windows, asyncio may wake before the high-resolution target.
            while (delay := target - time.perf_counter()) > 0:
                await asyncio.sleep(delay)
            now = time.perf_counter()
            active.difference_update(t for t in tuple(active) if t.done())
            reason = ("dropped_late" if now - target > options.max_scheduler_lag_s else
                      "dropped_concurrency" if len(active) >= options.concurrency else "")
            if reason:
                accumulator.record(RequestSample(arrival.sequence, phase, stages[arrival.stage_index].name,
                                                 wall + arrival.offset_s, None, accumulator.wall(now),
                                                 None, reason, None, max(0, now - target) * 1000))
                continue
            task = group.create_task(request(arrival))
            active.add(task)
            accumulator.peak_inflight = max(accumulator.peak_inflight, len(active))
            task.add_done_callback(active.discard)
        while (remaining := clock + duration - time.perf_counter()) > 0:
            await asyncio.sleep(remaining)
    return accumulator.summarize(time.perf_counter())


async def run_load(base_url: str, stages: Sequence[TrafficStage], options: RunnerOptions,
                   raw_log: Path, warmup_s: float = 5.0, *,
                   clock: ClockSample | None = None) -> tuple[LoadSummary | None, LoadSummary]:
    parsed = urlsplit(base_url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("Base URL must be HTTP(S) without embedded credentials")
    if parsed.query or parsed.fragment or parsed.path not in ("", "/"):
        raise ValueError("Base URL must identify the service root")
    finite("warmup duration", warmup_s)
    if not stages:
        raise ValueError("At least one traffic stage is required")
    # Validate expected budget before opening a log or sending any request.
    if sum(s.expected_arrivals for s in stages) > options.max_requests:
        raise ValueError("Traffic schedule exceeds the expected request budget")
    raw_log.parent.mkdir(parents=True, exist_ok=True)
    timeout = aiohttp.ClientTimeout(total=options.timeout_s, ceil_threshold=float("inf"))
    with raw_log.open("x", encoding="utf-8", newline="\n") as output:
        timeline = clock if clock is not None else ClockSample.capture()
        output.write(json.dumps({"kind": "header", "schema": 1, "options": asdict(options),
                                 "stages": [asdict(s) for s in stages], "warmup_s": warmup_s,
                                 "wall_anchor": timeline.wall}, allow_nan=False) + "\n")
        try:
            connector = aiohttp.TCPConnector(limit=options.concurrency)
            async with aiohttp.ClientSession(connector=connector, timeout=timeout, trust_env=False,
                                             raise_for_status=False) as session:
                warmup = None
                if warmup_s:
                    stage = replace(stages[0], name="warmup", duration_s=warmup_s, end_rps=stages[0].start_rps)
                    warmup = await _run_phase(session, base_url.rstrip("/") + "/work", [stage], options, "warmup", output, timeline)
                measured = await _run_phase(session, base_url.rstrip("/") + "/work", stages, options, "measure", output, timeline)
            output.write(json.dumps({"kind": "summary", "measured": asdict(measured),
                                     "warmup": asdict(warmup) if warmup else None}, allow_nan=False) + "\n")
        except BaseException as exc:
            output.write(json.dumps({"kind": "interrupted", "error_type": type(exc).__name__}, allow_nan=False) + "\n")
            raise
        finally:
            output.flush()
            os.fsync(output.fileno())
    return warmup, measured
