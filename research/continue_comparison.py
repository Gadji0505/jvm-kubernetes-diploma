"""Advance one fixed comparison arm after its predecessor has passed archive audit."""
from __future__ import annotations

import argparse
import os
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
from jvm_optimizer.configuration import DirectRunConfiguration, execution_configuration, load_configuration
from jvm_optimizer.direct import DirectOptions
from jvm_optimizer.domain import Configuration
from jvm_optimizer.journal import Journal, canonical
from research.core_pilot_initialize import initialize
from scripts.smoke_kubernetes_writes import kubectl

PLAN = ROOT / 'docs/evidence/core-comparison-plan/plan.json'
RUNTIME = ROOT / 'docs/evidence/core-comparison-runtime'
IMAGE = ROOT / 'docs/evidence/core-pilot-runtime/image.json'


def run(session: str, wait_minutes: int) -> None:
    plan_sha = PLAN.with_suffix('.sha256').read_text(encoding='ascii').strip()
    bound = load_plan(PLAN, plan_sha, session)
    arms = document(PLAN.read_bytes())['arms']
    index = next(i for i, row in enumerate(arms) if row['session'] == session)
    require(index > 0, 'The initial campaign requires its retained pilot binding')
    previous = arms[index - 1]['session']
    prior = RUNTIME / previous
    output = RUNTIME / session
    require(not output.exists(), 'An existing session must be reconciled by its Job UID')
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
    before = load_plan(PLAN, plan_sha, previous)
    require(result['status'] == 'PASS' and result['session'] == previous
            and result['campaign'] == before.binding() and result['attempts'] == len(before.scales)
            and result['unused_attempts'] == 0 and result['trials'][0]['keep_candidate'] is True,
            'Predecessor has no complete audited attempt budget')
    terminal = document((prior / 'job-terminal.json').read_bytes())
    recorded = document((prior / 'job-created.json').read_bytes())
    require(terminal['metadata']['uid'] == recorded['metadata']['uid']
            and any(c['type'] == 'Complete' and c['status'] == 'True' for c in terminal['status']['conditions']),
            'Predecessor terminal Job identity differs')
    config = load_configuration(PLAN.with_name(session + '.json'))
    bound.validate_config(config)
    image = document(IMAGE.read_bytes())['cluster_reference']
    manifest = RUNTIME / f'{session}.job.json'
    config_item, job_item = document(manifest.read_bytes())['items']
    name = f'jvm-{session}'
    container, = job_item['spec']['template']['spec']['containers']
    require(config_item['immutable'] is True and config_item['data']['campaign-plan.json'].encode('utf-8') == PLAN.read_bytes()
            and config_item['data']['run.json'].encode('utf-8') == config.canonical_bytes
            and job_item['metadata']['name'] == name and job_item['metadata']['namespace'] == 'jvm-opt'
            and container['image'] == image and plan_sha in container['args'] and session in container['args'],
            'Rendered Job differs from the sealed campaign')
    require(not kubectl('-n', 'jvm-opt', 'get', f'job/{name}', '--ignore-not-found', '-o', 'name').strip(),
            'Job already exists; reconcile its UID')
    isolated(inventory())
    execution = execution_configuration(config)
    safe = next(Configuration.from_dict(row['configuration']) for row in reversed(result['trials'])
                if row['keep_candidate'] is True)
    desired = DirectRunConfiguration(2, execution, DirectOptions(method='static', total_trials=1))
    expected = replace(desired, execution=replace(execution, controller=replace(execution.controller, baseline=safe)))
    desired_path = RUNTIME / f'{session}-desired.json'
    expected_path = RUNTIME / f'{session}-predecessor.json'
    exact_file(desired_path, desired.canonical_bytes + b'\n')
    exact_file(expected_path, expected.canonical_bytes + b'\n')
    initialize(desired_path, expected_path, output)
    exact_file(output / 'launch-intent.json', canonical(dict(name=name, session=session,
        manifest_sha256=sha(manifest), predecessor_audit_sha256=sha(audit),
        fresh_cohort_sha256=sha(output / 'initialization-proof.json'))) + b'\n')
    kubectl('-n', 'jvm-opt', 'create', '-f', str(manifest), '-o', 'name')
    job = document(kubectl('-n', 'jvm-opt', 'get', f'job/{name}', '-o', 'json').encode('utf-8'))
    uid = job['metadata']['uid']
    exact_file(output / 'job-created.json', canonical(job) + b'\n')
    print('STARTED', session, uid, flush=True)
    deadline = time.monotonic() + job_item['spec']['activeDeadlineSeconds'] + 180
    while True:
        current = document(kubectl('-n', 'jvm-opt', 'get', f'job/{name}', '-o', 'json').encode('utf-8'))
        require(current['metadata']['uid'] == uid, 'Observed Job UID changed')
        terminal = next((c['type'] for c in current.get('status', {}).get('conditions', [])
                         if c['status'] == 'True' and c['type'] in ('Complete', 'Failed')), None)
        if terminal is not None:
            break
        require(time.monotonic() < deadline, 'Observation elapsed; reopen the same UID')
        print('OBSERVING', uid, flush=True)
        time.sleep(25)
    exact_file(output / 'job-terminal.json', canonical(current) + b'\n')
    logs = kubectl('-n', 'jvm-opt', 'logs', f'job/{name}')
    exact_file(output / 'job-logs.txt', logs.encode('utf-8'))
    require(terminal == 'Complete', 'Campaign stopped; terminal result retained for diagnosis')
    summary = document(next(line for line in reversed(logs.splitlines()) if line.startswith('{')).encode('utf-8'))
    require(summary['status'] == 'complete' and summary['total_attempts'] == len(bound.scales),
            'Unexpected confirmed trial count')
    runtime = output / 'runner-result.json'
    exact_file(runtime, canonical(summary) + b'\n')
    destination = ROOT / 'artifacts/runtime' / session
    environment = dict(os.environ, PYTHONUTF8='1', OPENBLAS_NUM_THREADS='1')
    def checked(script: str, *args: str) -> None:
        subprocess.run([sys.executable, str(ROOT / 'scripts' / script), *args],
                       cwd=ROOT, env=environment, check=True)
    checked('export_optimizer_stream.py', '--session', session, '--output', str(destination),
            '--provenance', str(IMAGE))
    checked('verify_online_session.py', str(destination), '--attempts', str(len(bound.scales)),
            '--require-modes', 'baseline', '--runtime-evidence', str(runtime),
            '--campaign-plan', str(PLAN), '--campaign-plan-sha256', plan_sha)
    for name in ('verification.json', 'export-manifest.json'):
        exact_file(output / name, (destination / name).read_bytes())
    print('AUDITED', session, uid, flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('session')
    parser.add_argument('--wait-minutes', type=int, default=90)
    args = parser.parse_args()
    require(1 <= args.wait_minutes <= 180, 'Use a bounded wait')
    with Journal(RUNTIME / 'continuation.jsonl'):
        run(args.session, args.wait_minutes)
