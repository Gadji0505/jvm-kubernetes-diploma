"""Production operator initialization adapter; does not create traffic or Jobs."""
from __future__ import annotations

import json
import hashlib
import os
import subprocess
import sys
import time
from pathlib import Path

from warmup_job_control import ROOT, Slot
from warmup_execution_ledger import ExecutionLedger, sha, stamp, text
from audit_prometheus_window import array, obj
from jvm_optimizer.configuration import DirectRunConfiguration, parse_configuration
from jvm_optimizer.journal import Journal, canonical


def read(path: Path) -> dict[str, object]:
    return obj(json.loads(path.read_bytes()))


def exact_file(path: Path, content: bytes) -> None:
    if path.exists():
        if path.read_bytes() != content:
            raise ValueError('Existing initialization artifact differs: ' + path.name)
    else:
        with path.open('xb') as file:
            file.write(content)
            file.flush()
            os.fsync(file.fileno())


def run_helper(script: str, arguments: list[str], log: Path) -> None:
    environment = dict(os.environ, PYTHONUTF8='1', OPENBLAS_NUM_THREADS='1',
        PYTHONPATH=os.pathsep.join(str(ROOT / p) for p in
            ('.tools/python', 'src/optimizer-engine', 'src/load-generator', 'tests/unit')))
    with log.open('xb') as output:
        result = subprocess.run([sys.executable, str(ROOT / 'scripts' / script), *arguments],
            cwd=ROOT, env=environment, stdout=output, stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0)
    if result.returncode:
        raise RuntimeError('Operator/preflight helper failed; inspect retained ' + log.name)


def cohort(snapshot: dict[str, object], xms: int, *, clean: bool = True) -> tuple[tuple[str, str, str], ...]:
    result: list[tuple[str, str, str]] = []
    for raw in array(snapshot['pods']):
        pod = obj(raw)
        identity = obj(pod['identity'])
        result.append((text(identity['uid']), text(identity['container_id']), text(identity['jvm_run_id'])))
        assert pod['initial_heap_bytes'] == xms * 1024**2
        assert pod['maximum_heap_bytes'] == 512 * 1024**2
        resources = {'cpu_request_m': 500, 'cpu_limit_m': 1000,
            'memory_request_bytes': 512 * 1024**2, 'memory_limit_bytes': 1024 * 1024**2}
        assert pod['desired_resources'] == pod['applied_resources'] == resources
        assert type(pod['restarts']) is int and int(str(pod['restarts'])) >= 0
        if clean:
            assert pod['restarts'] == 0 and obj(pod['memory_events'])['oom_kills'] == 0
    assert len(result) == len({c[0] for c in result}) == 2
    return tuple(sorted(result))


def verify_reports(first: Path, second: Path, preflight: Path,
                   first_journal: Path, second_journal: Path) -> dict[str, object]:
    reports = [read(first), read(second)]
    before_first: tuple[tuple[str, str, str], ...] | None = None
    previous: tuple[tuple[str, str, str], ...] | None = None
    deployment: str | None = None
    for xms, report, journal_path in zip((192, 128), reports, (first_journal, second_journal), strict=True):
        assert report['status'] == 'PASS' and report['new_pods'] is report['no_traffic'] is True
        assert report['desired'] == {'xms_mib': xms, 'xmx_mib': 512, 'cpu_request_m': 500,
            'cpu_limit_m': 1000, 'memory_request_mib': 512, 'memory_limit_mib': 1024}
        before, after = obj(report['before']), obj(report['after'])
        old, new = cohort(before, 128 if xms == 192 else 192, clean=False), cohort(after, xms)
        with Journal(journal_path) as journal:
            assert journal.events[-1]['kind'] == 'research_baseline_ready'
            assert journal.events[-1]['actual'] == after, 'Operator report differs from durable journal'
        assert {c[0] for c in old}.isdisjoint(c[0] for c in new), 'Rollout did not create fresh Pod UIDs'
        if before_first is None:
            before_first = old
            deployment = text(before['deployment_uid'])
        else:
            assert old == previous, 'Operator sequence changed cohort between operations'
        assert before['deployment_uid'] == after['deployment_uid'] == deployment
        previous = new
    assert previous is not None and before_first is not None
    assert {c[0] for c in previous}.isdisjoint(c[0] for c in before_first)
    final = read(preflight)
    assert final['status'] == 'PASS' and final['deployment_uid'] == deployment
    assert final['baseline'] == reports[-1]['desired']
    actual = tuple(sorted((text(p['uid']), text(p['container_id']), text(obj(p['configuration'])['jvmRunId']))
        for p in (obj(value) for value in array(final['pods']))))
    assert actual == previous, 'Final preflight differs from initialized JVM cohort'
    completed = stamp(obj(reports[-1]['after'])['completed_at'])
    assert stamp(final['at']) >= completed
    return {'report_sha256': hashlib.sha256(second.read_bytes()).hexdigest(),
        'cohort': [list(identity) for identity in previous], 'completed_at': completed}


