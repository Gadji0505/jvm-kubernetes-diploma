"""Resume CPU slot 20 across the attested restart following slot 19."""
from __future__ import annotations

import argparse
import time
from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path

from analysis import execute_study as study
from analysis.study_bundle import document, load_slots
from analysis.study_execution import StudyExecutionLedger
from analysis.study_files import exact_file
from analysis.study_initialize import initialize_pair, run_module
from analysis.study_storage import capacity
from analysis.warmup_statistics import ROOT, require, sha
from jvm_optimizer.journal import Journal, canonical
from recovery.cpu_followup import BUNDLE
from recovery.utc_final import FINAL_SEAL, OUTPUT as PREVIOUS, FinalLedger
from recovery.utc_final_executor import recipe
from recovery.utc_restart import verify_cohort
from recovery.utc_suffix import OUTPUT as UTC_OUTPUT, SEAL, UtcSuffixLedger, historical_ledger, live_gate
from recovery.utc_suffix_plan import PLAN, PROBE
from scripts.execute_warmup import objects, observe

EVIDENCE = ROOT / 'docs/evidence'
BOUNDARY = EVIDENCE / 'utc-final-restart-boundary'
OUTPUT = EVIDENCE / 'phase-7-cpu-followup-slot20'
SOURCE = Path(__file__).resolve()


def verify_boundary(previous: FinalLedger, baseline: dict) -> tuple[dict, dict]:
    attestation = document((BOUNDARY / 'attestation.json').read_bytes())
    state = previous.current
    require(state is not None and state.ordinal == 19 and state.phase == 'slot_audited'
            and state.safe_to_continue and state.fault is None, 'Audited slot 19 required')
    audit_path = PREVIOUS / '19/audit.json'
    audit = document(audit_path.read_bytes())
    report_path = BOUNDARY / 'maintenance.json'
    recorded = document(report_path.read_bytes())
    event = previous.journal.events[-1]
    require(event['payload']['proof_sha256'] == sha(audit_path)
            and audit['primary_sha256'] == sha(PREVIOUS / '19/primary.json'), 'Slot-19 audit differs')
    with Journal(PREVIOUS / '19/session/operations.jsonl') as operations:
        measurement, = [e for e in operations.events if e['kind'] == 'controller_measurement']
    runtime = measurement['runtime_after']
    cohort = sorted([p['identity']['uid'], p['identity']['container_id'], p['identity']['jvm_run_id']]
                    for p in runtime['pods'])
    require(cohort == audit['window']['cohort'] == sorted(map(list, state.cohort)),
            'Audited slot-19 cohort differs')
    require(recorded['baseline'] == baseline, 'Restarted baseline differs')
    expected = dict(status='VERIFIED_RESTART_BOUNDARY_REQUIRES_LIVE_REATTESTATION', first_ordinal=20,
                    previous_audit_sha256=sha(audit_path), previous_wal_sha256=sha(previous.journal.path),
                    maintenance_sha256=sha(report_path), previous_wal_sequence=len(previous.journal.events),
                    previous_cohort=cohort, restarted_cohort=verify_cohort(recorded, runtime))
    require(attestation == expected and expected['previous_wal_sequence'] == 11, 'Restart attestation differs')
    return attestation, runtime


class Slot20Ledger(StudyExecutionLedger):
    def __init__(self, journal: Journal, previous: FinalLedger, gate: Path) -> None:
        self.journal, self.contract = journal, previous.contract
        self.states, self.sessions = previous.states, previous.sessions
        require(len(self.states) == 19, 'Exactly nineteen historical slots required')
        header = dict(kind='slot20_restart_bound', schema=1, first_ordinal=20,
                      previous_wal_sha256=sha(previous.journal.path), previous_seal_sha256=sha(FINAL_SEAL),
                      attestation_sha256=sha(BOUNDARY / 'attestation.json'), gate_sha256=sha(gate),
                      executor_sha256=sha(SOURCE), binding=dict(previous.journal.events[0]['binding']))
        if not journal.events:
            journal.append(header)
        require(canonical(journal.events[0]) == canonical(header), 'Slot-20 restart binding differs')
        for event in journal.events[1:]:
            self.states = self._apply(event)

    def _apply(self, event: dict) -> tuple:
        require(event.get('ordinal') == 20, 'Only slot 20 is writable')
        return super()._apply(event)


def capture(directory: Path, storage: Path, runtime: dict, attestation: dict,
            nodes: dict, baseline: dict, rate: int) -> None:
    require(live_gate(20) == nodes, 'Slot-20 runtime or pinned images changed')
    directory.mkdir()
    report_path = directory / 'maintenance.json'
    run_module('analysis.study_preflight',
               ['--policy', str(BOUNDARY / 'policy-20.json'), '--expected-policy',
                str(BOUNDARY / 'policy-19.json'), '--maintenance', '--report', str(report_path)],
               directory / 'maintenance.log')
    report = document(report_path.read_bytes())
    require(report['baseline'] == baseline
            and verify_cohort(report, runtime) == attestation['restarted_cohort'],
            'Live cohort differs from the attested restart')
    require(live_gate(20) == nodes, 'Slot-20 isolation or pinned images changed during capture')
    space = directory / 'capacity.json'
    capacity(space, storage, 20, observed_bytes_per_arrival=rate)
    exact_file(directory / 'proof.json', canonical(dict(
        status='PASS_LIVE_RESTART_PREREQUISITES', at=time.time(), first_ordinal=20,
        attestation_sha256=sha(BOUNDARY / 'attestation.json'), node_images=nodes,
        maintenance_sha256=sha(report_path), capacity_sha256=sha(space))) + b'\n')


