"""Deterministic exploratory blocked warmup design; creates no cluster objects."""
from __future__ import annotations

import argparse
import json
import random
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal


@dataclass(frozen=True)
class Run:
    ordinal: int
    block: int
    workload: Literal['CPU', 'ALLOCATION']
    warmup_s: int
    arrival_rps: int
    allocation_kib: int
    cpu_iterations: int
    traffic_seed: int
    session: str

    @property
    def scheduled_arrivals(self) -> int:
        return self.arrival_rps * (self.warmup_s + 60)


def build(seed: int = 79031) -> tuple[Run, ...]:
    if type(seed) is not int or seed < 0:
        raise ValueError('Nonnegative integer schedule seed required')
    rng = random.Random(seed)
    result: list[Run] = []
    for block in range(1, 6):
        treatments: list[tuple[Literal['CPU', 'ALLOCATION'], int]] = [
            (profile, warmup) for profile in ('CPU', 'ALLOCATION') for warmup in (40, 80, 160)]
        rng.shuffle(treatments)
        for profile, warmup in treatments:
            cpu = profile == 'CPU'
            result.append(Run(len(result) + 1, block, profile, warmup,
                400 if cpu else 200, 0 if cpu else 16384, 2000000 if cpu else 0,
                (1000 if cpu else 2000) + block,
                f'warmup-7-b{block}-' + ('cpu' if cpu else 'alloc') + f'-w{warmup}'))
    return tuple(result)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--seed', type=int, default=79031)
    args = parser.parse_args()
    runs = build(args.seed)
    document = {'schema': 1, 'design_revision': 2, 'status': 'SCHEDULE_ONLY_NO_JOBS', 'schedule_seed': args.seed,
        'python': sys.version.split()[0], 'randomizer': 'Python random.Random.shuffle; serialized order is authoritative',
        'independent_unit': 'one fresh two-Pod deployment-level run; HTTP requests and Pods are not repetitions',
        'blocks': 5, 'warmups_s': [40, 80, 160], 'measurement_s': 60,
        'physical_attempts': len(runs), 'scheduled_arrivals': sum(r.scheduled_arrivals for r in runs),
        'runs': [asdict(run) for run in runs]}
    with args.output.open('x', encoding='utf-8', newline='\n') as file:
        json.dump(document, file, indent=2, allow_nan=False)
        file.write('\n')
    print('PASS saved', len(runs), 'planned runs;', document['scheduled_arrivals'], 'scheduled arrivals; no Jobs created')


if __name__ == '__main__':
    main()
