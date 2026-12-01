"""Advance one fixed comparison arm after its predecessor has passed archive audit."""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from dataclasses import dataclass, replace
from pathlib import Path

from analysis.study_bundle import document
from analysis.study_files import exact_file
from analysis.study_preflight import inventory, isolated
from analysis.warmup_statistics import ROOT, require, sha
from jvm_optimizer.campaign_schedule import load_plan
from jvm_optimizer.configuration import DirectRunConfiguration, execution_configuration, load_configuration
from jvm_optimizer.direct import DirectOptions
from jvm_optimizer.domain import Configuration
from jvm_optimizer.journal import Journal, canonical
from research.core_pilot_initialize import initialize
from scripts.render_optimizer_job import render
from scripts.smoke_kubernetes_writes import kubectl

PLAN = ROOT / 'docs/evidence/core-comparison-plan/plan.json'
RUNTIME = ROOT / 'docs/evidence/core-comparison-runtime'
IMAGE = ROOT / 'docs/evidence/core-pilot-runtime/image.json'


@dataclass(frozen=True)
class SeriesPaths:
    plan: Path = PLAN
    search: Path = RUNTIME
    validation: Path = ROOT / 'docs/evidence/core-validation-runtime'
    image: Path = IMAGE
    exports: Path = ROOT / 'artifacts/runtime'
    initial_policy: Path | None = None
    pinned_digest: str | None = None

    @property
    def digest(self) -> str:
        recorded = self.plan.with_suffix('.sha256').read_text(encoding='ascii').strip()
        require(self.pinned_digest is None or recorded == self.pinned_digest, 'Plan pin differs from its sidecar')
        return recorded


CORE = SeriesPaths()


def add_series_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument('--series-dir', type=Path)
    parser.add_argument('--plan-sha256')


def series_paths(args: argparse.Namespace) -> SeriesPaths:
    if args.series_dir is None:
        require(args.plan_sha256 is None, 'A separate plan pin requires --series-dir')
        return CORE
    folder = args.series_dir.resolve()
    runtime_root = (ROOT / 'artifacts/runtime').resolve()
    require(folder.is_relative_to(runtime_root) and folder != runtime_root and args.plan_sha256 is not None,
            'Use a separate workspace runtime directory and an explicit plan SHA-256')
    for relative in ('plan', 'search', 'validation', 'exports', 'initial-policy.json', 'runner-image.json'):
        require((folder / relative).resolve().is_relative_to(folder), 'Series path resolves outside its directory')
    return SeriesPaths(plan=folder / 'plan/plan.json', search=folder / 'search',
                       validation=folder / 'validation', image=folder / 'runner-image.json',
                       exports=folder / 'exports', initial_policy=folder / 'initial-policy.json',
                       pinned_digest=args.plan_sha256)


def series_lock() -> Journal:
    # Both the legacy and separate series use the same target Deployment.
    return Journal(RUNTIME / 'continuation.jsonl')


def predecessor(paths: SeriesPaths, previous: str, wait_minutes: int) -> tuple[Configuration, str]:
    prior = paths.search / previous
    deadline = time.monotonic() + wait_minutes * 60
    while not (prior / 'export-manifest.json').is_file():
        require(time.monotonic() < deadline, 'Predecessor audit unavailable; inspect the existing Job')
        logs = prior / 'job-logs.txt'
        if logs.is_file():
            require('baseline_rejected' not in logs.read_text(encoding='utf-8'),
                    'Predecessor baseline rejected; retain and inspect the outcome')
        time.sleep(15)
    audit = prior / 'verification.json'
    result = document(audit.read_bytes())
    before = load_plan(paths.plan, paths.digest, previous)
    export = document((prior / 'export-manifest.json').read_bytes())
    require(export['status'] == 'PASS' and export['session'] == previous,
            'Predecessor export differs from its search session')
    require(result['status'] == 'PASS' and result['session'] == previous
            and result['campaign'] == before.binding() and result['attempts'] == len(before.scales)
            and result['unused_attempts'] == 0 and result['trials'][0]['keep_candidate'] is True,
            'Predecessor has no complete audited attempt budget')
    terminal = document((prior / 'job-terminal.json').read_bytes())
    recorded = document((prior / 'job-created.json').read_bytes())
    require(terminal['metadata']['uid'] == recorded['metadata']['uid']
            and any(c['type'] == 'Complete' and c['status'] == 'True' for c in terminal['status']['conditions']),
            'Predecessor terminal Job identity differs')
    safe = next(Configuration.from_dict(row['configuration']) for row in reversed(result['trials'])
                if row['keep_candidate'] is True)
    return safe, sha(audit)


