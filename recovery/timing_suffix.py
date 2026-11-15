"""Run slots 7–20 in a separate WAL bound to the retained slot-6 failure."""
from __future__ import annotations

import argparse
import subprocess
import tempfile
import time
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any

from analysis import execute_study as study
from analysis.study_bundle import StudySlot, contract, document, load_slots
from analysis.study_execution import StudyExecutionLedger
from analysis.study_files import exact_file
from analysis.study_initialize import initialize_pair, run_module
from analysis.study_preflight import inventory, isolated
from analysis.study_storage import capacity, verify_archive
from analysis.warmup_statistics import ROOT, require, sha
from jvm_optimizer.journal import Journal, canonical
from jvm_optimizer.runtime import EngineRuntime
from recovery.cpu_followup import BUNDLE, CONTINUATION, STATE, WAL
from recovery.timing_suffix_plan import EVIDENCE, IMPORT, INVALID_ORDINAL, OFFLINE, PLAN, PROBE, prepare
from scripts.execute_warmup import get, objects, observe
from scripts.warmup_execution_ledger import STAGES, State, stamp
from scripts.warmup_job_control import reconcile, verify_config_map


OUTPUT = EVIDENCE / 'phase-7-cpu-followup-timing-suffix'
PREVIOUS_SEAL = EVIDENCE / 'phase-7-cpu-followup-timing-suffix-execution-seal.json'
MAINTENANCE = EVIDENCE / 'timing-suffix-maintenance-2026-11-15.json'
SEAL = EVIDENCE / 'phase-7-cpu-followup-timing-suffix-reattested-seal.json'
DRY_RUN = EVIDENCE / 'phase-7-cpu-followup-timing-suffix-dry-run.json'
FAULT = STATE / '06/retained-fault.json'
FIRST = INVALID_ORDINAL + 1


class SuffixLedger(StudyExecutionLedger):
    """Replay only new events; the historical states stay byte-bound and intact."""

    def __init__(self, journal: Journal, original: StudyExecutionLedger, seal_sha: str) -> None:
        self.journal, self.contract = journal, original.contract
        self.states, self.sessions = original.states, original.sessions
        previous = self.current
        require(previous is not None and previous.ordinal == INVALID_ORDINAL and previous.phase == 'job_terminal'
                and previous.terminal_outcome == 'Failed' and previous.fault is not None
                and not previous.safe_to_continue, 'Retained fault boundary required')
        header: dict[str, object] = dict(kind='timing_suffix_bound', schema=1, first_ordinal=FIRST,
            historical_wal_sha256=sha(original.journal.path), retained_fault_sha256=sha(FAULT),
            execution_seal_sha256=seal_sha, plan_sha256=sha(PLAN), binding=dict(archive_sha256=sha(BUNDLE)))
        if not journal.events:
            journal.append(header)
        require(canonical(journal.events[0]) == canonical(header), 'Suffix WAL binding differs')
        for event in journal.events[1:]:
            self.states = self._apply(event)

    def _apply(self, event: dict[str, object]) -> tuple[State, ...]:
        ordinal = event.get('ordinal')
        require(type(ordinal) is int and ordinal >= FIRST, 'Historical slots are immutable')
        if len(self.states) == INVALID_ORDINAL:
            require(set(event) == {'kind', 'ordinal', 'at', 'payload'} and event['kind'] == STAGES[0]
                    and ordinal == FIRST and event['payload'] == {'session': self.sessions[FIRST - 1]},
                    'Suffix must start at the next frozen slot')
            stamp(event['at'])
            return (*self.states, State(FIRST, self.sessions[FIRST - 1], STAGES[0]))
        return super()._apply(event)


