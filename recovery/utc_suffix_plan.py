"""Prepare slots 8–20 without changing either historical execution journal."""
from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

from analysis.study_bundle import contract, document, load_slots
from analysis.study_execution import StudyExecutionLedger
from analysis.study_files import exact_file
from analysis.warmup_statistics import ROOT, require, sha
from jvm_optimizer.journal import Journal, canonical
from jvm_optimizer.runtime import EngineRuntime
from recovery.cpu_followup import BUNDLE, CONTINUATION, WAL
from recovery.timing_suffix import OUTPUT, SEAL, SuffixLedger
from recovery.timing_suffix_plan import EVIDENCE, PLAN as PREVIOUS_PLAN, same_job_except_image
from scripts.render_optimizer_job import render

FIRST = 8
PROBE = EVIDENCE / 'utc-projection-live-probe'
PLAN = EVIDENCE / 'phase-7-cpu-followup-utc-suffix-plan.json'
DRY_RUN = EVIDENCE / 'phase-7-cpu-followup-utc-suffix-dry-run.json'


def prepare() -> dict[str, Any]:
    slots = load_slots(BUNDLE)
    binding = document(CONTINUATION.read_bytes())['static']['original_binding']
    suffix_path = OUTPUT / 'execution.jsonl'
    fault_path = OUTPUT / '07/retained-fault.json'
    fault = document(fault_path.read_bytes())
    intent = document((PROBE / 'intent.json').read_bytes())
    require(fault['status'] == 'RETAINED_INVALID_MEASUREMENT' and fault['measurement_eligible'] is False
            and fault['wal_sha256'] == sha(suffix_path) == intent['suffix_wal_sha256']
            and sha(WAL) == intent['original_wal_sha256'], 'Historical WAL or fault differs')
    with Journal(WAL) as original, Journal(suffix_path) as suffix:
        require(bool(suffix.events), 'Missing slot-7 execution journal')
        history = StudyExecutionLedger(original, binding, contract(slots))
        ledger = SuffixLedger(suffix, history, sha(SEAL))
        current = ledger.current
        require(current is not None and len(ledger.states) == FIRST - 1 and current.ordinal == FIRST - 1
                and current.job_uid == fault['job_uid'] and current.phase == 'job_terminal'
                and current.fault is not None and current.terminal_outcome == 'Failed'
                and not current.safe_to_continue, 'Expected terminal slot-7 fault')
        prior_uids = [state.job_uid for state in ledger.states]

    imported = document((PROBE / 'image-import.json').read_bytes())
    runtime = document((PROBE / 'runtime-check.json').read_bytes())['runtime']
    observed = document((PROBE / 'verification.json').read_bytes())
    proof = document((PROBE / 'proof.json').read_bytes())
    archive = document((PROBE / 'roundtrip.json').read_bytes())
    image = imported['cluster_reference']
    expected_nodes = {'jvm-opt-control-plane', 'jvm-opt-worker', 'jvm-opt-worker2'}
    require(imported['status'] == 'PASS' and image == 'docker.io/library/jvm-opt-optimizer@' + imported['local_descriptor_id']
            and set(imported['nodes']) == expected_nodes
            and all(image in node['repo_digests'] for node in imported['nodes'].values()), 'Candidate CRI evidence differs')
    require(observed['status'] == proof['status'] == 'PASS' and proof['wal_sha_match'] is True
            and proof['audit']['outcome']['category'] == 'accepted'
            and observed['binding']['engine_runtime'] == runtime
            and runtime['source_sha256'] == EngineRuntime.discover().source_sha256
            and archive['archive_sha256'] == sha(PROBE / 'session.tar.gz')
            and document((PROBE / 'supplementary/audit.json').read_bytes())['status'] == 'PASS',
            'Candidate functional/archive audit differs')
    rows = []
    for slot in slots[FIRST - 1:]:
        manifest = render(slot.configuration, image=image, job=str(slot.job['metadata']['name']),
                          session=slot.run.session, mode='new', trials=1, scales=(1.0,))
        cm, job = manifest['items']
        require(canonical(cm) == canonical(slot.config_map)
                and same_job_except_image(slot.job, job, image), 'Candidate changes the frozen treatment')
        rows.append(dict(ordinal=slot.ordinal, session=slot.run.session, config_map=cm, job=job))
    sources = [BUNDLE, CONTINUATION, WAL, suffix_path, fault_path, PREVIOUS_PLAN, SEAL,
               *(PROBE / name for name in ('intent.json', 'proof.json', 'image-import.json', 'runtime-check.json',
                                         'verification.json', 'roundtrip.json', 'supplementary/audit.json'))]
    return dict(status='PREPARED_NOT_EXECUTION_READY', first_ordinal=FIRST, prior_job_uids=prior_uids,
                runner_image=image, runner_runtime=runtime, slots=rows,
                inputs_sha256={path.relative_to(ROOT).as_posix(): sha(path) for path in sources})


def main() -> None:
    plan = prepare()
    if PLAN.exists():
        require(PLAN.read_bytes() == canonical(plan) + b'\n', 'Existing plan differs')
    else:
        exact_file(PLAN, canonical(plan) + b'\n')
    kube = ['kubectl', '--kubeconfig', str(ROOT / 'artifacts/runtime/kubeconfig-kind.yaml'),
            '--context', 'kind-jvm-opt', '--request-timeout=15s', '-n', 'jvm-opt']
    objects = []
    for row in plan['slots']:
        for key in ('config_map', 'job'):
            obj = row[key]
            name = obj['metadata']['name']
            kind = obj['kind'].lower()
            existing = subprocess.run([*kube, 'get', kind, name, '--ignore-not-found', '-o', 'name'],
                                      capture_output=True, check=True, timeout=25)
            require(not existing.stdout.strip(), 'Planned object exists: ' + name)
            response = subprocess.run([*kube, 'create', '--dry-run=server', '-f', '-', '-o', 'json'],
                                      input=canonical(obj), capture_output=True, check=True, timeout=25)
            admitted = document(response.stdout)
            require(admitted['kind'] == obj['kind'] and admitted['metadata']['name'] == name,
                    'Server admitted an unexpected object')
            objects.append(dict(ordinal=row['ordinal'], kind=kind, name=name))
    exact_file(DRY_RUN, canonical(dict(status='PASS_SERVER_DRY_RUN_ONLY', plan_sha256=sha(PLAN), objects=objects)) + b'\n')
    print(f'{len(plan["slots"])} frozen treatments, {len(objects)} server dry-runs passed')


if __name__ == '__main__':
    main()
