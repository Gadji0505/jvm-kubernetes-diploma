"""Frozen CPU2M calibration prefix audit; infrastructure failures block interpretation."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
import zipfile
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for path in ('.tools/python', 'src/optimizer-engine', 'src/load-generator'):
    sys.path.insert(0, str(ROOT / path))

from audit_prometheus_window import array, named_pairs, number, obj, verify as verify_prometheus
from calibration_outcome import classify
from verify_pressure_pilot import digest, read
from jvm_optimizer.configuration import DirectRunConfiguration, load_configuration, parse_configuration
from jvm_optimizer.domain import Measurement


def verify(directory: Path, snapshot: Path, terminal_job: Path) -> dict[str, object]:
    exported, audit, actual = (read(directory / name) for name in
        ('export-manifest.json', 'verification.json', 'actual-target.json'))
    assert exported['status'] == audit['status'] == actual['status'] == 'PASS'
    with zipfile.ZipFile(snapshot) as archive:
        seal = obj(json.loads(archive.read('phase-7-cpu2-pilot-plan-lock.json')))
        plan, config, manifest = (archive.read(name) for name in
            ('pilot-cpu2-plan.md', 'pilot-cpu2.json', 'phase-7-cpu2-pilot-job.json'))
    for raw, key in ((plan, 'plan_sha256'), (config, 'raw_config_sha256'), (manifest, 'manifest_sha256')):
        assert hashlib.sha256(raw).hexdigest() == seal[key], 'Frozen bytes differ from seal'
    assert seal['status'] == 'FROZEN_BEFORE_JOB_CREATION'
    frozen, document = parse_configuration(config), load_configuration(directory / 'configuration.json')
    assert frozen.canonical_bytes == document.canonical_bytes, 'Frozen policy differs'
    assert hashlib.sha256(document.canonical_bytes).hexdigest() == seal['canonical_config_sha256']
    assert isinstance(document, DirectRunConfiguration) and document.strategy.method == 'static'
    assert exported['session'] == audit['session'] == seal['session']
    baseline = document.execution.controller.baseline.to_dict()
    assert actual['expected'] == baseline
    rates, scales = array(seal['rates']), array(seal['scales'])
    assert rates == [200, 400, 800] and scales == [10, 20, 40]
    assert len(rates) == document.strategy.total_trials == 3
    trials = [obj(row) for row in array(audit['trials'])]
    assert len(trials) == audit['attempts'] and 1 <= len(trials) <= len(rates)
    events = [obj(obj(json.loads(line))['event']) for line in
        (directory / 'operations.jsonl').read_bytes().splitlines()]
    starts = [e for e in events if e['kind'] == 'cli_session_started']
    assert len(starts) == 1 and starts[0]['schedule'] == scales
    assert not any(e['kind'] in ('rollout_trial_begin', 'resize_trial_begin') for e in events)
    measured = [e for e in events if e['kind'] == 'controller_measurement']
    proposals = [obj(obj(obj(json.loads(line))['event'])['proposal']) for line in
        (directory / 'model.jsonl').read_bytes().splitlines()
        if obj(obj(json.loads(line))['event'])['kind'] == 'direct_proposal']
    # Unexpected infrastructure/safety outcomes require their own diagnosis and raw
    # partial-window audit, rather than weakening this scientific prefix contract.
    assert len(measured) == len(trials) == len(proposals), 'Missing measurement blocks scientific interpretation'
    rows: list[dict[str, object]] = []
    cohort: set[tuple[str, str, str]] | None = None
    previous_end = float('-inf')
    for index, (trial, event, proposal) in enumerate(zip(trials, measured, proposals, strict=True)):
        stage, = document.execution.traffic.scaled(number(scales[index]))
        rate = number(rates[index])
        assert stage.profile == seal['profile'] == 'CPU'
        assert stage.cpu_iterations == seal['cpu_iterations'] == 2000000
        assert stage.allocation_kib == seal['allocation_kib'] == stage.retain_kib == seal['retain_kib'] == 0
        assert stage.start_rps == stage.end_rps == rate
        assert trial['trial'] == proposal['trial_id'] == index + 1
        assert trial['mode'] == trial['route'] == proposal['mode'] == 'baseline'
        assert trial['configuration'] == proposal['configuration'] == baseline
        context = obj(proposal['context'])
        assert context['arrival_rps'] == rate and context['cpu_iterations'] == stage.cpu_iterations
        assert context['allocation_kib'] == stage.allocation_kib
        report, load, warmup = obj(event['report']), obj(event['load']), obj(event['warmup'])
        metric = obj(report['measurement'])
        assert trial['measurement'] == metric
        failure, revocation = trial['failure'], trial['revocation']
        assert failure is None or isinstance(failure, str)
        assert revocation is None or isinstance(revocation, str)
        outcome = classify(Measurement.from_dict(metric), document.execution.slo,
            failure=failure, revocation=revocation)
        assert outcome.category in ('accepted', 'slo_rejected'), (
            'Unexpected quality/infrastructure/safety outcome blocks scientific interpretation', asdict(outcome))
        accepted = outcome.category == 'accepted'
        assert trial['keep_candidate'] is accepted, 'Independent calibration label disagrees with controller'
        assert accepted or index == len(trials) - 1, 'Continued after first rejected baseline'
        raw_name = Path(str(event['raw_log'])).name
        with (directory / 'requests' / raw_name).open(encoding='utf-8') as file:
            header = obj(json.loads(file.readline()))
        assert header['kind'] == 'header' and header['stages'] == [asdict(stage)], 'Raw workload header differs'
        assert header['warmup_s'] == document.execution.traffic.warmup_s
        assert header['options'] == asdict(document.execution.traffic.runner)
        assert number(load['started_at']) > previous_end
        previous_end = number(load['drain_end_at'])
        assert number(load['offered_end_at']) - number(load['started_at']) == stage.duration_s
        assert warmup['scheduled'] == int(rate * document.execution.traffic.warmup_s)
        assert metric['scheduled'] == int(rate * stage.duration_s)
        for runtime_name in ('runtime_before', 'runtime_after'):
            pods = [obj(p) for p in array(obj(event[runtime_name])['pods'])]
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
            assert identities == cohort, 'Fixed JVM cohort changed'
        policy = document.execution.window
        derived = verify_prometheus(report, policy.step_s, policy.alignment_tolerance_s, policy.max_sample_age_s)
        results = named_pairs(report['results'])
        gc_increase = sum(number(obj(array(obj(series)['samples'])[0])['value'])
            for series in array(obj(results['gc_count'])['series']))
        rows.append({'trial': index + 1, 'arrival_rps': rate, 'category': outcome.category,
            'reasons': ';'.join(outcome.reasons), 'warmup_scheduled': warmup['scheduled'],
            'warmup_successes': warmup['succeeded'], 'scheduled': metric['scheduled'],
            'started': metric['started'], 'succeeded': metric['succeeded'], 'failed': metric['failed'],
            'dropped': metric['dropped'], 'p95_ms': metric['latency_p95_ms'], 'p99_ms': metric['latency_p99_ms'],
            'coverage': metric['coverage_fraction'], **derived, 'gc_events_increase': gc_increase,
            'cpu_limit_utilization': derived['cpu_mean_cores'] / (2 * baseline['cpu_limit_m'] / 1000),
            'objective': trial['objective']})
    all_accepted = all(row['category'] == 'accepted' for row in rows)
    if all_accepted:
        assert len(rows) == len(rates), 'Accepted but incomplete schedule'
    assert audit['observations'] == len(rows) and audit['failed_trials'] == 0
    job = read(terminal_job)
    metadata, status = obj(job['metadata']), obj(job['status'])
    assert metadata['name'] == seal['job_name']
    start = read(ROOT / 'docs/evidence/phase-7-cpu2-pilot-start.json')
    assert metadata['uid'] == obj(start['metadata'])['uid'], 'Terminal Job UID differs from creation receipt'
    assert datetime.fromisoformat(str(seal['at'])) < datetime.fromisoformat(str(metadata['creationTimestamp']))
    assert obj(metadata['labels'])['jvm-opt/session'] == seal['session']
    sealed_job, = [obj(item) for item in array(obj(json.loads(manifest))['items']) if obj(item)['kind'] == 'Job']
    assert obj(job['spec'])['template'] is not None
    # Admission adds defaults and controller selectors; compare the actual execution
    # fields that select image, policy, command, budget and session explicitly.
    actual_spec = obj(obj(obj(job['spec'])['template'])['spec'])
    frozen_spec = obj(obj(obj(sealed_job['spec'])['template'])['spec'])
    actual_container, = [obj(c) for c in array(actual_spec['containers'])]
    frozen_container, = [obj(c) for c in array(frozen_spec['containers'])]
    for key in ('image', 'args', 'resources', 'volumeMounts', 'securityContext'):
        assert actual_container[key] == frozen_container[key], f'Execution field changed: {key}'
    assert actual_spec['serviceAccountName'] == frozen_spec['serviceAccountName']
    terminal = [obj(c)['type'] for c in array(status['conditions']) if obj(c)['status'] == 'True']
    assert ('Complete' if all_accepted else 'Failed') in terminal
    ends = [e for e in events if e['kind'] in ('cli_session_finished', 'cli_session_error')]
    assert len(ends) == 1
    assert ends[0]['kind'] == ('cli_session_finished' if all_accepted else 'cli_session_error')
    if not all_accepted:
        assert ends[0]['error_type'] == 'BaselineRejected'
    request_bytes = 0
    for value in array(exported['files']):
        row = obj(value)
        assert digest(directory / str(row['path'])) == row['sha256']
        if str(row['path']).startswith('requests/'):
            request_bytes += int(number(row['bytes']))
    arrivals = sum(number(r['warmup_scheduled']) + number(r['scheduled']) for r in rows)
    return {'status': 'PASS', 'session': seal['session'], 'job_uid': metadata['uid'],
        'job_outcome': 'Complete' if all_accepted else 'Failed', 'all_calibrations_accepted': all_accepted,
        'plan_snapshot_sha256': digest(snapshot), 'canonical_config_sha256': seal['canonical_config_sha256'],
        'actual_attempts': len(rows), 'trials': rows, 'request_log_bytes': request_bytes,
        'total_scheduled_arrivals': arrivals, 'request_bytes_per_arrival': request_bytes / arrivals,
        'independent_prometheus_reductions': True, 'fixed_cohort': True,
        'scope': 'One ascending exploratory CPU2M calibration; first SLO rejection stops. No independent repeats, CI or optimizer advantage.'}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    parser.add_argument('--snapshot', type=Path, required=True)
    parser.add_argument('--terminal-job', type=Path, required=True)
    args = parser.parse_args()
    report = verify(args.directory, args.snapshot, args.terminal_job)
    rows = [obj(row) for row in array(report['trials'])]
    with (args.directory / 'cpu2-pilot.csv').open('w', encoding='utf-8', newline='') as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)
    (args.directory / 'cpu2-proof.json').write_text(json.dumps(report, indent=2, allow_nan=False) + '\n',
        encoding='utf-8', newline='\n')
    print('PASS CPU2M frozen prefix/outcomes/Prometheus arithmetic;', report['actual_attempts'], 'attempts;', report['job_outcome'])


if __name__ == '__main__':
    main()