def run(session: str, wait_minutes: int, paths: SeriesPaths = CORE) -> None:
    plan_sha = paths.digest
    bound = load_plan(paths.plan, plan_sha, session)
    arms = document(bound.source)['arms']
    index = next(i for i, row in enumerate(arms) if row['session'] == session)
    output = paths.search / session
    destination = paths.exports / session
    require(not output.exists() and not destination.exists(), 'An existing session must be reconciled by its Job UID')
    config = load_configuration(paths.plan.with_name(session + '.json'))
    bound.validate_config(config)
    imported = document(paths.image.read_bytes())
    require(imported['status'] == 'PASS', 'Runner image has no passing import audit')
    image = imported['cluster_reference']
    execution = execution_configuration(config)
    start_binding: dict[str, str]
    if index:
        safe, audit_sha = predecessor(paths, arms[index - 1]['session'], wait_minutes)
        start_binding = {'predecessor_audit_sha256': audit_sha}
    else:
        require(paths.initial_policy is not None, 'The initial campaign requires a retained starting policy')
        assert paths.initial_policy is not None
        initial = load_configuration(paths.initial_policy)
        require(isinstance(initial, DirectRunConfiguration) and initial.execution.workload == execution.workload,
                'Starting policy must describe the same target Deployment')
        safe = execution_configuration(initial).controller.baseline
        start_binding = {'initial_policy_sha256': sha(paths.initial_policy)}
    execution.space.validate(safe)
    name = f'jvm-{session}'
    manifest = paths.search / f'{session}.job.json'
    if paths.initial_policy is not None:
        job = render(config, image=image, job=name, session=session, mode='new', campaign=bound,
                     active_deadline_seconds=5400)
        paths.search.mkdir(parents=True, exist_ok=True)
        exact_file(manifest, canonical(job) + b'\n')
    config_item, job_item = document(manifest.read_bytes())['items']
    container, = job_item['spec']['template']['spec']['containers']
    require(config_item['immutable'] is True and config_item['data']['campaign-plan.json'].encode('utf-8') == bound.source
            and config_item['data']['run.json'].encode('utf-8') == config.canonical_bytes
            and job_item['metadata']['name'] == name and job_item['metadata']['namespace'] == 'jvm-opt'
            and container['image'] == image and plan_sha in container['args'] and session in container['args'],
            'Rendered Job differs from the sealed campaign')
    for kind, key in (('job', name), ('configmap', name + '-config')):
        require(not kubectl('-n', 'jvm-opt', 'get', f'{kind}/{key}', '--ignore-not-found', '-o', 'name').strip(),
                'Kubernetes object already exists; reconcile its UID')
    isolated(inventory())
    if paths.initial_policy is not None:
        kubectl('-n', 'jvm-opt', 'create', '--dry-run=server', '-f', str(manifest), '-o', 'name')
    desired = DirectRunConfiguration(2, execution, DirectOptions(method='static', total_trials=1))
    expected = replace(desired, execution=replace(execution, controller=replace(execution.controller, baseline=safe)))
    desired_path = paths.search / f'{session}-desired.json'
    expected_path = paths.search / f'{session}-predecessor.json'
    exact_file(desired_path, desired.canonical_bytes + b'\n')
    exact_file(expected_path, expected.canonical_bytes + b'\n')
    initialize(desired_path, expected_path, output)
    exact_file(output / 'launch-intent.json', canonical(dict(name=name, session=session,
        manifest_sha256=sha(manifest), fresh_cohort_sha256=sha(output / 'initialization-proof.json'),
        **start_binding)) + b'\n')
    kubectl('-n', 'jvm-opt', 'create', '-f', str(manifest), '-o', 'name')
    job = document(kubectl('-n', 'jvm-opt', 'get', f'job/{name}', '-o', 'json').encode('utf-8'))
    exact_file(output / 'job-created.json', canonical(job) + b'\n')
    print('STARTED', session, job['metadata']['uid'], flush=True)
    observe(session, paths, seconds=job_item['spec']['activeDeadlineSeconds'] + 180)


