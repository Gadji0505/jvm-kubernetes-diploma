"""Prepare a bounded 2x2 CPU-limit/warmup study, never create Kubernetes objects."""
from __future__ import annotations

import hashlib
import json
import random
import zipfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from scripts.render_optimizer_job import render
from jvm_optimizer.configuration import DirectRunConfiguration, load_configuration, parse_configuration
from jvm_optimizer.domain import Configuration
from jvm_optimizer.objective import SLO
from analysis.warmup_statistics import ROOT, require, sha

ORDER_SEED = 79032
MEASUREMENT_S = 120
ARRIVAL_RPS = 400
IMAGE = 'docker.io/library/jvm-opt-optimizer@sha256:07b03d4f1f43ea3499c2882930173535636eb51cf85baad3f73cff8f7b109586'


@dataclass(frozen=True)
class Run:
    ordinal: int
    block: int
    warmup_s: int
    cpu_limit_m: int
    traffic_seed: int
    session: str


def schedule(seed: int = ORDER_SEED) -> tuple[Run, ...]:
    require(type(seed) is int and 0 <= seed < 2**32, 'Unsigned 32bit schedule seed required')
    generator = random.Random(seed)
    runs: list[Run] = []
    for block in range(1, 6):
        treatments = [(w, c) for w in (160, 640) for c in (1000, 2000)]
        generator.shuffle(treatments)
        for warmup, limit in treatments:
            runs.append(Run(len(runs) + 1, block, warmup, limit, 3000 + block,
                            f'cpu-followup-b{block}-w{warmup}-c{limit}'))
    return tuple(runs)


def configuration(base: DirectRunConfiguration, run: Run) -> DirectRunConfiguration:
    require(all(type(getattr(run, name)) is int for name in ('ordinal', 'block', 'warmup_s', 'cpu_limit_m', 'traffic_seed')),
            'Run numeric fields must be integers')
    require(run in schedule(), 'Run differs from frozen follow-up schedule')
    require(base.execution.controller.baseline == Configuration(128, 512, 500, 1000, 512, 1024), 'Unexpected source baseline')
    require(base.execution.slo == SLO(), 'Source weakened/changed SLO')
    document: dict[str, Any] = json.loads(base.canonical_bytes)
    execution, strategy = document['execution'], document['strategy']
    require(execution['space']['axes'][3] == dict(low=500, high=1500, step=100), 'Unexpected source CPU-limit axis')
    execution['space']['axes'][3]['high'] = 2000
    execution['controller']['baseline']['cpu_limit_m'] = run.cpu_limit_m
    strategy.update(method='static', total_trials=1, seed=run.traffic_seed)
    execution['online']['seed'] = run.traffic_seed
    traffic = execution['traffic']
    runner = traffic['runner']
    require(runner['concurrency'] == 32 and runner['timeout_s'] == 5
            and runner['arrival_process'] == 'deterministic', 'Changed traffic contract')
    runner['seed'] = run.traffic_seed
    traffic['warmup_s'] = run.warmup_s
    require(len(traffic['stages']) == 1, 'Expected one workload stage')
    traffic['stages'][0].update(name='cpu-followup', profile='CPU', start_rps=ARRIVAL_RPS, end_rps=ARRIVAL_RPS,
        duration_s=MEASUREMENT_S, cpu_iterations=2000000, allocation_kib=0, retain_kib=0, block_kib=64)
    result = parse_configuration(json.dumps(document, allow_nan=False).encode())
    if not isinstance(result, DirectRunConfiguration):
        raise TypeError('Expected DirectRunConfiguration')
    require(result.execution.slo == base.execution.slo, 'Changed SLO')
    return result


def prepare(output: Path, root: Path = ROOT) -> dict[str, Any]:
    require(not output.exists(), 'Refuse existing bundle overwrite')
    source = root / 'infra/optimizer/pilot-allocation-1.json'
    protocol = root / 'docs/cpu-followup-protocol.md'
    base = load_configuration(source)
    if not isinstance(base, DirectRunConfiguration):
        raise TypeError('Expected direct source policy')
    runs = schedule()
    warmup_arrivals = sum(run.warmup_s * ARRIVAL_RPS for run in runs)
    measured_arrivals = len(runs) * MEASUREMENT_S * ARRIVAL_RPS
    schedule_document = dict(schema=1, schedule_seed=ORDER_SEED, status='PLANNED_NO_JOBS',
        blocks=5, treatment_count=4, physical_attempts=len(runs), measurement_s=MEASUREMENT_S,
        scheduled_arrivals=warmup_arrivals + measured_arrivals, scheduled_measure_arrivals=measured_arrivals,
        scheduled_warmup_arrivals=warmup_arrivals, minimum_traffic_walltime_s=sum(r.warmup_s + MEASUREMENT_S for r in runs),
        independent_unit='fresh two-Pod deployment run', runs=[asdict(run) for run in runs])
    files: dict[str, bytes] = {'protocol.md': protocol.read_bytes(), 'base-policy.json': source.read_bytes(),
        'schedule.json': (json.dumps(schedule_document, indent=2) + '\n').encode()}
    entries: list[dict[str, Any]] = []
    for run in runs:
        policy = configuration(base, run)
        manifest = render(policy, image=IMAGE, job='jvm-opt-' + run.session,
                          session=run.session, mode='new', trials=1, scales=(1.0,))
        prefix = f'{run.ordinal:02}-{run.session}'
        config_name, job_name = prefix + '-config.json', prefix + '-job.json'
        files[config_name] = policy.canonical_bytes + b'\n'
        files[job_name] = (json.dumps(manifest, indent=2, allow_nan=False) + '\n').encode()
        entries.append(dict(**asdict(run), config_file=config_name, job_file=job_name,
                            canonical_configuration_sha256=hashlib.sha256(policy.canonical_bytes).hexdigest()))
    index: dict[str, Any] = dict(schema=1, status='PREPARED_NOT_EXECUTION_READY', image=IMAGE,
        producer_sha256=sha(Path(__file__)), execution_gate='New 20-slot, variable-limit executor and pre-data seal required; never use old 30-slot executor.',
        source_policy_sha256=sha(source), protocol_sha256=sha(protocol),
        basis_snapshot_sha256=sha(root / 'docs/evidence/phase-7-cpu-ergonomics-current.json'),
        quota_snapshot_sha256=sha(root / 'docs/evidence/phase-7-cpu-followup-quota.json'),
        files_sha256={name: hashlib.sha256(raw).hexdigest() for name, raw in files.items()}, runs=entries)
    files['index.json'] = (json.dumps(index, indent=2, allow_nan=False) + '\n').encode()
    with zipfile.ZipFile(output, 'x', compression=zipfile.ZIP_DEFLATED) as archive:
        for name, raw in files.items():
            info = zipfile.ZipInfo(name, date_time=(2026, 10, 31, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, raw)
    return dict(status=index['status'], archive_sha256=sha(output), entries=len(files),
                configurations=len(runs), scheduled_arrivals=schedule_document['scheduled_arrivals'])


def main() -> None:
    path = ROOT / 'docs/evidence/phase-7-cpu-followup-prepared.zip'
    print(json.dumps(prepare(path)))


if __name__ == '__main__':
    main()
