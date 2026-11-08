"""Resume the sealed CPU study after its recorded slot-2 host interruption."""
from __future__ import annotations

import argparse
import hashlib
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from analysis import execute_study as frozen
from analysis.study_bundle import StudySlot, contract, document, load_slots
from analysis.study_execution import StudyExecutionLedger
from analysis.study_files import exact_file
from analysis.study_initialize import initialize_pair, run_module
from analysis.study_storage import capacity
from analysis.warmup_statistics import ROOT, require, sha
from jvm_optimizer.journal import Journal, canonical
from scripts.execute_warmup import get, objects, observe
from scripts.warmup_job_control import reconcile


EVIDENCE = ROOT / 'docs/evidence'
STATE = EVIDENCE / 'phase-7-cpu-followup'
BUNDLE = EVIDENCE / 'phase-7-cpu-followup-prepared.zip'
ORIGINAL = EVIDENCE / 'phase-7-cpu-followup-execution-seal.json'
INTERRUPTION = EVIDENCE / 'phase-7-cpu-followup-resume-2026-11-08.json'
CONTINUATION = EVIDENCE / 'phase-7-cpu-followup-continuation-seal.json'
WAL = STATE / 'execution.jsonl'
BOUNDARY = 2
PREFIX_EVENTS = 21


def dependency_change(recorded: dict[str, Any], current: dict[str, Any]) -> dict[str, str]:
    """Allow exactly one attested field to differ at this interruption."""
    recorded, current = document(canonical(recorded)), document(canonical(current))
    before = recorded['host_runtime'].pop('dependencies_sha256')
    after = current['host_runtime'].pop('dependencies_sha256')
    require(recorded == current, 'Continuation changes more than installed host dependency bytes')
    require(isinstance(before, str) and isinstance(after, str) and before != after,
            'A specific new host dependency digest is required')
    return {'before': before, 'after': after}


def prefix_sha(raw: bytes) -> str:
    lines = raw.splitlines(keepends=True)[:PREFIX_EVENTS]
    require(len(lines) == PREFIX_EVENTS and lines[-1].endswith(b'\n'), 'Missing original WAL prefix')
    return hashlib.sha256(b''.join(lines)).hexdigest()


def provenance() -> tuple[dict[str, str], dict[str, Any]]:
    original = document(ORIGINAL.read_bytes())
    interruption = document(INTERRUPTION.read_bytes())
    require(original['status'] == frozen.FROZEN
            and sha(ORIGINAL) == interruption['seal_sha256']
            and prefix_sha(WAL.read_bytes()) == interruption['wal_prefix_sha256'],
            'Original seal or audited WAL prefix changed')
    runtime_recipe = frozen.recipe(BUNDLE)
    change = dependency_change(original['recipe'], runtime_recipe)
    require(change['before'] == interruption['recorded_host_dependencies_sha256']
            and change['after'] == interruption['bundled_host_dependencies_sha256'],
            'Host runtime differs from the observed recovery candidate')
    binding = dict(archive_sha256=sha(BUNDLE), protocol_sha256=sha(ROOT / 'docs/cpu-followup-protocol.md'),
                   controller_sha256=sha(Path(frozen.__file__)), runtime_sha256=sha(frozen.RUNTIME),
                   execution_seal_sha256=sha(ORIGINAL))
    static = dict(schema=1, status='FROZEN_BEFORE_CONTINUATION', next_ordinal=BOUNDARY + 1,
                  original_binding=binding, host_dependencies=change, host_runtime=runtime_recipe['host_runtime'],
                  wal_prefix_sha256=interruption['wal_prefix_sha256'], interruption_sha256=sha(INTERRUPTION),
                  continuation_source_sha256=sha(Path(__file__)))
    return binding, static