def inputs() -> tuple[dict[str, Any], tuple[StudySlot, ...], dict[str, Any]]:
    plan = document(PLAN.read_bytes())
    require(canonical(plan) == canonical(prepare()), 'Prepared timing suffix changed')
    dry = document(DRY_RUN.read_bytes())
    expected_dry = [dict(ordinal=row['ordinal'], name=row[key]['metadata']['name'], kind=kind)
                    for row in plan['slots'] for kind, key in (('configmap', 'config_map'), ('job', 'job'))]
    require(dry['status'] == 'PASS_SERVER_DRY_RUN_ONLY' and dry['plan_sha256'] == sha(PLAN)
            and dry['objects'] == expected_dry, 'Missing server dry-run proof')
    original = load_slots(BUNDLE)
    slots = (*original[:INVALID_ORDINAL], *(replace(original[index],
            config_map=row['config_map'], job=row['job'])
        for index, row in enumerate(plan['slots'], start=INVALID_ORDINAL)))
    code = sorted(p for directory in ('analysis', 'recovery', 'scripts', 'src/optimizer-engine', 'src/load-generator')
                  for p in (ROOT / directory).rglob('*.py'))
    files = [PLAN, DRY_RUN, WAL, FAULT, BUNDLE, CONTINUATION, IMPORT, OFFLINE, PROBE / 'proof.json',
             PREVIOUS_SEAL, MAINTENANCE,
             ROOT / 'docs/cpu-followup-protocol.md', ROOT / 'docs/timing-bracket-repair.md',
             EVIDENCE / 'phase-7-cpu-followup-execution-seal.json',
             EVIDENCE / 'phase-6-oom-target-import.json', study.PREREQUISITE,
             EVIDENCE / 'phase-7-study-storage-roundtrip.tar.gz']
    static = dict(schema=1, status='FROZEN_BEFORE_TIMING_SUFFIX', first_ordinal=FIRST,
                  files_sha256={p.relative_to(ROOT).as_posix(): sha(p) for p in [*code, *files]},
                  host_runtime=asdict(EngineRuntime.discover()), runner_image=plan['runner_image'])
    return plan, slots, static


def retained_failure(original: StudyExecutionLedger, slot: StudySlot) -> None:
    fault = document(FAULT.read_bytes())
    files = {'job_terminal_sha256': STATE / '06/job-terminal.json',
             'verification_sha256': STATE / '06/session/verification.json',
             'operations_sha256': STATE / '06/session/operations.jsonl',
             'archive_proof_sha256': STATE / '06/archive/roundtrip.json'}
    require(fault['status'] == 'RETAINED_INVALID_MEASUREMENT' and fault['measurement_eligible'] is False
            and fault['wal_sha256'] == sha(WAL) and all(sha(path) == fault[key] for key, path in files.items()),
            'Retained slot-6 proof differs')
    archived = verify_archive(STATE / '06/session', STATE / '06/archive', slot.run.session)
    require(archived['archive_sha256'] == fault['archive_sha256'], 'Invalid slot archive differs')
    old = original.current
    require(old is not None and old.job_uid == fault['job_uid'], 'Failed Job UID changed')
    actual = reconcile(slot.job, get('job', study.job_name(slot)), recorded_uid=fault['job_uid'],
                       create_intent=True, create_attempted=True)
    require(actual.action == 'terminal' and actual.outcome == 'Failed', 'Historical Job is no longer terminal')
    cm = get('configmap', study.config_map_name(slot))
    if cm is None or old is None:
        raise ValueError('Historical ConfigMap unavailable')
    verify_config_map(slot.config_map, cm, old.config_map_uid)