def observe(session: str, paths: SeriesPaths, *, seconds: int) -> None:
    plan_sha = paths.digest
    bound = load_plan(paths.plan, plan_sha, session)
    output = paths.search / session
    terminal, logs, uid = observe_job(output, session, seconds=seconds)
    require(terminal == 'Complete', 'Campaign stopped; terminal result retained for diagnosis')
    summary = document(next(line for line in reversed(logs.splitlines()) if line.startswith('{')).encode('utf-8'))
    require(summary['status'] == 'complete' and summary['total_attempts'] == len(bound.scales),
            'Unexpected confirmed trial count')
    runtime = output / 'runner-result.json'
    exact_file(runtime, canonical(summary) + b'\n')
    audit_export(output, session, paths, plan=paths.plan, digest=plan_sha, attempts=len(bound.scales), runtime=runtime)
    print('AUDITED', session, uid, flush=True)


def observe_job(output: Path, session: str, *, seconds: int) -> tuple[str, str, str]:
    name = f'jvm-{session}'
    recorded = document((output / 'job-created.json').read_bytes())
    uid = recorded['metadata']['uid']
    require(bool(uid) and recorded['metadata']['name'] == name and recorded['metadata']['namespace'] == 'jvm-opt',
            'Recorded Job identity differs from this session')
    deadline = time.monotonic() + seconds
    terminal_path = output / 'job-terminal.json'
    while True:
        current = (document(terminal_path.read_bytes()) if terminal_path.exists() else
                   document(kubectl('-n', 'jvm-opt', 'get', f'job/{name}', '-o', 'json').encode('utf-8')))
        require(current['metadata']['uid'] == uid and current['metadata']['name'] == name,
                'Observed Job UID changed')
        terminal = next((c['type'] for c in current.get('status', {}).get('conditions', [])
                         if c['status'] == 'True' and c['type'] in ('Complete', 'Failed')), None)
        if terminal is not None:
            break
        require(not terminal_path.exists(), 'Retained Job record is missing its terminal condition')
        require(time.monotonic() < deadline, 'Observation elapsed; reopen the same UID')
        print('OBSERVING', uid, flush=True)
        time.sleep(25)
    exact_file(terminal_path, canonical(current) + b'\n')
    logs_path = output / 'job-logs.txt'
    if not logs_path.exists():
        live_job = document(kubectl('-n', 'jvm-opt', 'get', f'job/{name}', '-o', 'json').encode('utf-8'))
        require(live_job['metadata']['uid'] == uid, 'Job UID changed before log collection')
        logs = kubectl('-n', 'jvm-opt', 'logs', f'job/{name}')
        exact_file(logs_path, logs.encode('utf-8'))
    logs = logs_path.read_text(encoding='utf-8')
    return terminal, logs, uid


def audit_export(output: Path, session: str, paths: SeriesPaths, *, plan: Path,
                 digest: str, attempts: int, runtime: Path) -> None:
    destination = paths.exports / session
    environment = dict(os.environ, PYTHONUTF8='1', OPENBLAS_NUM_THREADS='1')
    def checked(script: str, *args: str) -> None:
        subprocess.run([sys.executable, str(ROOT / 'scripts' / script), *args],
                       cwd=ROOT, env=environment, check=True)
    if not destination.exists():
        checked('export_optimizer_stream.py', '--session', session, '--output', str(destination),
                '--provenance', str(paths.image))
    export = document((destination / 'export-manifest.json').read_bytes())
    require(export['status'] == 'PASS' and export['session'] == session,
            'Existing export is not verified for this session')
    checked('verify_online_session.py', str(destination), '--attempts', str(attempts),
            '--require-modes', 'baseline', '--runtime-evidence', str(runtime),
            '--campaign-plan', str(plan), '--campaign-plan-sha256', digest)
    for name in ('verification.json', 'export-manifest.json'):
        exact_file(output / name, (destination / name).read_bytes())


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('session')
    parser.add_argument('--wait-minutes', type=int, default=90)
    parser.add_argument('--observe', action='store_true', help='Observe the recorded Job UID and finish its audit')
    add_series_arguments(parser)
    args = parser.parse_args()
    require(1 <= args.wait_minutes <= 180, 'Use a bounded wait')
    paths = series_paths(args)
    with series_lock():
        if args.observe:
            observe(args.session, paths, seconds=args.wait_minutes * 60)
        else:
            run(args.session, args.wait_minutes, paths)