def maintenance(slots: tuple[StudySlot, ...], ledger: StudyExecutionLedger) -> dict[str, Any]:
    """Recheck the real restarted baseline and pinned runner before the first rollout."""
    state = ledger.current
    require(state is not None and state.ordinal == BOUNDARY and state.phase == 'slot_audited',
            'Continuation must begin after audited slot 2')
    if state is None:
        raise ValueError('Missing predecessor')
    previous, upcoming = slots[BOUNDARY - 1:BOUNDARY + 1]
    terminal = reconcile(previous.job, get('job', frozen.job_name(previous)), recorded_uid=state.job_uid,
                         create_intent=True, create_attempted=True)
    require(terminal.action == 'terminal' and terminal.outcome == state.terminal_outcome,
            'Previous terminal Job identity/spec/outcome changed')
    for slot in slots[BOUNDARY:]:
        require(get('job', frozen.job_name(slot)) is None
                and get('configmap', frozen.config_map_name(slot)) is None, 'Unrecorded future study object exists')

    original = document(ORIGINAL.read_bytes())
    for node, attested in original['node_images'].items():
        result = subprocess.run(['docker', 'exec', node, 'crictl', 'inspecti', frozen.IMAGE],
                                capture_output=True, check=True, timeout=25,
                                creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0)
        image = document(result.stdout)['status']
        require(image['id'] == attested['id'] and frozen.IMAGE in image['repoDigests'],
                'Pinned runner image changed on ' + node)

    with tempfile.TemporaryDirectory(prefix='cpu-continuation-', dir=ROOT / 'artifacts/runtime') as temporary:
        scratch = Path(temporary)
        policy, baseline, report = (scratch / name for name in ('policy.json', 'baseline.json', 'report.json'))
        exact_file(policy, upcoming.configuration.canonical_bytes + b'\n')
        exact_file(baseline, previous.configuration.canonical_bytes + b'\n')
        run_module('analysis.study_preflight', ['--policy', str(policy), '--expected-policy', str(baseline),
                   '--maintenance', '--report', str(report)], scratch / 'preflight.log')
        captured = document(report.read_bytes())

    require(captured['status'] == 'PASS_MAINTENANCE_ONLY' and captured['measurement_eligible'] is False,
            'Expected maintenance-only baseline')
    after = captured['evidence']['after']
    interrupted = document(INTERRUPTION.read_bytes())
    require(after['deployment_uid'] == interrupted['deployment_uid']
            and state.job_uid == interrupted['previous_job_uid'], 'Recovery deployment or Job UID differs')
    cohort = sorted((pod['identity']['uid'], pod['identity']['container_id'], pod['identity']['jvm_run_id'],
                     pod['restarts']) for pod in after['pods'])
    require({row[0] for row in cohort} == {row[0] for row in state.cohort}
            and all(row[3] > 0 for row in cohort)
            and all(tuple(row[:3]) not in state.cohort for row in cohort), 'Expected same Pods with restarted JVMs')
    nodes = captured['evidence']['inventory_after']['nodes']['items']
    return document(canonical(dict(deployment_uid=after['deployment_uid'], generation=after['deployment_generation'],
        previous_job_uid=state.job_uid, previous_job_outcome=state.terminal_outcome, baseline=captured['baseline'],
        cohort=cohort, kernel=captured['evidence']['kernel'], nodes={node['metadata']['name']: {
            key: node['status']['nodeInfo'][key] for key in ('bootID', 'kernelVersion', 'kubeletVersion', 'containerRuntimeVersion')
        } for node in nodes})))


