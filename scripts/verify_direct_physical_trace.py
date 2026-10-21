"""Check successful direct physical windows against recorded actual JVM/resources."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    args = parser.parse_args()
    directory = args.directory
    config = json.loads((directory / 'configuration.json').read_bytes())
    exported = json.loads((directory / 'export-manifest.json').read_bytes())
    audit = json.loads((directory / 'verification.json').read_bytes())
    target = json.loads((directory / 'actual-target.json').read_bytes())
    assert config['schema'] == 2
    assert all(report['status'] == 'PASS' for report in (exported, audit, target))
    method, budget = config['strategy']['method'], config['strategy']['total_trials']
    expected_mode = method if method in ('static', 'random') else 'direct_' + method
    assert audit['attempts'] == audit['observations'] == len(audit['trials']) == budget
    assert audit['failed_trials'] == 0
    assert [trial['mode'] for trial in audit['trials']] == ['baseline'] + [expected_mode] * (budget - 1)
    events = [json.loads(line)['event'] for line in (directory / 'operations.jsonl').read_bytes().splitlines()]
    measured = {event['operation_id']: event for event in events if event['kind'] == 'controller_measurement'}
    ordered = [event for event in events if event['kind'] == 'controller_measurement']
    assert len(measured) == len(ordered) == budget
    rows, windows, logs = [], set(), set()
    for trial, event in zip(audit['trials'], ordered, strict=True):
        candidate = trial['configuration']
        assert trial['predicted_mean'] is trial['predicted_std'] is None
        for runtime in (event['runtime_before'], event['runtime_after']):
            assert len(runtime['pods']) == 2
            for pod in runtime['pods']:
                assert pod['initial_heap_bytes'] == candidate['xms_mib'] * 1024**2
                assert pod['maximum_heap_bytes'] == candidate['xmx_mib'] * 1024**2
                expected = {'cpu_request_m': candidate['cpu_request_m'], 'cpu_limit_m': candidate['cpu_limit_m'],
                    'memory_request_bytes': candidate['memory_request_mib'] * 1024**2,
                    'memory_limit_bytes': candidate['memory_limit_mib'] * 1024**2}
                assert pod['desired_resources'] == pod['applied_resources'] == expected
        measurement = event['report']['measurement']
        window = (measurement['started_at'], measurement['ended_at'])
        assert window not in windows and event['raw_log'] not in logs
        assert not rows or window[0] >= rows[-1]['ended_at']
        windows.add(window)
        logs.add(event['raw_log'])
        assert measurement['oom_kills'] == measurement['restarts'] == 0
        assert measurement['coverage_fraction'] == 1
        assert event['report']['complete_steps'] == event['report']['expected_steps']
        assert measurement['scheduled'] == measurement['started'] == measurement['succeeded']
        assert measurement['failed'] == measurement['dropped'] == 0
        assert event['warmup']['scheduled'] == event['warmup']['started'] == event['warmup']['succeeded']
        assert event['warmup']['failed'] == event['warmup']['dropped'] == 0
        rows.append({'trial': trial['trial'], 'mode': trial['mode'], 'route': trial['route'],
            'keep_candidate': trial['keep_candidate'], **candidate, 'started_at': window[0], 'ended_at': window[1],
            'p95_ms': measurement['latency_p95_ms'], 'p99_ms': measurement['latency_p99_ms'],
            'objective': trial['objective'], 'warmup_successes': event['warmup']['succeeded'],
            'measured_successes': measurement['succeeded'], 'complete_steps': event['report']['complete_steps'],
            'expected_steps': event['report']['expected_steps']})
    for file in exported['files']:
        assert hashlib.sha256((directory / file['path']).read_bytes()).hexdigest() == file['sha256']
    with (directory / 'direct-windows.csv').open('w', encoding='utf-8', newline='') as output:
        writer = csv.DictWriter(output, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    report = {'status': 'PASS', 'session': exported['session'], 'method': method, 'attempts': budget,
        'observations': budget, 'failed_trials': 0, 'distinct_windows': len(windows), 'distinct_raw_logs': len(logs),
        'unique_configurations': len({json.dumps(trial['configuration'], sort_keys=True) for trial in audit['trials']}),
        'actual_candidate_resources_and_heap_verified': True, 'final_configuration': target['expected'],
        'warmup_successes': sum(row['warmup_successes'] for row in rows),
        'measured_successes': sum(row['measured_successes'] for row in rows), 'trials': rows,
        'scope': 'Actual direct functional trace; candidate desired/status resources and JVM heap match each measured window. Complements independent raw/kernel/route audit, not a fair comparative benchmark.'}
    (directory / 'direct-physical-proof.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8', newline='\n')
    print('PASS', method, budget, 'fresh physical windows; actual candidate JVM/resources match; no GP/predictions; original hashes unchanged')


if __name__ == '__main__':
    main()
