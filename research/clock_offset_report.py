"""Summarize recorded clock readings and distinguish shift from read uncertainty."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from jvm_load.runner import ClockSample


def interval(start: ClockSample, end: ClockSample) -> tuple[float, float]:
    if end.monotonic_before < start.monotonic_after:
        raise ValueError('Clock samples overlap or are reversed')
    delta = end.wall - start.wall
    return (delta - (end.monotonic_after - start.monotonic_before),
            delta - (end.monotonic_before - start.monotonic_after))


def endpoint_line(samples: list[ClockSample]) -> tuple[float, float]:
    """Return the fitted rate and the largest bounded residual at sampled points."""
    if len(samples) < 2:
        raise ValueError('Two or more clock samples are required')
    start = samples[0]
    intervals = [interval(start, sample) for sample in samples[1:]]
    minimum, maximum = intervals[-1]
    elapsed = samples[-1].monotonic - start.monotonic
    if elapsed <= 0:
        raise ValueError('Clock samples must span a positive duration')
    rate = (minimum + maximum) / (2 * elapsed)
    residual_bound = 0.0
    for sample, (low, high) in zip(samples[1:], intervals, strict=True):
        predicted = rate * (sample.monotonic - start.monotonic)
        residual_bound = max(residual_bound, abs(low - predicted), abs(high - predicted))
    return rate, residual_bound


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('--seconds', type=int, default=780)
    args = parser.parse_args()
    raw = args.source.read_bytes()
    rows = [json.loads(line) for line in raw.splitlines()]
    if args.seconds < 1 or [row['second'] for row in rows] != list(range(args.seconds + 1)):
        raise ValueError('Expected a complete ordered diagnostic trace')
    summary = {}
    for key in ('first', 'narrowest'):
        samples = [ClockSample(**row[key]) for row in rows]
        intervals = [interval(samples[0], sample) for sample in samples[1:]]
        minimum, maximum = intervals[-1]
        rate, residual_bound = endpoint_line(samples)
        summary[key] = dict(
            endpoint_shift_interval_ms=[minimum * 1000, maximum * 1000],
            endpoint_read_uncertainty_ms=(maximum - minimum) * 1000,
            maximum_read_width_ms=max(s.monotonic_after - s.monotonic_before for s in samples) * 1000,
            endpoint_rate_ppm=rate * 1_000_000,
            maximum_endpoint_line_residual_bound_ms=residual_bound * 1000,
            maximum_offset_bound_ms=max(max(abs(low), abs(high)) for low, high in intervals) * 1000)
    print(json.dumps(dict(samples=len(rows), sha256=hashlib.sha256(raw).hexdigest(),
                          measurements=summary), indent=2, allow_nan=False))


if __name__ == '__main__':
    main()