def check_lag(initialized_at: object, traffic_at: object) -> float:
    lag = stamp(traffic_at) - stamp(initialized_at)
    if not 0 <= lag <= 60:
        raise ValueError('Initialization-to-traffic lag outside0..60seconds')
    return lag


def initialize(prepared: Slot, directory: Path, ledger: ExecutionLedger) -> dict[str, object]:
    """Caller verifies execution seal/space/order first and keeps its Journal locked.

    Interrupted/failed operator journals are never overwritten or automatically
    replayed as a new rollout. Explicit recovery and retained reports are required.
    """
    if not directory.resolve().is_relative_to(ROOT):
        raise ValueError('Initialization evidence must stay in workspace')
    state = ledger.current
    if state is None or state.ordinal != prepared.ordinal or state.phase != 'initialization_requested' or state.fault:
        raise ValueError('Active unfaulted initialization stage required')
    binding = obj(ledger.journal.events[0]['binding'])
    if binding['archive_sha256'] != prepared.archive_sha256:
        raise ValueError('Initialized slot differs from bound execution archive')
    if state.session != obj(obj(prepared.job['metadata'])['labels'])['jvm-opt/session']:
        raise ValueError('Initialized session differs from bound serialized slot')
    directory.mkdir(parents=True, exist_ok=True)
    exact_file(directory / 'binding.json', canonical({'archive_sha256': prepared.archive_sha256,
        'ordinal': prepared.ordinal, 'session': state.session}) + b'\n')
    prior_report: Path | None = None
    reports: list[Path] = []
    for xms in (192, 128):
        stem = directory / f'operator-{xms}'
        config, report, journal = (Path(str(stem) + suffix) for suffix in ('-config.json', '-report.json', '.jsonl'))
        content = obj(json.loads(prepared.configuration.canonical_bytes))
        baseline = obj(obj(obj(content['execution'])['controller'])['baseline'])
        baseline['xms_mib'] = xms
        policy = parse_configuration(json.dumps(content, allow_nan=False).encode())
        assert isinstance(policy, DirectRunConfiguration)
        exact_file(config, policy.canonical_bytes + b'\n')
        pre_report = directory / f'pre-{xms}-report.json'
        if prior_report is None:
            if not pre_report.exists():
                run_helper('prepare_direct_functional.py', ['--method', 'static', '--config',
                    str(directory / f'pre-{xms}-config.json'), '--report', str(pre_report)],
                    directory / f'pre-{xms}.log')
        else:
            pre_report = prior_report
        if report.exists():
            if read(report)['status'] != 'PASS':
                raise ValueError('Failed operator report retained; explicit recovery required')
        else:
            if journal.exists():
                raise ValueError('Interrupted operator journal retained; explicit recovery required')
            run_helper('initialize_research_baseline.py', ['--config', str(config), '--preflight',
                str(pre_report), '--journal', str(journal), '--report', str(report)],
                directory / f'operator-{xms}.log')
        reports.append(report)
        fresh = directory / f'after-{xms}-report.json'
        if not fresh.exists():
            run_helper('prepare_direct_functional.py', ['--method', 'static', '--config',
                str(directory / f'after-{xms}-config.json'), '--report', str(fresh)],
                directory / f'after-{xms}.log')
        prior_report = fresh
    assert prior_report is not None
    journals = (directory / 'operator-192.jsonl', directory / 'operator-128.jsonl')
    payload = verify_reports(reports[0], reports[1], prior_report, *journals)
    proof = canonical({'status': 'PASS', 'initialization': payload,
        'files_sha256': {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in (*reports, prior_report, *journals)}}) + b'\n'
    exact_file(directory / 'initialization-proof.json', proof)
    payload['report_sha256'] = hashlib.sha256(proof).hexdigest()
    sha(payload['report_sha256'])
    check_lag(payload['completed_at'], time.time())
    ledger.record('initialization_ready', payload)
    return payload
