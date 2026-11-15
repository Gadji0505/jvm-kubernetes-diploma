"""Measure epoch/monotonic offset intervals in the runner without sending traffic."""
from __future__ import annotations

import argparse
import json
import time
from dataclasses import asdict

from jvm_load.runner import ClockSample


def sample_width(sample: ClockSample) -> float:
    return sample.monotonic_after - sample.monotonic_before


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--seconds', type=int, default=780)
    args = parser.parse_args()
    if not 1 <= args.seconds <= 1800:
        parser.error('Expected 1–1800 diagnostic seconds')
    started = time.perf_counter()
    for index in range(args.seconds + 1):
        time.sleep(max(0, started + index - time.perf_counter()))
        first = ClockSample.capture()
        narrowest = min((first, *(ClockSample.capture() for _ in range(7))), key=sample_width)
        print(json.dumps({'second': index, 'first': asdict(first), 'narrowest': asdict(narrowest)},
                         allow_nan=False), flush=True)


if __name__ == '__main__':
    main()
