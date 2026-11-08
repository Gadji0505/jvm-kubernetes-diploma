"""Prepare the original CPU treatments for the attested timing-repair runner."""
from __future__ import annotations

import argparse
import copy
import re
from pathlib import Path
from typing import Any, cast

from analysis.study_bundle import contract, document, load_slots
from analysis.study_execution import StudyExecutionLedger
from analysis.study_files import exact_file
from analysis.warmup_statistics import ROOT, require, sha
from jvm_optimizer.journal import Journal, canonical, mapping
from jvm_optimizer.runtime import EngineRuntime
from recovery.cpu_followup import BUNDLE, CONTINUATION, ORIGINAL, STATE, WAL
from scripts.render_optimizer_job import render


EVIDENCE = ROOT / 'docs/evidence'
IMPORT = EVIDENCE / 'timing-bracket-candidate-kind-import.json'
OFFLINE = EVIDENCE / 'timing-bracket-candidate-check.json'
PROBE = EVIDENCE / 'timing-bracket-live-probe'
PLAN = EVIDENCE / 'phase-7-cpu-followup-timing-suffix-plan.json'
INVALID_ORDINAL = 6


def same_job_except_image(old: dict[str, object], new: dict[str, object], image: str) -> bool:
    expected = copy.deepcopy(old)
    pod = mapping(mapping(mapping(expected['spec'], 'Job spec')['template'], 'template')['spec'], 'Pod spec')
    raw_containers = pod['containers']
    if not isinstance(raw_containers, list):
        raise ValueError('Missing runner')
    containers = cast(list[object], raw_containers)
    require(len(containers) == 1, 'One runner required')
    container = mapping(containers[0], 'runner')
    require(container['image'] != image, 'New pinned image must differ')
    container['image'] = image
    pod['containers'] = [container]
    return canonical(expected) == canonical(new)


def candidate_image() -> str:
    imported = document(IMPORT.read_bytes())
    offline = document(OFFLINE.read_bytes())
    probe = document((PROBE / 'proof.json').read_bytes())
    image = imported['cluster_reference']
    require(isinstance(image, str) and re.fullmatch(r'docker.io/library/jvm-opt-optimizer@sha256:[0-9a-f]{64}', image)
            is not None, 'Pinned candidate image required')
    require(imported['status'] == 'PASS' and offline['status'] == 'PASS_OFFLINE_CANDIDATE_ONLY'
            and imported['local_descriptor_id'] == offline['image_id'] == image.rsplit('@', 1)[1]
            and probe['status'] == 'PASS_FUNCTIONAL_ONLY' and probe['study_wal_sha256'] == sha(WAL),
            'Image or probe attestation differs')
    runtime = offline['runtime']
    observed = document((PROBE / 'session/verification.json').read_bytes())
    require(runtime == observed['binding']['engine_runtime']
            and runtime['source_sha256'] == EngineRuntime.discover().source_sha256,
            'Candidate source or actual runner runtime differs')
    require(all(image in node['repo_digests'] for node in imported['nodes'].values())
            and len(imported['nodes']) == 3, 'Candidate was not attested on all three nodes')
    for name, digest in probe['files_sha256'].items():
        path = (PROBE / name).resolve()
        require(path.is_relative_to(PROBE) and sha(path) == digest, 'Changed functional probe evidence: ' + name)
    return image


def prepare() -> dict[str, Any]:
    slots = load_slots(BUNDLE)
    original = document(CONTINUATION.read_bytes())['static']['original_binding']
    fault_path = STATE / '06/retained-fault.json'
    fault = document(fault_path.read_bytes())
    image = candidate_image()
    with Journal(WAL) as journal:
        ledger = StudyExecutionLedger(journal, original, contract(slots))
        state = ledger.current
        require(state is not None and len(ledger.states) == INVALID_ORDINAL and len(journal.events) == 61,
                'Unexpected execution frontier')
        if state is None:
            raise ValueError('Missing failed slot')
        require(state.phase == 'job_terminal' and state.terminal_outcome == 'Failed' and state.fault is not None
                and state.job_uid == fault['job_uid'] and fault['measurement_eligible'] is False
                and fault['wal_sha256'] == sha(WAL), 'Expected preserved slot-6 failure')
        require(all(s.phase == 'slot_audited' and s.safe_to_continue and s.fault is None
                    for s in ledger.states[:INVALID_ORDINAL - 1]), 'Previous valid slots were not audited')
        used_jobs = [s.job_uid for s in ledger.states]

    rows: list[dict[str, Any]] = []
    for slot in slots[INVALID_ORDINAL:]:
        manifest = render(slot.configuration, image=image, job=str(mapping(slot.job['metadata'], 'Job metadata')['name']),
                          session=slot.run.session, mode='new', trials=1, scales=(1.0,))
        raw_items = manifest['items']
        if not isinstance(raw_items, list):
            raise ValueError('Missing objects')
        items = cast(list[object], raw_items)
        require(len(items) == 2, 'Expected ConfigMap and Job')
        cm, job = (mapping(item, 'rendered object') for item in items)
        require(canonical(cm) == canonical(slot.config_map)
                and same_job_except_image(slot.job, job, image), 'Candidate changes the frozen treatment')
        rows.append(dict(ordinal=slot.ordinal, block=slot.run.block, session=slot.run.session,
                         warmup_s=slot.run.warmup_s, cpu_limit_m=slot.run.cpu_limit_m,
                         traffic_seed=slot.run.traffic_seed, config_map=cm, job=job))
    return dict(status='PREPARED_NOT_EXECUTION_READY', original_bundle_sha256=sha(BUNDLE),
                original_execution_seal_sha256=sha(ORIGINAL), original_continuation_seal_sha256=sha(CONTINUATION),
                stopped_wal_sha256=fault['wal_sha256'], stopped_wal_sequence=61,
                retained_fault_sha256=sha(fault_path), excluded_ordinal=INVALID_ORDINAL,
                prior_job_uids=used_jobs, runner_image=image, import_sha256=sha(IMPORT),
                offline_check_sha256=sha(OFFLINE), functional_probe_sha256=sha(PROBE / 'proof.json'),
                producer_sha256=sha(Path(__file__)), slots=rows,
                scope='Original treatments 7–20 with runner image substitution; no execution or audit status changes.')


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    plan = prepare()
    exact_file(PLAN, canonical(plan) + b'\n')
    print(f"{len(plan['slots'])} remaining treatments prepared; execution seal required", flush=True)


if __name__ == '__main__':
    main()
