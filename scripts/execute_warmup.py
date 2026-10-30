"""Sealed, resumable one-slot warmup executor. Never retries an uncertain create."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import time
import zipfile
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

from warmup_job_control import ROOT, Slot, slot, reconcile, verify_config_map
from warmup_execution_ledger import ExecutionLedger
from warmup_initialization import check_lag, exact_file, initialize, read, run_helper
from verify_calibration_window import verify as verify_window
from audit_prometheus_window import array, obj
from export_optimizer_session import kubectl
from jvm_optimizer.journal import Journal, canonical
from jvm_optimizer.runtime import EngineRuntime
from jvm_optimizer.configuration import load_configuration

RUNTIME = ROOT / 'docs/evidence/phase-7-direct-runner-image-check.json'
PROVENANCE = ROOT / 'docs/evidence/phase-7-direct-runner-import.json'


def digest(path: Path) -> str:
    result = hashlib.sha256()
    with path.open('rb') as file:
        while chunk := file.read(1024**2):
            result.update(chunk)
    return result.hexdigest()


def seal_document(bundle: Path) -> dict[str, object]:
    prepared = slot(bundle, 1)
    runtime = obj(json.loads(canonical(asdict(EngineRuntime.discover()))))
    assert runtime['source_sha256'] == obj(read(RUNTIME)['runtime'])['source_sha256']
    assert runtime['numpy'] == '2.3.5' and runtime['blas_num_threads'] == '1'
    code = sorted({*ROOT.joinpath('scripts').glob('*.py'),
        *ROOT.joinpath('src/optimizer-engine').rglob('*.py'), *ROOT.joinpath('src/load-generator').rglob('*.py')})
    inputs = [ROOT / 'docs/warmup-repeat-protocol.md', RUNTIME, PROVENANCE,
        ROOT / 'docs/evidence/phase-6-oom-target-import.json', ROOT / 'infra/optimizer/pilot-allocation-1.json']
    with zipfile.ZipFile(bundle) as archive:
        assert archive.read('protocol.md') == inputs[0].read_bytes()
    return {'schema': 1, 'status': 'FROZEN_BEFORE_ANY_WARMUP_JOB',
        'at': datetime.now(timezone.utc).isoformat(), 'archive_sha256': prepared.archive_sha256,
        'files_sha256': {p.relative_to(ROOT).as_posix(): digest(p) for p in [*code, *inputs]},
        'host_runtime': runtime, 'runner_runtime': read(RUNTIME)['runtime']}


def validate_seal(bundle: Path, seal: Path) -> dict[str, str]:
    document = read(seal)
    assert document['schema'] == 1 and document['status'] == 'FROZEN_BEFORE_ANY_WARMUP_JOB'
    assert document['archive_sha256'] == digest(bundle)
    assert set(obj(document['files_sha256'])) == set(obj(seal_document(bundle)['files_sha256'])), 'Seal omits required dependencies'
    for relative, expected in obj(document['files_sha256']).items():
        path = (ROOT / relative).resolve()
        assert path.is_relative_to(ROOT) and digest(path) == expected, 'Sealed dependency changed: ' + relative
    assert canonical(document['host_runtime']) == canonical(asdict(EngineRuntime.discover()))
    assert document['runner_runtime'] == read(RUNTIME)['runtime']
    return {'archive_sha256': digest(bundle), 'protocol_sha256': digest(ROOT / 'docs/warmup-repeat-protocol.md'),
        'controller_sha256': digest(Path(__file__)), 'runtime_sha256': digest(RUNTIME),
        'execution_seal_sha256': digest(seal)}


def get(kind: str, name: str) -> dict[str, object] | None:
    raw = kubectl('get', kind, name, '--ignore-not-found=true', '-o', 'json')
    return obj(json.loads(raw)) if raw.strip() else None


def space(directory: Path) -> None:
    host = shutil.disk_usage(ROOT).free
    result = subprocess.run(['docker', 'exec', 'jvm-opt-worker', 'df', '-B1', '/var/local-path-provisioner'],
        capture_output=True, text=True, encoding='utf-8', timeout=25,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
    if result.returncode:
        raise RuntimeError('Cannot verify guest PV headroom')
    guest = int(result.stdout.splitlines()[-1].split()[3])
    exact_file(directory / f'space-{time.time_ns()}.json', canonical({'at': time.time(),
        'host_free_bytes': host, 'guest_available_bytes': guest, 'minimum_bytes': 2 * 1024**3}) + b'\n')
    if min(host, guest) < 2 * 1024**3:
        raise ValueError('Whole-series host/PV headroom gate failed')


def objects(prepared: Slot, directory: Path, ledger: ExecutionLedger) -> None:
    """Every mutation is preceded by a fsynced attempt; receipts are single JSON."""
    state = ledger.current
    assert state is not None
    cm_name = str(obj(prepared.config_map['metadata'])['name'])
    job_name = str(obj(prepared.job['metadata'])['name'])
    if state.phase == 'initialization_ready':
        check_lag(state.initialized_at, time.time())
        if get('configmap', cm_name) is not None or get('job', job_name) is not None:
            raise ValueError('Unowned objects already exist before durable intent')
        ledger.record('config_map_intent', {'manifest_sha256': hashlib.sha256(canonical(prepared.config_map)).hexdigest()})
    state = ledger.current
    assert state is not None
    if state.phase == 'config_map_intent':
        check_lag(state.initialized_at, time.time())
        ledger.record('config_map_attempt', {})
        actual = obj(json.loads(kubectl('create', '-f', '-', '-o', 'json', body=prepared.config_map)))
        uid = verify_config_map(prepared.config_map, actual)
        exact_file(directory / 'config-map-created.json', canonical(actual) + b'\n')
        ledger.record('config_map_receipt', {'uid': uid})
    state = ledger.current
    assert state is not None
    if state.phase == 'config_map_attempt':
        actual = get('configmap', cm_name)
        if actual is None:
            raise ValueError('Uncertain ConfigMap create; no automatic second attempt')
        uid = verify_config_map(prepared.config_map, actual)
        exact_file(directory / 'config-map-reconciled.json', canonical(actual) + b'\n')
        ledger.record('config_map_receipt', {'uid': uid})
    state = ledger.current
    assert state is not None
    actual_cm = get('configmap', cm_name)
    if actual_cm is None:
        raise ValueError('Bound ConfigMap disappeared')
    verify_config_map(prepared.config_map, actual_cm, state.config_map_uid)
    if state.phase == 'config_map_receipt':
        check_lag(state.initialized_at, time.time())
        if get('job', job_name) is not None:
            raise ValueError('Existing Job predates its intent')
        ledger.record('job_intent', {'manifest_sha256': hashlib.sha256(canonical(prepared.job)).hexdigest()})
    state = ledger.current
    assert state is not None
    if state.phase == 'job_intent':
        check_lag(state.initialized_at, time.time())
        ledger.record('job_attempt', {})
        actual = obj(json.loads(kubectl('create', '-f', '-', '-o', 'json', body=prepared.job)))
        receipt = reconcile(prepared.job, actual, recorded_uid=None, create_intent=True, create_attempted=True)
        exact_file(directory / 'job-created.json', canonical(actual) + b'\n')
        ledger.record('job_receipt', {'uid': receipt.uid})
    state = ledger.current
    assert state is not None
    if state.phase == 'job_attempt':
        actual = get('job', job_name)
        receipt = reconcile(prepared.job, actual, recorded_uid=None, create_intent=True, create_attempted=True)
        assert actual is not None
        exact_file(directory / 'job-reconciled.json', canonical(actual) + b'\n')
        ledger.record('job_receipt', {'uid': receipt.uid})


def observe(prepared: Slot, directory: Path, ledger: ExecutionLedger, seconds: int) -> bool:
    deadline = time.monotonic() + seconds
    state = ledger.current
    assert state is not None and state.phase == 'job_receipt'
    while True:
        actual = get('job', str(obj(prepared.job['metadata'])['name']))
        observed = reconcile(prepared.job, actual, recorded_uid=state.job_uid, create_intent=True, create_attempted=True)
        print(json.dumps({'ordinal': state.ordinal, 'uid': observed.uid, 'action': observed.action,
            'outcome': observed.outcome, 'at': time.time()}), flush=True)
        if observed.action == 'terminal':
            receipt = directory / 'job-terminal.json'
            if receipt.exists():
                cached = reconcile(prepared.job, read(receipt), recorded_uid=state.job_uid,
                    create_intent=True, create_attempted=True)
                assert cached.outcome == observed.outcome
            else:
                exact_file(receipt, canonical(actual) + b'\n')
            ledger.record('job_terminal', {'outcome': observed.outcome,
                'evidence_sha256': digest(directory / 'job-terminal.json')})
            return True
        if time.monotonic() >= deadline:
            return False  # Job remains live; next call resumes the same recorded UID.
        time.sleep(15)


def audit(prepared: Slot, directory: Path, ledger: ExecutionLedger) -> dict[str, object]:
    state = ledger.current
    assert state is not None and state.phase == 'job_terminal'
    session = str(obj(obj(prepared.job['metadata'])['labels'])['jvm-opt/session'])
    job_name = str(obj(prepared.job['metadata'])['name'])
    pods = obj(json.loads(kubectl('get', 'pods', '-l', 'job-name=' + job_name, '-o', 'json')))
    pod, = [obj(p) for p in array(pods['items'])]
    assert any(obj(owner).get('controller') is True and obj(owner)['uid'] == state.job_uid
        for owner in array(obj(pod['metadata'])['ownerReferences']))
    status, = [obj(s) for s in array(obj(pod['status'])['containerStatuses'])]
    assert status['restartCount'] == 0
    terminated = obj(obj(status['state'])['terminated'])
    if not (directory / 'job-pods.json').exists():
        exact_file(directory / 'job-pods.json', canonical(pods) + b'\n')
    cached_pod, = [obj(p) for p in array(read(directory / 'job-pods.json')['items'])]
    assert obj(cached_pod['metadata'])['uid'] == obj(pod['metadata'])['uid']
    if not (directory / 'job-logs.txt').exists():
        exact_file(directory / 'job-logs.txt', kubectl('logs', 'job/' + job_name).encode('utf-8'))
    export = directory / 'session'
    if not export.exists():
        run_helper('export_optimizer_stream.py', ['--session', session, '--output', str(export),
            '--provenance', str(PROVENANCE)], directory / 'export.log')
    run_helper('verify_online_session.py', [str(export), '--attempts', '1', '--require-modes', 'baseline',
        '--runtime-evidence', str(RUNTIME)], directory / f'raw-audit-{time.time_ns()}.log')
    run_helper('verify_online_target_state.py', [str(export)], directory / f'actual-target-{time.time_ns()}.log')
    exported, verified, actual = (read(export / name) for name in ('export-manifest.json', 'verification.json', 'actual-target.json'))
    assert exported['status'] == verified['status'] == actual['status'] == 'PASS'
    assert exported['session'] == verified['session'] == session
    assert verified['attempts'] == verified['observations'] == 1 and verified['failed_trials'] == 0
    assert actual['expected'] == prepared.configuration.execution.controller.baseline.to_dict()
    assert load_configuration(export / 'configuration.json').canonical_bytes == prepared.configuration.canonical_bytes
    for file in (obj(f) for f in array(exported['files'])):
        path = (export / str(file['path'])).resolve()
        assert path.is_relative_to(export.resolve()) and digest(path) == file['sha256']
    events = [obj(obj(json.loads(line))['event']) for line in (export / 'operations.jsonl').read_bytes().splitlines()]
    event, = [e for e in events if e['kind'] == 'controller_measurement']
    start, = [e for e in events if e['kind'] == 'cli_session_started']
    assert start['schedule'] == [1.0]
    trial, = [obj(t) for t in array(verified['trials'])]
    window = verify_window(export, prepared.configuration, event, trial, 1.0)
    init = read(directory / 'initialization' / 'initialization-proof.json')
    initialization = obj(init['initialization'])
    for name, expected_hash in obj(init['files_sha256']).items():
        assert Path(name).name == name and digest(directory / 'initialization' / name) == expected_hash
    ready, = [e for e in ledger.journal.events if e['kind'] == 'initialization_ready' and e['ordinal'] == state.ordinal]
    assert obj(ready['payload'])['report_sha256'] == digest(directory / 'initialization' / 'initialization-proof.json')
    expected_cohort = [tuple(str(v) for v in array(c)) for c in array(initialization['cohort'])]
    assert window['cohort'] == expected_cohort
    final_cohort = sorted((str(p['uid']), str(p['container_id']), str(obj(p['configuration'])['jvmRunId']))
        for p in (obj(value) for value in array(actual['pods'])))
    assert final_cohort == expected_cohort, 'Actual final cohort differs from initialized run'
    lag = check_lag(initialization['completed_at'], obj(event['warmup'])['started_at'])
    metric = obj(window['metrics'])
    assert metric['oom_kills'] == metric['restarts'] == 0
    end, = [e for e in events if e['kind'] in ('cli_session_finished', 'cli_session_error')]
    accepted = obj(window['outcome'])['category'] == 'accepted'
    assert terminated['exitCode'] == (0 if accepted else 3)
    assert end['kind'] == ('cli_session_finished' if accepted else 'cli_session_error')
    assert state.terminal_outcome == ('Complete' if accepted else 'Failed')
    if not accepted:
        assert end['error_type'] == 'BaselineRejected'
    proof: dict[str, object] = {'status': 'PASS', 'ordinal': prepared.ordinal, 'session': session,
        'window': window, 'actual_initialization_lag_s': lag,
        'initialization_proof_sha256': digest(directory / 'initialization' / 'initialization-proof.json'),
        'archive_sha256': prepared.archive_sha256,
        'files_sha256': {name: digest(directory / name) for name in ('job-terminal.json', 'job-pods.json',
            'job-logs.txt', 'session/export-manifest.json', 'session/verification.json', 'session/actual-target.json')},
        'scope': 'One fresh deployment run; no CI or algorithm comparison'}
    exact_file(directory / 'audit.json', canonical(proof) + b'\n')
    ledger.record('slot_audited', {'proof_sha256': digest(directory / 'audit.json'), 'safe_to_continue': True})
    return proof


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('seal', 'run', 'reconcile'))
    parser.add_argument('--bundle', type=Path, required=True)
    parser.add_argument('--seal', type=Path, required=True)
    parser.add_argument('--state-dir', type=Path)
    parser.add_argument('--observe-seconds', type=int, default=300)
    args = parser.parse_args()
    if not args.seal.resolve().is_relative_to(ROOT):
        raise ValueError('Execution seal must stay inside workspace')
    if args.mode == 'seal':
        if args.seal.exists():
            raise FileExistsError('Execution seal already exists')
        jobs = array(obj(json.loads(kubectl('get', 'jobs', '-l', 'app.kubernetes.io/name=jvm-optimizer', '-o', 'json')))['items'])
        assert not any(str(obj(obj(j)['metadata'])['name']).startswith('jvm-opt-warmup-7-') for j in jobs)
        document = seal_document(args.bundle)
        with args.seal.open('xb') as file:
            file.write(canonical(document) + b'\n')
            file.flush()
            os.fsync(file.fileno())
        print('PASS frozen before any warmup Job; no experiment created')
        return
    if args.state_dir is None or not args.state_dir.resolve().is_relative_to(ROOT) or args.observe_seconds < 1:
        raise ValueError('Workspace state directory and positive observation bound required')
    binding = validate_seal(args.bundle, args.seal)
    with zipfile.ZipFile(args.bundle) as archive:
        from prepare_warmup_plan import read_schedule
        sessions = tuple(run.session for run in read_schedule(archive.read('schedule.json')))
    args.state_dir.mkdir(parents=True, exist_ok=True)
    with Journal(args.state_dir / 'execution.jsonl') as journal:
        ledger = ExecutionLedger(journal, binding, sessions)
        state = ledger.current
        if args.mode == 'reconcile':
            if state is None or state.fault is None or state.phase not in ('config_map_attempt', 'job_attempt', 'job_receipt'):
                raise ValueError('Only an uncertain object/observation fault can be reconciled here; initializer recovery is explicit')
            prepared = slot(args.bundle, state.ordinal)
            cm = get('configmap', str(obj(prepared.config_map['metadata'])['name']))
            if cm is None:
                raise ValueError('No live ConfigMap; uncertain creation cannot be repeated')
            verify_config_map(prepared.config_map, cm, state.config_map_uid)
            job = get('job', str(obj(prepared.job['metadata'])['name']))
            if state.phase != 'config_map_attempt':
                reconcile(prepared.job, job, recorded_uid=state.job_uid, create_intent=True, create_attempted=True)
            proof = args.state_dir / f'reconciliation-{time.time_ns()}.json'
            exact_file(proof, canonical({'ordinal': state.ordinal, 'archive_sha256': prepared.archive_sha256,
                'config_map': cm, 'job': job, 'at': time.time()}) + b'\n')
            ledger.record('execution_remediated', {'reason': 'Actual object identities and sealed specs verified read-only',
                'proof_sha256': digest(proof)})
            print('PASS identity reconciliation; no API write; invoke run to resume existing lifecycle')
            return
        if state is None or state.phase == 'slot_audited':
            ordinal = len(ledger.states) + 1
            if ordinal > 30:
                print('All30slots audited; complete research goal still requires analysis and comparisons')
                return
            ledger.record('initialization_requested', {'session': sessions[ordinal - 1]})
        state = ledger.current
        assert state is not None
        prepared = slot(args.bundle, state.ordinal)
        directory = args.state_dir / f'{state.ordinal:02d}'
        directory.mkdir(exist_ok=True)
        if state.fault:
            raise ValueError('Retained execution fault requires explicit evidenced remediation')
        try:
            if state.phase == 'initialization_requested':
                space(directory)
                initialize(prepared, directory / 'initialization', ledger)
            state = ledger.current
            assert state is not None
            if state.phase not in ('job_receipt', 'job_terminal', 'slot_audited'):
                objects(prepared, directory, ledger)
            state = ledger.current
            assert state is not None
            if state.phase == 'job_receipt' and not observe(prepared, directory, ledger, args.observe_seconds):
                print('Still live; resume same executor and UID; no new experiment')
                return
            state = ledger.current
            assert state is not None
            if state.phase == 'job_terminal':
                audit(prepared, directory, ledger)
            print('PASS slot', state.ordinal, 'audited; invoke run again for the next serialized slot')
        except BaseException as error:
            if isinstance(error, (KeyboardInterrupt, SystemExit)):
                raise
            ledger.record('execution_fault', {'reason': type(error).__name__ + ': ' + str(error)})
            raise


if __name__ == '__main__':
    main()
