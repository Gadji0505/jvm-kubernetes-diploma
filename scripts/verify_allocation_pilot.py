"""Single-session allocation audit with frozen policy and predecessor stop gates."""
from __future__ import annotations

import argparse
import hashlib
import json
import zipfile
from datetime import datetime
from pathlib import Path

from verify_calibration_window import ROOT, verify as verify_window
from verify_pressure_pilot import read, digest
from audit_prometheus_window import array, obj
from jvm_optimizer.configuration import DirectRunConfiguration, load_configuration, parse_configuration


def frozen(snapshot: Path, index: int) -> tuple[DirectRunConfiguration, dict[str, object], dict[str, object]]:
    assert index in (1, 2, 3)
    with zipfile.ZipFile(snapshot) as archive:
        seal = obj(json.loads(archive.read('phase-7-allocation-plan-lock.json')))
        assert seal['status'] == 'FROZEN_BEFORE_ANY_ALLOCATION_JOB'
        assert hashlib.sha256(archive.read('pilot-allocation-plan.md')).hexdigest() == seal['plan_sha256']
        row = obj(array(seal['sessions'])[index - 1])
        config = archive.read(f'pilot-allocation-{index}.json')
        manifest = archive.read(f'phase-7-allocation-{index}-job.json')
    assert hashlib.sha256(config).hexdigest() == row['raw_config_sha256']
    assert hashlib.sha256(manifest).hexdigest() == row['manifest_sha256']
    document = parse_configuration(config)
    assert isinstance(document, DirectRunConfiguration)
    assert hashlib.sha256(document.canonical_bytes).hexdigest() == row['canonical_config_sha256']
    assert document.strategy.method == 'static' and document.strategy.total_trials == 1
    stage, = document.execution.traffic.stages
    assert stage.profile == 'ALLOCATION' and stage.cpu_iterations == stage.retain_kib == 0
    assert stage.allocation_kib == row['allocation_kib'] == (1024, 4096, 16384)[index - 1]
    assert stage.start_rps == stage.end_rps == 200
    return document, seal, row


def verify(directory: Path, snapshot: Path, index: int) -> dict[str, object]:
    document, seal, row = frozen(snapshot, index)
    assert load_configuration(directory / 'configuration.json').canonical_bytes == document.canonical_bytes
    export, audit, actual = (read(directory / p) for p in ('export-manifest.json', 'verification.json', 'actual-target.json'))
    assert export['status'] == audit['status'] == actual['status'] == 'PASS'
    assert export['session'] == audit['session'] == row['session']
    assert actual['expected'] == document.execution.controller.baseline.to_dict()
    assert audit['attempts'] == audit['observations'] == 1 and audit['failed_trials'] == 0
    trial, = [obj(t) for t in array(audit['trials'])]
    assert trial['trial'] == 1
    events = [obj(obj(json.loads(line))['event']) for line in (directory / 'operations.jsonl').read_bytes().splitlines()]
    start, = [e for e in events if e['kind'] == 'cli_session_started']
    assert start['schedule'] == seal['schedule'] == [1.0]
    assert not any(e['kind'] in ('rollout_trial_begin', 'resize_trial_begin') for e in events)
    event, = [e for e in events if e['kind'] == 'controller_measurement']
    proposal, = [obj(obj(obj(json.loads(line))['event'])['proposal']) for line in
        (directory / 'model.jsonl').read_bytes().splitlines() if obj(obj(json.loads(line))['event'])['kind'] == 'direct_proposal']
    context = obj(proposal['context'])
    assert proposal['configuration'] == trial['configuration'] and proposal['mode'] == 'baseline'
    assert context['arrival_rps'] == 200 and context['allocation_kib'] == row['allocation_kib'] and context['cpu_iterations'] == 0
    window = verify_window(directory, document, event, trial, 1.0)
    accepted = obj(window['outcome'])['category'] == 'accepted'
    end, = [e for e in events if e['kind'] in ('cli_session_error', 'cli_session_finished')]
    assert end['kind'] == ('cli_session_finished' if accepted else 'cli_session_error')
    if not accepted:
        assert end['error_type'] == 'BaselineRejected'
    prefix = ROOT / f'docs/evidence/phase-7-allocation-{index}'
    created, terminal = read(Path(str(prefix) + '-start.json')), read(Path(str(prefix) + '-terminal.json'))
    metadata, status = obj(terminal['metadata']), obj(terminal['status'])
    assert metadata['name'] == row['job_name'] and metadata['uid'] == obj(created['metadata'])['uid']
    assert obj(metadata['labels'])['jvm-opt/session'] == row['session']
    assert datetime.fromisoformat(str(seal['at'])) < datetime.fromisoformat(str(metadata['creationTimestamp']))
    assert any(obj(c)['type'] == ('Complete' if accepted else 'Failed') and obj(c)['status'] == 'True'
        for c in array(status['conditions']))
    predecessor: dict[str, object] | None = None
    if index > 1:
        predecessor = verify(directory.parent / f'phase-7-allocation-{index - 1}', snapshot, index - 1)
        assert predecessor['accepted'] is True, 'Ran after first rejected calibration'
        assert obj(predecessor['window'])['cohort'] == window['cohort'], 'Cross-session JVM cohort changed'
        assert datetime.fromisoformat(str(predecessor['terminal_at'])) < datetime.fromisoformat(str(metadata['creationTimestamp']))
    for value in array(export['files']):
        file = obj(value)
        assert digest(directory / str(file['path'])) == file['sha256']
    conditions = [obj(c) for c in array(status['conditions']) if obj(c)['type'] in ('Complete', 'Failed') and obj(c)['status'] == 'True']
    condition, = conditions
    return {'status': 'PASS', 'session': row['session'], 'index': index, 'accepted': accepted,
        'window': window, 'job_uid': metadata['uid'], 'terminal_at': condition['lastTransitionTime'],
        'snapshot_sha256': digest(snapshot), 'predecessor_checked': predecessor is not None,
        'scope': 'One measured calibration and predecessor stop/cohort gates; no independent repeats or optimizer comparison'}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    parser.add_argument('--index', type=int, choices=(1, 2, 3), required=True)
    parser.add_argument('--snapshot', type=Path, required=True)
    args = parser.parse_args()
    report = verify(args.directory, args.snapshot, args.index)
    (args.directory / 'allocation-proof.json').write_text(json.dumps(report, indent=2, allow_nan=False) + '\n', encoding='utf-8', newline='\n')
    print('PASS allocation window/frozen context/outcome/precedessor gate;', report['session'], 'accepted=', report['accepted'])


if __name__ == '__main__':
    main()
