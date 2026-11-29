"""Run the predeclared independent windows after all search campaigns are audited."""
from __future__ import annotations

import argparse
import subprocess
import sys
import time
from dataclasses import replace
from pathlib import Path

from analysis.study_bundle import document
from analysis.study_files import exact_file
from analysis.study_preflight import inventory, isolated
from analysis.warmup_statistics import ROOT, require, sha
from jvm_optimizer.campaign_schedule import load_plan
from jvm_optimizer.configuration import DirectRunConfiguration, load_configuration
from jvm_optimizer.domain import Configuration
from jvm_optimizer.journal import Journal, canonical
from research.continue_comparison import IMAGE, PLAN, RUNTIME
from research.core_pilot_initialize import initialize
from research.core_validation import prepare
from scripts.render_optimizer_job import render
from scripts.smoke_kubernetes_writes import kubectl

OUTPUT = ROOT / 'docs/evidence/core-validation-runtime'


def saved_window(folder: Path, name: str, plan: Path, digest: str) -> Configuration:
    bound = load_plan(plan, digest, name)
    audit = document((folder / 'verification.json').read_bytes())
    require(audit['status'] == 'PASS' and audit['campaign'] == bound.binding()
            and audit['attempts'] == 1 and audit['trials'][0]['mode'] == 'baseline',
            'Independent window audit differs from its sealed policy')
    return Configuration.from_dict(audit['trials'][0]['configuration'])


def execute_window(live: Path, plan: Path, digest: str, name: str, expected: Configuration,
                   runtime: Path, selection: Path) -> Configuration:
    config_path = plan.with_name(name + '.json')
    policy = load_configuration(config_path)
    if not isinstance(policy, DirectRunConfiguration):
        raise ValueError('Independent window must use a direct configuration')
    require(policy.strategy.method == 'static' and policy.strategy.total_trials == 1,
            'Independent window policy must hold one fixed configuration')
    binding = load_plan(plan, digest, name)
    binding.validate_config(policy)
    job_name = 'jvm-' + name
    for kind, key in (('job', job_name), ('configmap', job_name + '-config')):
        require(not kubectl('-n', 'jvm-opt', 'get', f'{kind}/{key}', '--ignore-not-found', '-o', 'name').strip(),
                'Existing Kubernetes object requires UID reconciliation')
    isolated(inventory())
    prior_path = plan.with_name('predecessor-config.json')
    prior = replace(policy, execution=replace(policy.execution, controller=replace(
        policy.execution.controller, baseline=expected)))
    exact_file(prior_path, prior.canonical_bytes + b'\n')
    manifest_path = plan.with_name('job-manifest.json')
    manifest = render(policy, image=document(IMAGE.read_bytes())['cluster_reference'], job=job_name, session=name,
                      mode='new', campaign=binding, active_deadline_seconds=900)
    exact_file(manifest_path, canonical(manifest) + b'\n')
    kubectl('-n', 'jvm-opt', 'create', '--dry-run=server', '-f', str(manifest_path), '-o', 'name')
    initialize(config_path, prior_path, live)
    exact_file(live / 'launch-intent.json', canonical(dict(session=name, selection_sha256=sha(selection),
        manifest_sha256=sha(manifest_path), fresh_cohort_sha256=sha(live / 'initialization-proof.json'))) + b'\n')
    kubectl('-n', 'jvm-opt', 'create', '-f', str(manifest_path), '-o', 'name')

    def fetch() -> dict:
        return document(kubectl('-n', 'jvm-opt', 'get', f'job/{job_name}', '-o', 'json').encode('utf-8'))

    current = fetch()
    uid = current['metadata']['uid']
    exact_file(live / 'job-created.json', canonical(current) + b'\n')
    print('STARTED_VALIDATION', name, uid, flush=True)
    deadline = time.monotonic() + 1080
    while True:
        require(current['metadata']['uid'] == uid, 'Validation Job UID changed')
        terminal = next((c['type'] for c in current.get('status', {}).get('conditions', [])
                         if c['status'] == 'True' and c['type'] in ('Complete', 'Failed')), None)
        if terminal is not None:
            break
        require(time.monotonic() < deadline, 'Observation expired; reconcile the same Job')
        time.sleep(10)
        current = fetch()
    exact_file(live / 'job-terminal.json', canonical(current) + b'\n')
    logs = kubectl('-n', 'jvm-opt', 'logs', f'job/{job_name}')
    exact_file(live / 'job-logs.txt', logs.encode('utf-8'))
    summary = document(next(line for line in reversed(logs.splitlines()) if line.startswith('{')).encode())
    require((terminal == 'Complete' and summary['status'] == 'complete' and summary['total_attempts'] == 1)
            or (terminal == 'Failed' and summary['status'] == 'baseline_rejected'),
            'Unexpected stop; retain the window and reconcile before continuing')
    destination = ROOT / 'artifacts/runtime' / name
    subprocess.run([sys.executable, str(ROOT / 'scripts/export_optimizer_stream.py'), '--session', name,
                    '--output', str(destination), '--provenance', str(IMAGE)], cwd=ROOT, check=True)
    subprocess.run([sys.executable, str(ROOT / 'scripts/verify_online_session.py'), str(destination),
                    '--attempts', '1', '--require-modes', 'baseline', '--runtime-evidence', str(runtime),
                    '--campaign-plan', str(plan), '--campaign-plan-sha256', digest], cwd=ROOT, check=True)
    for artifact in ('verification.json', 'export-manifest.json'):
        exact_file(live / artifact, (destination / artifact).read_bytes())
    print('AUDITED_VALIDATION', name, uid, flush=True)
    return saved_window(live, name, plan, digest)


def run(deadline: float) -> None:
    arms = document(PLAN.read_bytes())['arms']
    digest = PLAN.with_suffix('.sha256').read_text().strip()
    last = RUNTIME / arms[-1]['session']
    while not (last / 'export-manifest.json').is_file():
        require(time.time() + 900 < deadline, 'Not enough time remains after search')
        time.sleep(20)
    time.sleep(2)
    OUTPUT.mkdir(exist_ok=True)
    with Journal(RUNTIME / 'continuation.jsonl'):
        previous = document((last / 'verification.json').read_bytes())
        current = next(Configuration.from_dict(row['configuration']) for row in reversed(previous['trials'])
                       if row['keep_candidate'])
        runtime = last / 'runner-result.json'
        for arm in arms:
            source = arm['session']
            search = RUNTIME / source
            root = OUTPUT / source
            selection_path = root / 'selection.json'
            if not root.exists():
                prepare(PLAN, digest, search / 'verification.json', root)
            choice = document(selection_path.read_bytes())
            require(choice['source_plan_sha256'] == digest and choice['source_session'] == source
                    and choice['search_audit_sha256'] == sha(search / 'verification.json'),
                    'Selection is not bound to the retained search result')
            for window in choice['windows']:
                name = window['session']
                folder = root / f"window-{window['window']}"
                plan = folder / 'plan.json'
                live = folder / 'execution'
                if (live / 'export-manifest.json').exists():
                    current = saved_window(live, name, plan, window['plan_sha256'])
                    continue
                require(not live.exists(), 'Reconcile the existing window before continuing')
                if time.time() + 900 >= deadline:
                    print('VALIDATION_TIME_WINDOW_FINISHED', name, flush=True)
                    return
                current = execute_window(live, plan, window['plan_sha256'], name, current, runtime, selection_path)
        print('INDEPENDENT_VALIDATION_COMPLETE', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--deadline', required=True, type=float)
    run(parser.parse_args().deadline)