def run(mode: str, storage: Path, seconds: int) -> str:
    sealed = document(FINAL_SEAL.read_bytes())
    historical_recipe = recipe()
    del historical_recipe[SOURCE.relative_to(ROOT).as_posix()]
    require(historical_recipe == sealed['files_sha256'], 'Historical final execution recipe changed')
    sealed_live = ROOT / sealed['live_proof'] / 'proof.json'
    require(sha(sealed_live) == sealed['live_proof_sha256'], 'Sealed live proof changed')
    nodes = document(sealed_live.read_bytes())['node_images']
    original = load_slots(BUNDLE)
    for number in (19, 20):
        require((BOUNDARY / f'policy-{number}.json').read_bytes() ==
                original[number - 1].configuration.canonical_bytes + b'\n', 'Frozen slot policy differs')
    rows = {row['ordinal']: row for row in document(PLAN.read_bytes())['slots']}
    slots = tuple(replace(slot, job=rows[slot.ordinal]['job'], config_map=rows[slot.ordinal]['config_map'])
                  if slot.ordinal in rows else slot for slot in original)
    slot = slots[19]
    baseline = original[18].configuration.execution.controller.baseline.to_dict()
    wal = OUTPUT / 'execution.jsonl'
    if mode != 'verify':
        OUTPUT.mkdir(exist_ok=True)
    with historical_ledger() as old, Journal(UTC_OUTPUT / 'execution.jsonl') as utc_wal, \
            Journal(PREVIOUS / 'execution.jsonl') as previous_wal, \
            (nullcontext() if mode == 'verify' else Journal(wal)) as journal:
        utc = UtcSuffixLedger(utc_wal, old, sha(SEAL))
        previous = FinalLedger(previous_wal, utc, sha(FINAL_SEAL))
        attestation, runtime = verify_boundary(previous, baseline)
        if mode == 'verify':
            return 'VERIFIED_SLOT20_HISTORICAL_BOUNDARY'
        require(journal is not None, 'Slot-20 journal not available')
        binding = OUTPUT / 'live-binding.json'
        pending = len(journal.events) <= 1
        if pending:
            require(mode == 'run', 'No slot-20 fault to reconcile')
            rate = study.prior_checks(PREVIOUS, previous, slots, first_ordinal=19)
            gate_directory = OUTPUT / 'live' / str(time.time_ns())
            gate_directory.parent.mkdir(exist_ok=True)
            capture(gate_directory, storage, runtime, attestation, nodes, baseline, rate)
            if not binding.exists():
                require(not journal.events, 'Live binding missing for existing journal')
                exact_file(binding, canonical(dict(gate=gate_directory.name)) + b'\n')
        locator = document(binding.read_bytes())['gate']
        require(isinstance(locator, str) and locator.isascii() and locator.isdecimal(), 'Invalid gate directory')
        live = OUTPUT / 'live' / locator
        gate = live / 'proof.json'
        proof = document(gate.read_bytes())
        require(proof['first_ordinal'] == 20 and proof['status'] == 'PASS_LIVE_RESTART_PREREQUISITES'
                and proof['attestation_sha256'] == sha(BOUNDARY / 'attestation.json')
                and proof['node_images'] == nodes and proof['maintenance_sha256'] == sha(live / 'maintenance.json')
                and proof['capacity_sha256'] == sha(live / 'capacity.json'), 'Fresh restart proof differs')
        ledger = Slot20Ledger(journal, previous, gate)
        if pending:
            ledger.record('initialization_requested', dict(session=slot.run.session))
        state = ledger.current
        require(state is not None and state.ordinal == 20, 'Missing slot-20 state')
        if state.phase == 'slot_audited':
            require(state.safe_to_continue and state.fault is None, 'Terminal audit failed')
            return 'FINAL_SERIES_AUDITED'
        directory = OUTPUT / '20'
        if mode == 'reconcile':
            study.reconcile_fault(OUTPUT, slot, ledger)
            return 'RECONCILED'
        require(state.fault is None, 'Reconcile the recorded slot-20 fault first')
        directory.mkdir(exist_ok=True)
        try:
            if state.phase == 'initialization_requested':
                initial = directory / 'initial-policy.json'
                exact_file(initial, original[18].configuration.canonical_bytes + b'\n')
                initialize_pair(BUNDLE, 20, initial, directory / 'initialization', ledger)
            state = ledger.current
            require(state is not None, 'Missing slot-20 state after initialization')
            if state.phase not in ('job_receipt', 'job_terminal'):
                objects(slot, directory, ledger)
            state = ledger.current
            if state is not None and state.phase == 'job_receipt' and not observe(slot, directory, ledger, seconds):
                return 'LIVE_SAME_UID_RESUME'
            study.finish_audit(slot, directory, ledger, runtime_evidence=PROBE / 'runtime-check.json',
                               image_provenance=PROBE / 'image-import.json', require_clock=True)
            return 'SLOT_AUDITED'
        except Exception as error:
            if ledger.current is not None and ledger.current.fault is None:
                ledger.record('execution_fault', dict(reason=f'{type(error).__name__}: {error}'))
            raise


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('verify', 'run', 'reconcile'))
    parser.add_argument('--docker-storage', required=True, type=Path)
    parser.add_argument('--observe-seconds', type=int, default=1200)
    args = parser.parse_args()
    require(1 <= args.observe_seconds <= 7200, 'Bounded observation required')
    print(run(args.mode, args.docker_storage, args.observe_seconds), flush=True)