def run(mode: str, docker_storage: Path, seconds: int) -> str:
    with Journal(WAL) as journal:
        binding, static = provenance()
        slots = load_slots(BUNDLE)
        ledger = StudyExecutionLedger(journal, binding, contract(slots))
        state = ledger.current
        if state is None or state.ordinal < BOUNDARY:
            raise ValueError('Missing audited predecessor')
        if mode == 'seal':
            require(not CONTINUATION.exists(), 'Continuation seal already exists')
            require(len(journal.events) == PREFIX_EVENTS and state.safe_to_continue and state.fault is None,
                    'Recovery boundary already advanced or faulted')
            rate = frozen.prior_checks(STATE, ledger, slots)
            frozen.archival_prerequisite()
            capacity(STATE / f'capacity-continuation-{time.time_ns()}.json', docker_storage, BOUNDARY + 1,
                     observed_bytes_per_arrival=rate)
            snapshot = maintenance(slots, ledger)
            exact_file(CONTINUATION, canonical(dict(static=static, maintenance=snapshot, at=time.time())) + b'\n')
            return 'CONTINUATION_SEALED_NO_MEASUREMENT'

        sealed = document(CONTINUATION.read_bytes())
        require(canonical(sealed['static']) == canonical(static), 'Continuation seal or current runtime differs')
        seal_sha = sha(CONTINUATION)
        for prior in ledger.states[BOUNDARY:]:
            receipt = STATE / f'{prior.ordinal:02}' / 'continuation-binding.json'
            if prior.phase == 'initialization_requested' and not receipt.exists():
                continue
            require(document(receipt.read_bytes()) == dict(ordinal=prior.ordinal, session=prior.session,
                    continuation_seal_sha256=seal_sha), 'Existing slot belongs to another continuation seal')
        if mode == 'reconcile':
            require(state.ordinal > BOUNDARY, 'Original audited slot cannot be reconciled here')
            frozen.reconcile_fault(STATE, slots[state.ordinal - 1], ledger)
            return 'RECONCILED_NO_WRITE'
        require(state.fault is None, 'Retained fault requires explicit evidenced remediation')
        if state.phase == 'slot_audited':
            ordinal = state.ordinal + 1
            if ordinal > len(slots):
                return 'ALL20_AUDITED_RESEARCH_GOAL_STILL_INCOMPLETE'
            rate = frozen.prior_checks(STATE, ledger, slots)
            if state.ordinal == BOUNDARY:
                require(maintenance(slots, ledger) == sealed['maintenance'],
                        'Maintenance cohort or environment changed after continuation seal')
            else:
                frozen.guard_previous_cohort(ledger)
            frozen.archival_prerequisite()
            capacity(STATE / f'capacity-{ordinal:02}-{time.time_ns()}.json', docker_storage, ordinal,
                     observed_bytes_per_arrival=rate)
            ledger.record('initialization_requested', dict(session=slots[ordinal - 1].run.session))

        state = ledger.current
        if state is None or state.ordinal <= BOUNDARY:
            raise ValueError('Missing continuation slot')
        slot = slots[state.ordinal - 1]
        directory = STATE / f'{state.ordinal:02}'
        try:
            directory.mkdir(exist_ok=True)
            exact_file(directory / 'continuation-binding.json', canonical(dict(
                ordinal=state.ordinal, session=state.session, continuation_seal_sha256=seal_sha)) + b'\n')
            if state.phase == 'initialization_requested':
                initial = STATE / f'initial-input-{state.ordinal:02}.json'
                exact_file(initial, slots[state.ordinal - 2].configuration.canonical_bytes + b'\n')
                initialize_pair(BUNDLE, state.ordinal, initial, directory / 'initialization', ledger)
            state = ledger.current
            if state is None:
                raise ValueError('Missing initialized slot')
            if state.phase not in ('job_receipt', 'job_terminal'):
                objects(slot, directory, ledger)
            state = ledger.current
            if state is not None and state.phase == 'job_receipt' and not observe(slot, directory, ledger, seconds):
                return 'LIVE_SAME_UID_RESUME'
            state = ledger.current
            require(state is not None and state.phase == 'job_terminal', 'Terminal continuation slot required')
            frozen.finish_audit(slot, directory, ledger)
            return 'SLOT_AUDITED'
        except Exception as error:
            if ledger.current is not None and ledger.current.fault is None:
                ledger.record('execution_fault', dict(reason=type(error).__name__ + ': ' + str(error)))
            raise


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
