"""Successful frozen pressure sweep audit; complements raw/replay and current-state proofs."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import sys
import zipfile
from dataclasses import asdict
from pathlib import Path
from typing import Literal

ROOT = Path(__file__).resolve().parents[1]
for path in ('.tools/python', 'src/optimizer-engine', 'src/load-generator'):
    sys.path.insert(0, str(ROOT / path))
from audit_prometheus_window import array, named_pairs, number, obj, verify as verify_prometheus
from jvm_optimizer.configuration import DirectRunConfiguration, load_configuration, parse_configuration


def read(path: Path) -> dict[str, object]:
    return obj(json.loads(path.read_bytes()))


def digest(path: Path) -> str:
    result = hashlib.sha256()
    with path.open('rb') as file:
        while chunk := file.read(1024**2):
            result.update(chunk)
    return result.hexdigest()


def verify(directory: Path, snapshot: Path, kind: Literal['mixed', 'cpu'] = 'mixed') -> dict[str, object]:
    exported, audit, actual = (read(directory / file) for file in ('export-manifest.json', 'verification.json', 'actual-target.json'))
    assert exported['status'] == audit['status'] == actual['status'] == 'PASS'
    with zipfile.ZipFile(snapshot) as archive:
        stem = 'pressure' if kind == 'mixed' else 'cpu'
        seal = obj(json.loads(archive.read(f'phase-7-{stem}-pilot-plan-lock.json')))
        plan = archive.read(f'pilot-{stem}-plan.md')
        config = archive.read(f'pilot-{stem}.json')
    assert hashlib.sha256(plan).hexdigest() == seal['plan_sha256'], 'Frozen plan bytes changed'
    assert hashlib.sha256(config).hexdigest() == seal['raw_config_sha256'], 'Frozen config bytes changed'
    frozen, document = parse_configuration(config), load_configuration(directory / 'configuration.json')
    assert frozen.canonical_bytes == document.canonical_bytes, 'Frozen policy differs from measured campaign'
    assert hashlib.sha256(document.canonical_bytes).hexdigest() == seal['canonical_config_sha256']
    assert isinstance(document, DirectRunConfiguration) and document.strategy.method == 'static'
    assert exported['session'] == audit['session'] == seal['session']
    baseline = document.execution.controller.baseline.to_dict()
    assert actual['expected'] == baseline
    scales = [number(value) for value in array(seal['scales'])]
    rates = [number(value) for value in array(seal['rates'])]
    assert len(scales) == len(rates) == document.strategy.total_trials
    assert audit['attempts'] == audit['observations'] == len(rates) and audit['failed_trials'] == 0
    operations = [obj(obj(json.loads(line))['event']) for line in (directory / 'operations.jsonl').read_bytes().splitlines()]
    starts = [event for event in operations if event['kind'] == 'cli_session_started']
    assert len(starts) == 1 and starts[0]['schedule'] == scales
    assert not any(event['kind'] in ('rollout_trial_begin', 'resize_trial_begin') for event in operations)
    measured = [event for event in operations if event['kind'] == 'controller_measurement']
    proposals = [obj(obj(json.loads(line))['event']) for line in (directory / 'model.jsonl').read_bytes().splitlines()
        if obj(obj(json.loads(line))['event'])['kind'] == 'direct_proposal']
    assert len(proposals) == len(measured) == len(rates)
    rows: list[dict[str, object]] = []
    cohort: set[tuple[str, str, str]] | None = None
    previous_end = -math.inf
    for index, (rate, scale, event, proposal_event, trial) in enumerate(zip(rates, scales, measured, proposals, array(audit['trials']), strict=True), 1):
        proposal, trial = obj(proposal_event['proposal']), obj(trial)
        stage, = document.execution.traffic.scaled(scale)
        assert stage.profile == ('MIXED' if kind == 'mixed' else 'CPU')
        if kind == 'cpu':
            assert stage.cpu_iterations == seal['cpu_iterations']
            assert stage.allocation_kib == seal['allocation_kib'] == 0
            assert stage.retain_kib == seal['retain_kib'] == 0
        assert stage.start_rps == stage.end_rps == rate
        assert number(obj(proposal['context'])['arrival_rps']) == rate, 'Actual arrival context differs from frozen rate'
        assert obj(proposal['context'])['cpu_iterations'] == stage.cpu_iterations
        assert obj(proposal['context'])['allocation_kib'] == stage.allocation_kib
        assert proposal['configuration'] == trial['configuration'] == baseline
        assert proposal['mode'] == trial['mode'] == trial['route'] == 'baseline'
        assert trial['trial'] == index and trial['keep_candidate'] is True
        report = obj(event['report'])
        metric, warmup, load = obj(report['measurement']), obj(event['warmup']), obj(event['load'])
        raw_relative = Path(str(event['raw_log'])).name
        raw_path = directory / 'requests' / raw_relative
        with raw_path.open(encoding='utf-8') as file:
            header = obj(json.loads(file.readline()))
        assert header['kind'] == 'header' and header['stages'] == [asdict(stage)], 'Raw workload header differs from frozen stage'
        assert header['warmup_s'] == document.execution.traffic.warmup_s
        assert header['options'] == asdict(document.execution.traffic.runner)
        assert number(load['started_at']) > previous_end
        previous_end = number(load['drain_end_at'])
        assert number(load['offered_end_at']) - number(load['started_at']) == stage.duration_s
        assert warmup['scheduled'] == warmup['started'] == warmup['succeeded'] == int(rate * document.execution.traffic.warmup_s)
        assert metric['scheduled'] == metric['started'] == metric['succeeded'] == int(rate * stage.duration_s)
        assert warmup['failed'] == warmup['dropped'] == metric['failed'] == metric['dropped'] == 0
        assert metric['oom_kills'] == metric['restarts'] == 0 and metric['coverage_fraction'] == 1
        for runtime_name in ('runtime_before', 'runtime_after'):
            runtime = obj(event[runtime_name])
            pods = [obj(p) for p in array(runtime['pods'])]
            identities: set[tuple[str, str, str]] = set()
            for pod in pods:
                identity = obj(pod['identity'])
                identities.add((str(identity['uid']), str(identity['container_id']), str(identity['jvm_run_id'])))
                assert pod['initial_heap_bytes'] == document.execution.controller.baseline.xms_mib * 1024**2
                assert pod['maximum_heap_bytes'] == document.execution.controller.baseline.xmx_mib * 1024**2
                resources = {'cpu_request_m': baseline['cpu_request_m'], 'cpu_limit_m': baseline['cpu_limit_m'],
                    'memory_request_bytes': baseline['memory_request_mib'] * 1024**2,
                    'memory_limit_bytes': baseline['memory_limit_mib'] * 1024**2}
                assert pod['desired_resources'] == pod['applied_resources'] == resources
                assert pod['restarts'] == 0
            assert len(identities) == len(pods) == 2
            if cohort is None:
                cohort = identities
            assert identities == cohort, 'Fixed-cohort pilot changed JVM identity'
        policy = document.execution.window
        derived = verify_prometheus(report, policy.step_s, policy.alignment_tolerance_s, policy.max_sample_age_s)
        rows.append({'trial': index, 'arrival_rps': rate, 'warmup_successes': warmup['succeeded'],
            'measured_successes': metric['succeeded'], 'p95_ms': metric['latency_p95_ms'],
            'p99_ms': metric['latency_p99_ms'], **derived,
            'cpu_limit_utilization': derived['cpu_mean_cores'] / (2 * baseline['cpu_limit_m'] / 1000),
            'objective': trial['objective']})
        if kind == 'cpu':
            results = named_pairs(report['results'])
            count_series = array(obj(results['gc_count'])['series'])
            rows[-1]['gc_events_increase'] = sum(number(obj(array(obj(series)['samples'])[0])['value']) for series in count_series)
    request_bytes = 0
    for raw_row in array(exported['files']):
        file = obj(raw_row)
        name = str(file['path'])
        assert digest(directory / name) == file['sha256']
        if name.startswith('requests/'):
            request_bytes += int(number(file['bytes']))
    arrivals = sum(number(row['warmup_successes']) + number(row['measured_successes']) for row in rows)
    return {'status': 'PASS', 'session': seal['session'], 'workload_kind': kind, 'plan_snapshot_sha256': digest(snapshot),
        'canonical_config_sha256': seal['canonical_config_sha256'], 'trials': rows,
        'request_log_bytes': request_bytes, 'total_arrivals': arrivals,
        'request_bytes_per_arrival': request_bytes / arrivals,
        'projection_only_B97_at_800rps_request_bytes': request_bytes / arrivals * 97 * 100 * 800,
        'independent_prometheus_reductions': True, 'fixed_cohort': True,
        'scope': 'One ascending exploratory sweep; rates are confounded with elapsed JVM time. No independent repeats, CI or optimizer advantage claim. Storage projection is request-only, not measured B97 size.'}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    parser.add_argument('--snapshot', type=Path, required=True)
    parser.add_argument('--kind', choices=('mixed', 'cpu'), default='mixed')
    args = parser.parse_args()
    kind: Literal['mixed', 'cpu'] = 'cpu' if args.kind == 'cpu' else 'mixed'
    report = verify(args.directory, args.snapshot, kind)
    rows = [obj(row) for row in array(report['trials'])]
    stem = 'pressure' if kind == 'mixed' else 'cpu'
    with (args.directory / f'{stem}-pilot.csv').open('w', encoding='utf-8', newline='') as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)
    (args.directory / f'{stem}-proof.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8', newline='\n')
    print('PASS frozen rates/constant actual configuration+cohort/independent Prometheus arithmetic;',
        report['total_arrivals'], 'actual arrivals;', report['request_bytes_per_arrival'], 'request bytes/arrival')


if __name__ == '__main__':
    main()
