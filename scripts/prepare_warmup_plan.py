"""Prepare all immutable warmup policies/jobs offline; does not authorize execution."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import zipfile
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for path in ('.tools/python', 'src/optimizer-engine', 'src/load-generator'):
    sys.path.insert(0, str(ROOT / path))

from audit_prometheus_window import array, obj
from warmup_schedule import Run, build
from render_optimizer_job import render
from jvm_optimizer.configuration import DirectRunConfiguration, load_configuration, parse_configuration
from jvm_optimizer.domain import Configuration
from jvm_optimizer.objective import SLO

IMAGE = 'docker.io/library/jvm-opt-optimizer@sha256:07b03d4f1f43ea3499c2882930173535636eb51cf85baad3f73cff8f7b109586'


def read_schedule(raw: bytes) -> tuple[Run, ...]:
    document = obj(json.loads(raw))
    assert document['design_revision'] == 2
    assert document['schema'] == 1 and document['schedule_seed'] == 79031
    assert document['blocks'] == 5 and document['measurement_s'] == 60
    assert document['warmups_s'] == [40, 80, 160]
    assert document['physical_attempts'] == 30 and document['scheduled_arrivals'] == 1380000
    rows = [obj(row) for row in array(document['runs'])]
    # The saved order is authoritative. Check each row against its treatment,
    # ordinal and block, without reshuffling or manufacturing a new order.
    expected = {run.session: run for run in build()}
    assert len(rows) == len(expected) == 30
    result: list[Run] = []
    for ordinal, row in enumerate(rows, 1):
        session = str(row['session'])
        assert session in expected, 'Unknown or duplicate scheduled treatment'
        candidate = expected.pop(session)
        assert type(row['ordinal']) is int and row['ordinal'] == ordinal
        assert candidate.ordinal == ordinal, 'Saved order differs from seed79031 design'
        assert candidate.block == (ordinal - 1) // 6 + 1
        expected_row = asdict(candidate)
        expected_row['ordinal'] = ordinal
        assert row == expected_row, 'Serialized slot differs from fixed protocol'
        assert all(type(row[name]) is int for name in expected_row if name not in ('session', 'workload'))
        result.append(Run(ordinal, candidate.block, candidate.workload, candidate.warmup_s,
            candidate.arrival_rps, candidate.allocation_kib, candidate.cpu_iterations,
            candidate.traffic_seed, candidate.session))
    return tuple(result)


def configuration(base: DirectRunConfiguration, run: Run) -> DirectRunConfiguration:
    assert run in build(), 'Run differs from fixed schedule'
    assert base.execution.controller.baseline == Configuration(128, 512, 500, 1000, 512, 1024)
    assert base.execution.slo == SLO(), 'Do not weaken the measurement/SLO contract'
    document = obj(json.loads(base.canonical_bytes))
    strategy, execution = obj(document['strategy']), obj(document['execution'])
    strategy.update(method='static', total_trials=1, seed=run.traffic_seed)
    obj(execution['online'])['seed'] = run.traffic_seed
    traffic = obj(execution['traffic'])
    runner = obj(traffic['runner'])
    assert runner['concurrency'] == 32 and runner['timeout_s'] == 5
    assert runner['arrival_process'] == 'deterministic'
    runner['seed'] = run.traffic_seed
    traffic['runner'] = runner
    traffic['warmup_s'] = run.warmup_s
    stage, = [obj(s) for s in array(traffic['stages'])]
    stage.update(name='warmup-comparison', profile=run.workload, start_rps=run.arrival_rps,
        end_rps=run.arrival_rps, duration_s=60, allocation_kib=run.allocation_kib,
        cpu_iterations=run.cpu_iterations, retain_kib=0, block_kib=64)
    traffic['stages'], execution['traffic'] = [stage], traffic
    document['strategy'], document['execution'] = strategy, execution
    parsed = parse_configuration(json.dumps(document, allow_nan=False).encode('utf-8'))
    assert isinstance(parsed, DirectRunConfiguration)
    return parsed


def prepare(source: Path, schedule: Path, protocol: Path, output: Path) -> dict[str, object]:
    base = load_configuration(source)
    assert isinstance(base, DirectRunConfiguration)
    runs = read_schedule(schedule.read_bytes())
    files: dict[str, bytes] = {'schedule.json': schedule.read_bytes(), 'protocol.md': protocol.read_bytes()}
    entries: list[dict[str, object]] = []
    for run in runs:
        policy = configuration(base, run)
        job = 'jvm-opt-' + run.session
        manifest = render(policy, image=IMAGE, job=job, session=run.session,
            mode='new', trials=1, scales=(1.0,))
        stem = f'{run.ordinal:02d}-{run.session}'
        config_name, manifest_name = stem + '-config.json', stem + '-job.json'
        files[config_name] = policy.canonical_bytes + b'\n'
        files[manifest_name] = (json.dumps(manifest, indent=2, allow_nan=False) + '\n').encode('utf-8')
        entries.append({**asdict(run), 'job': job, 'config_file': config_name, 'job_file': manifest_name,
            'canonical_config_sha256': hashlib.sha256(policy.canonical_bytes).hexdigest()})
    index: dict[str, object] = {'schema': 1, 'status': 'CONFIGURATION_BUNDLE_PREPARED_NO_EXECUTION_SEAL',
        'image': IMAGE, 'source_policy_sha256': hashlib.sha256(source.read_bytes()).hexdigest(),
        'initialization': 'fresh cohort via operator128→192→128; driver and audit required',
        'max_initialization_lag_s': 60, 'minimum_free_bytes': 2 * 1024**3,
        'files_sha256': {name: hashlib.sha256(raw).hexdigest() for name, raw in files.items()}, 'runs': entries}
    files['index.json'] = (json.dumps(index, indent=2, allow_nan=False) + '\n').encode('utf-8')
    with zipfile.ZipFile(output, 'x', compression=zipfile.ZIP_DEFLATED) as archive:
        for name, raw in files.items():
            info = zipfile.ZipInfo(name, date_time=(2026, 10, 30, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, raw)
    return index


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--schedule', type=Path, required=True)
    parser.add_argument('--protocol', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    index = prepare(args.source, args.schedule, args.protocol, args.output)
    print('PASS prepared', len(array(index['runs'])), 'policies/jobs; no cluster changes, execution gate pending')


if __name__ == '__main__':
    main()
