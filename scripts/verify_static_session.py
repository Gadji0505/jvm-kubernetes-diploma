"""Prove fresh physical static windows and unchanged JVM/configuration identities."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
from pathlib import Path, PurePosixPath


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    parser.add_argument('--preflight', required=True, type=Path)
    args = parser.parse_args()
    directory = args.directory
    manifest = json.loads((directory / 'export-manifest.json').read_bytes())
    config = json.loads((directory / 'configuration.json').read_bytes())
    audit = json.loads((directory / 'verification.json').read_bytes())
    target = json.loads((directory / 'actual-target.json').read_bytes())
    preflight = json.loads(args.preflight.read_bytes())
    assert all(value['status'] == 'PASS' for value in (manifest, audit, target, preflight))
    assert config['schema'] == 2 and config['strategy']['method'] == 'static'
    baseline = config['execution']['controller']['baseline']
    assert baseline == preflight['baseline'] == target['expected']
    budget = config['strategy']['total_trials']
    assert audit['attempts'] == audit['observations'] == len(audit['trials']) == budget
    assert audit['failed_trials'] == 0
    assert [row['mode'] for row in audit['trials']] == ['baseline'] + ['static'] * (budget - 1)
    operations = [json.loads(line)['event'] for line in (directory / 'operations.jsonl').read_bytes().splitlines()]
    measurements = [event for event in operations if event['kind'] == 'controller_measurement']
    assert len(measurements) == budget
    identities = {(pod['pod'], pod['uid'], pod['container_id'], pod['configuration']['jvmRunId']) for pod in preflight['pods']}
    assert identities == {(pod['pod'], pod['uid'], pod['container_id'], pod['configuration']['jvmRunId']) for pod in target['pods']}
    rows, windows, files = [], set(), set()
    for trial, event in zip(audit['trials'], measurements, strict=True):
        assert trial['configuration'] == baseline
        assert trial['predicted_mean'] is trial['predicted_std'] is None
        for runtime in (event['runtime_before'], event['runtime_after']):
            assert identities == {(pod['identity']['name'], pod['identity']['uid'], pod['identity']['container_id'],
                pod['identity']['jvm_run_id']) for pod in runtime['pods']}
        measurement = event['report']['measurement']
        window = (measurement['started_at'], measurement['ended_at'])
        assert window not in windows and window[1] > window[0]
        assert not rows or window[0] >= rows[-1]['ended_at']
        windows.add(window)
        assert measurement['oom_kills'] == measurement['restarts'] == 0
        assert measurement['coverage_fraction'] == 1
        assert event['report']['complete_steps'] == event['report']['expected_steps']
        relative = PurePosixPath(event['raw_log']).relative_to('/data/' + manifest['session'])
        assert str(relative) not in files
        files.add(str(relative))
        raw = [json.loads(line) for line in (directory / str(relative)).read_bytes().splitlines()]
        assert raw[0]['stages'] == config['execution']['traffic']['stages']
        assert raw[0]['options'] == config['execution']['traffic']['runner']
        assert raw[0]['warmup_s'] == config['execution']['traffic']['warmup_s'] == 40
        for phase, expected in (('warmup', 800), ('measure', 1200)):
            samples = [row for row in raw if row['kind'] == 'request' and row['phase'] == phase]
            assert len(samples) == expected and all(row['outcome'] == 'success' for row in samples)
            assert all(row['started_at'] is not None for row in samples)
        rows.append({'trial': trial['trial'], 'mode': trial['mode'], 'route': trial['route'],
            'keep_candidate': trial['keep_candidate'], 'started_at': window[0], 'ended_at': window[1],
            'p95_ms': measurement['latency_p95_ms'], 'p99_ms': measurement['latency_p99_ms'],
            'objective': trial['objective'], 'warmup_successes': 800, 'measured_successes': 1200,
            'complete_steps': event['report']['complete_steps'], 'expected_steps': event['report']['expected_steps']})
    for value in manifest['files']:
        assert hashlib.sha256((directory / value['path']).read_bytes()).hexdigest() == value['sha256']
    with (directory / 'static-windows.csv').open('w', encoding='utf-8', newline='') as output:
        writer = csv.DictWriter(output, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    report = {'status': 'PASS', 'session': manifest['session'], 'attempts': budget, 'observations': budget,
        'failed_trials': 0, 'configuration': baseline, 'unique_configurations': 1, 'distinct_windows': len(windows),
        'distinct_request_logs': len(files), 'warmup_successes': sum(row['warmup_successes'] for row in rows),
        'measured_successes': sum(row['measured_successes'] for row in rows), 'jvm_cohort_unchanged': True,
        'p95_min_ms': min(row['p95_ms'] for row in rows), 'p95_max_ms': max(row['p95_ms'] for row in rows),
        'trials': rows, 'scope': 'Actual static functional trace: fresh full windows, unchanged resources/JVM cohort; descriptive variation only, not independent seeds or algorithm superiority'}
    (directory / 'static-proof.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8', newline='\n')
    print('PASS', budget, 'fresh physical static windows; one configuration/JVM cohort, raw headers/counts/success verified, no GP/predictions')


if __name__ == '__main__':
    main()