def live_gate(ledger: StudyExecutionLedger, slots: tuple[StudySlot, ...], image: str) -> dict[str, str]:
    isolated(inventory())
    if len(ledger.states) == INVALID_ORDINAL:
        validate_maintenance(slots)
    else:
        study.guard_previous_cohort(ledger)
    for slot in slots[len(ledger.states):]:
        require(get('job', study.job_name(slot)) is None and get('configmap', study.config_map_name(slot)) is None,
                'Future Job or ConfigMap already exists')
    attested = document(IMPORT.read_bytes())['nodes']
    checked: dict[str, str] = {}
    for node, wanted in attested.items():
        result = subprocess.run(['docker', 'exec', node, 'crictl', 'inspecti', image],
                                capture_output=True, check=True, timeout=25)
        current = document(result.stdout)['status']
        require(current['id'] == wanted['id'] and image in current['repoDigests'],
                'Pinned runner differs on ' + node)
        checked[node] = current['id']
    return checked


def validate_maintenance(slots: tuple[StudySlot, ...]) -> None:
    expected = document(MAINTENANCE.read_bytes())
    require(expected['seal_sha256'] == sha(PREVIOUS_SEAL) and expected['historical_wal_sha256'] == sha(WAL)
            and expected['observed_dependencies_sha256'] == EngineRuntime.discover().dependencies_sha256,
            'Recorded maintenance provenance differs')
    with tempfile.TemporaryDirectory(dir=ROOT / 'artifacts/runtime') as temporary:
        scratch = Path(temporary)
        previous = scratch / 'previous.json'
        next_policy = scratch / 'next.json'
        report = scratch / 'report.json'
        exact_file(previous, slots[INVALID_ORDINAL - 1].configuration.canonical_bytes)
        exact_file(next_policy, slots[FIRST - 1].configuration.canonical_bytes)
        run_module('analysis.study_preflight', ['--policy', str(next_policy), '--expected-policy', str(previous),
                    '--maintenance', '--report', str(report)], scratch / 'preflight.log')
        actual = document(report.read_bytes())
    fields = ('uid', 'container_id', 'restarts')
    require(actual['status'] == 'PASS_MAINTENANCE_ONLY' and actual['measurement_eligible'] is False
            and actual['deployment_uid'] == expected['deployment_uid']
            and sorted(tuple(p[k] for k in fields) for p in actual['pods'])
            == sorted(tuple(p[k] for k in fields) for p in expected['pods']), 'Maintenance cohort changed')


def execute_slot(ledger: SuffixLedger, slot: StudySlot, seconds: int) -> str:
    state = ledger.current
    if state is None or state.ordinal != slot.ordinal:
        raise ValueError('Expected active suffix slot')
    directory = OUTPUT / f'{slot.ordinal:02}'
    try:
        directory.mkdir(exist_ok=True)
        exact_file(directory / 'suffix-binding.json', canonical(dict(
            ordinal=slot.ordinal, session=slot.run.session, execution_seal_sha256=sha(SEAL))) + b'\n')
        if state.phase == 'initialization_requested':
            predecessor = load_slots(BUNDLE)[slot.ordinal - 2]
            initial = OUTPUT / f'initial-input-{slot.ordinal:02}.json'
            exact_file(initial, predecessor.configuration.canonical_bytes + b'\n')
            initialize_pair(BUNDLE, slot.ordinal, initial, directory / 'initialization', ledger)
        state = ledger.current
        if state is None:
            raise ValueError('Missing initialized state')
        if state.phase not in ('job_receipt', 'job_terminal'):
            objects(slot, directory, ledger)
        state = ledger.current
        if state is not None and state.phase == 'job_receipt' and not observe(slot, directory, ledger, seconds):
            return 'LIVE_SAME_UID_RESUME'
        study.finish_audit(slot, directory, ledger, runtime_evidence=OFFLINE, image_provenance=IMPORT,
                           require_clock=True)
        return 'SLOT_AUDITED'
    except Exception as error:
        if ledger.current is not None and ledger.current.fault is None:
            ledger.record('execution_fault', dict(reason=type(error).__name__ + ': ' + str(error)))
        raise


