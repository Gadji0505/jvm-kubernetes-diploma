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
        elapsed = samples[-1].monotonic - samples[0].monotonic
        rate = (minimum + maximum) / (2 * elapsed)
        residuals = [
            max(abs(low - predicted), abs(high - predicted))
            for sample, (low, high) in zip(samples[1:], intervals, strict=True)
            for predicted in [rate * (sample.monotonic - samples[0].monotonic)]
        ]
        summary[key] = dict(
            endpoint_shift_interval_ms=[minimum * 1000, maximum * 1000],
            endpoint_read_uncertainty_ms=(maximum - minimum) * 1000,
            maximum_read_width_ms=max(s.monotonic_after - s.monotonic_before for s in samples) * 1000,
            endpoint_rate_ppm=rate * 1_000_000,
            maximum_endpoint_line_residual_bound_ms=max(residuals) * 1000,
            maximum_offset_bound_ms=max(max(abs(low), abs(high)) for low, high in intervals) * 1000)
    print(json.dumps(dict(samples=len(rows), sha256=hashlib.sha256(raw).hexdigest(),
                          measurements=summary), indent=2, allow_nan=False))


if __name__ == '__main__':
    main()
