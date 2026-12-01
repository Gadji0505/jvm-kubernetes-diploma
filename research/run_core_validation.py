"""Run the predeclared independent windows after all search campaigns are audited."""
from __future__ import annotations

import argparse
import time
from dataclasses import replace
from pathlib import Path

from analysis.study_bundle import document
from analysis.study_files import exact_file
from analysis.study_preflight import inventory, isolated
from analysis.warmup_statistics import require, sha
from jvm_optimizer.campaign_schedule import load_plan
from jvm_optimizer.configuration import DirectRunConfiguration, load_configuration
from jvm_optimizer.domain import Configuration
from jvm_optimizer.journal import canonical
from research.continue_comparison import (
    CORE, SeriesPaths, add_series_arguments, audit_export, observe_job, predecessor, series_lock, series_paths,
)
from research.core_pilot_initialize import initialize
from research.core_validation import prepare
from scripts.render_optimizer_job import render
from scripts.smoke_kubernetes_writes import kubectl

def saved_window(folder: Path, name: str, plan: Path, digest: str) -> Configuration:
    bound = load_plan(plan, digest, name)
    policy = load_configuration(plan.with_name(name + '.json'))
    bound.validate_config(policy)
    require(isinstance(policy, DirectRunConfiguration), 'Independent window must use a direct configuration')
    assert isinstance(policy, DirectRunConfiguration)
    export = document((folder / 'export-manifest.json').read_bytes())
    created = document((folder / 'job-created.json').read_bytes())
    ended = document((folder / 'job-terminal.json').read_bytes())
    require(export['status'] == 'PASS' and export['session'] == name
            and created['metadata']['uid'] == ended['metadata']['uid']
            and ended['metadata']['name'] == 'jvm-' + name
            and any(c['type'] in ('Complete', 'Failed') and c['status'] == 'True'
                    for c in ended['status']['conditions']), 'Independent window terminal evidence differs')
    audit = document((folder / 'verification.json').read_bytes())
    require(audit['status'] == 'PASS' and audit['campaign'] == bound.binding()
            and audit['attempts'] == 1 and audit['trials'][0]['mode'] == 'baseline',
            'Independent window audit differs from its sealed policy')
    result = Configuration.from_dict(audit['trials'][0]['configuration'])
    require(result == policy.execution.controller.baseline, 'Independent window changed its fixed configuration')
    return result


def execute_window(live: Path, plan: Path, digest: str, name: str, expected: Configuration,
                   runtime: Path, selection: Path, paths: SeriesPaths = CORE) -> Configuration:
    config_path = plan.with_name(name + '.json')
    policy = load_configuration(config_path)
    if not isinstance(policy, DirectRunConfiguration):
        raise ValueError('Independent window must use a direct configuration')
    require(policy.strategy.method == 'static' and policy.strategy.total_trials == 1,
            'Independent window policy must hold one fixed configuration')
    binding = load_plan(plan, digest, name)
    binding.validate_config(policy)
    destination = paths.exports / name
    require(not destination.exists(), 'Existing window export requires UID reconciliation')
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
    imported = document(paths.image.read_bytes())
    require(imported['status'] == 'PASS', 'Runner image has no passing import audit')
    manifest = render(policy, image=imported['cluster_reference'], job=job_name, session=name,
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
    return finish_window(live, plan, digest, name, runtime, paths)


def finish_window(live: Path, plan: Path, digest: str, name: str, runtime: Path,
                  paths: SeriesPaths, *, seconds: int = 1080) -> Configuration:
    load_plan(plan, digest, name)
    terminal, logs, uid = observe_job(live, name, seconds=seconds)
    summary = document(next(line for line in reversed(logs.splitlines()) if line.startswith('{')).encode())
    require((terminal == 'Complete' and summary['status'] == 'complete' and summary['total_attempts'] == 1)
            or (terminal == 'Failed' and summary['status'] == 'baseline_rejected'),
            'Unexpected stop; retain the window and reconcile before continuing')
    audit_export(live, name, paths, plan=plan, digest=digest, attempts=1, runtime=runtime)
    print('AUDITED_VALIDATION', name, uid, flush=True)
    return saved_window(live, name, plan, digest)


def run(deadline: float, paths: SeriesPaths = CORE) -> None:
    arms = document(paths.plan.read_bytes())['arms']
    digest = paths.digest
    last_session = arms[-1]['session']
    load_plan(paths.plan, digest, last_session)
    last = paths.search / last_session
    while not (last / 'export-manifest.json').is_file():
        require(time.time() + 900 < deadline, 'Not enough time remains after search')
        time.sleep(20)
    time.sleep(2)
    with series_lock():
        paths.validation.mkdir(exist_ok=True)
        current, _ = predecessor(paths, last_session, wait_minutes=0)
        for arm in arms:
            source = arm['session']
            predecessor(paths, source, wait_minutes=0)
            search = paths.search / source
            runtime = search / 'runner-result.json'
            root = paths.validation / source
            selection_path = root / 'selection.json'
            if not root.exists():
                prepare(paths.plan, digest, search / 'verification.json', root)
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
                if time.time() + 1380 >= deadline:
                    print('VALIDATION_TIME_WINDOW_FINISHED', name, flush=True)
                    return
                if live.exists():
                    require((live / 'job-created.json').is_file(), 'Reconcile the existing window before continuing')
                    current = finish_window(live, plan, window['plan_sha256'], name, runtime, paths)
                else:
                    current = execute_window(live, plan, window['plan_sha256'], name, current, runtime, selection_path, paths)
        print('INDEPENDENT_VALIDATION_COMPLETE', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--deadline', required=True, type=float)
    add_series_arguments(parser)
    args = parser.parse_args()
    run(args.deadline, series_paths(args))