def run(mode: str, docker_storage: Path, seconds: int) -> str:
    plan, slots, static = inputs()
    binding = document(CONTINUATION.read_bytes())['static']['original_binding']
    OUTPUT.mkdir(exist_ok=True)
    with Journal(WAL) as old_journal, Journal(OUTPUT / 'execution.jsonl') as journal:
        require(sha(WAL) == plan['stopped_wal_sha256'], 'Historical WAL changed after plan validation')
        original = StudyExecutionLedger(old_journal, binding, contract(slots))
        image = plan['runner_image']
        if mode == 'seal':
            require(not SEAL.exists() and not journal.events, 'Timing suffix already sealed or initialized')
            retained_failure(original, slots[INVALID_ORDINAL - 1])
            rate = study.prior_checks(STATE, original, slots)
            study.archival_prerequisite()
            space = OUTPUT / f'capacity-seal-{time.time_ns()}.json'
            capacity(space, docker_storage, FIRST, observed_bytes_per_arrival=rate)
            nodes = live_gate(original, slots, image)
            exact_file(SEAL, canonical(dict(static=static, node_images=nodes, capacity=space.name,
                                            capacity_sha256=sha(space), at=time.time())) + b'\n')
            return 'TIMING_SUFFIX_SEALED_NO_MEASUREMENT'
        sealed = document(SEAL.read_bytes())
        require(canonical(sealed['static']) == canonical(static), 'Suffix seal or current recipe differs')
        space = (OUTPUT / sealed['capacity']).resolve()
        require(space.parent == OUTPUT and sha(space) == sealed['capacity_sha256'], 'Sealed capacity proof differs')
        ledger = SuffixLedger(journal, original, sha(SEAL))
        for recorded in ledger.states[INVALID_ORDINAL:]:
            receipt = OUTPUT / f'{recorded.ordinal:02}' / 'suffix-binding.json'
            if recorded.phase == 'initialization_requested' and not receipt.exists():
                continue
            require(document(receipt.read_bytes()) == dict(ordinal=recorded.ordinal, session=recorded.session,
                    execution_seal_sha256=sha(SEAL)), 'Existing slot belongs to another execution seal')
        state = ledger.current
        if state is None:
            raise ValueError('Missing timing suffix state')
        if mode == 'reconcile':
            require(state.ordinal >= FIRST, 'Historical fault cannot be remediated in suffix')
            study.reconcile_fault(OUTPUT, slots[state.ordinal - 1], ledger)
            return 'RECONCILED_NO_WRITE'
        if state.ordinal == INVALID_ORDINAL or state.phase == 'slot_audited':
            require(state.ordinal == INVALID_ORDINAL or (state.safe_to_continue and state.fault is None),
                    'Previous suffix slot did not pass audit')
            ordinal = state.ordinal + 1
            if ordinal > len(slots):
                return 'TIMING_SUFFIX_AUDITED_RESEARCH_GOAL_STILL_INCOMPLETE'
            retained_failure(original, slots[INVALID_ORDINAL - 1])
            rate = max(study.prior_checks(STATE, original, slots),
                       study.prior_checks(OUTPUT, ledger, slots, first_ordinal=FIRST))
            require(live_gate(ledger, slots, image) == sealed['node_images'], 'Sealed node images changed')
            capacity(OUTPUT / f'capacity-{ordinal:02}-{time.time_ns()}.json', docker_storage,
                     ordinal, observed_bytes_per_arrival=rate)
            state = ledger.record(STAGES[0], dict(session=slots[ordinal - 1].run.session))
        require(state.fault is None, 'Retained suffix fault requires explicit remediation')
        return execute_slot(ledger, slots[state.ordinal - 1], seconds)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('seal', 'run', 'reconcile'))
    parser.add_argument('--docker-storage', type=Path, required=True)
    parser.add_argument('--observe-seconds', type=int, default=1200)
    args = parser.parse_args()
    require(1 <= args.observe_seconds <= 7200, 'Bounded observation required')
    print(run(args.mode, args.docker_storage, args.observe_seconds), flush=True)


if __name__ == '__main__':
    main()
