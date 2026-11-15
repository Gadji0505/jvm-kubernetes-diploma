"""Replay a bounded affine UTC projection from paired wall/monotonic readings."""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Sequence

from .runner import ClockSample

MAX_SAMPLE_GAP_S = 2.0


@dataclass(frozen=True, slots=True)
class ClockProjection:
    start: ClockSample
    end: ClockSample
    rate: float
    residual_bound_s: float

    def to_utc(self, monotonic: float) -> float:
        if not self.start.monotonic <= monotonic <= self.end.monotonic:
            raise ValueError('UTC projection requires a bracketed monotonic timestamp')
        return self.start.wall + (monotonic - self.start.monotonic) * self.rate

    def traffic_time_to_utc(self, timestamp: float) -> float:
        """Convert the load generator's epoch-anchored monotonic timeline."""
        return self.to_utc(self.start.monotonic + (timestamp - self.start.wall))


def fit_projection(samples: Sequence[ClockSample], *, max_gap_s: float,
                   residual_budget_s: float) -> ClockProjection:
    """Use endpoint anchors and check the fitted clock against intermediate reads."""
    if len(samples) < 3:
        raise ValueError('Endpoint anchors and an intermediate reading are required')
    if not all(math.isfinite(v) and v > 0 for v in (max_gap_s, residual_budget_s)):
        raise ValueError('Finite positive projection budgets are required')
    for left, right in zip(samples[:-1], samples[1:], strict=True):
        if right.monotonic_before <= left.monotonic_after or right.wall <= left.wall:
            raise ValueError('Clock reads overlap or move backward')
        if right.monotonic_after - left.monotonic_before > max_gap_s:
            raise ValueError('Clock sampling gap exceeds its budget')
    first, last = samples[0], samples[-1]
    rate = (last.wall - first.wall) / (last.monotonic - first.monotonic)
    residual_bound = 0.0
    for sample in samples:
        delta = sample.wall - first.wall
        earliest = (sample.monotonic_before - first.monotonic) * rate
        latest = (sample.monotonic_after - first.monotonic) * rate
        residual_bound = max(residual_bound, abs(delta - earliest), abs(delta - latest))
    if residual_bound > residual_budget_s:
        raise ValueError('Observed projection residual exceeds its budget')
    return ClockProjection(first, last, rate, residual_bound)
