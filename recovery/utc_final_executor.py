"""Seal and execute CPU slots 19–20 after verified host restart."""
from __future__ import annotations

import argparse
import time
from dataclasses import replace
from pathlib import Path

from analysis import execute_study as study
from analysis.study_bundle import document, load_slots
from analysis.study_files import exact_file
from analysis.study_initialize import initialize_pair
from analysis.study_storage import capacity
from analysis.warmup_statistics import ROOT, require, sha
from jvm_optimizer.journal import Journal, canonical
from recovery.cpu_followup import BUNDLE
from recovery.utc_final import FINAL_SEAL, LIVE, OUTPUT, FinalLedger, verify_live_package
from recovery.utc_restart import ATTESTATION
from recovery.utc_restart_gate import capture, verify_current
from recovery.utc_suffix import OUTPUT as PREVIOUS_OUTPUT, SEAL, UtcSuffixLedger, historical_ledger, live_gate
from recovery.utc_suffix_plan import PLAN, PROBE
from scripts.execute_warmup import objects, observe


def recipe():
    verify_live_package()
    paths = [FINAL_SEAL.parent / 'utc-suffix-restart-attestation.json', PLAN, SEAL, BUNDLE,
             LIVE / 'proof.json', LIVE / 'maintenance.json', LIVE / 'capacity.json',
             PREVIOUS_OUTPUT / 'execution.jsonl']
    paths.extend(p for folder in ('analysis', 'recovery', 'scripts', 'src/optimizer-engine', 'src/load-generator')
                 for p in (ROOT / folder).rglob('*.py'))
    return {p.relative_to(ROOT).as_posix(): sha(p) for p in sorted(set(paths))}


def run(mode: str, storage: Path, seconds: int) -> str:
    OUTPUT.mkdir(exist_ok=True)
    if mode == 'seal':
        require(not FINAL_SEAL.exists() and not (OUTPUT / 'execution.jsonl').exists(), 'Already sealed')
        fresh = capture(storage)
        exact_file(FINAL_SEAL, canonical(dict(files_sha256=recipe(),
            live_proof=fresh.relative_to(ROOT).as_posix(), live_proof_sha256=sha(fresh / 'proof.json'))) + b'\n')
        return 'FINAL_SEALED_NO_MEASUREMENT'
    sealed = document(FINAL_SEAL.read_bytes())
    require(sealed['files_sha256'] == recipe(), 'Final execution recipe changed')
    fresh = ROOT / sealed['live_proof']
    require(sha(fresh / 'proof.json') == sealed['live_proof_sha256'], 'Sealed live proof changed')
    original = load_slots(BUNDLE)
    plan = document(PLAN.read_bytes())
    rows = {row['ordinal']: row for row in plan['slots']}
    slots = tuple(replace(s, job=rows[s.ordinal]['job'], config_map=rows[s.ordinal]['config_map'])
                  if s.ordinal in rows else s for s in original)
    final_wal = OUTPUT / 'execution.jsonl'
    first_start = not final_wal.exists() or len(final_wal.read_bytes().splitlines()) == 1
    newest = capture(storage) if first_start and mode == 'run' else None
    with historical_ledger() as old, Journal(PREVIOUS_OUTPUT / 'execution.jsonl') as prior_wal:
        prior = UtcSuffixLedger(prior_wal, old, sha(SEAL))
        with Journal(OUTPUT / 'execution.jsonl') as journal:
            ledger = FinalLedger(journal, prior, sha(FINAL_SEAL))
            state = ledger.current
            if state is None:
                raise ValueError('Missing execution state')
            if mode == 'reconcile':
                require(state.ordinal >= 19, 'Cannot remediate historical state')
                study.reconcile_fault(OUTPUT, slots[state.ordinal - 1], ledger)
                return 'RECONCILED'
            if state.phase == 'slot_audited':
                require(state.safe_to_continue and state.fault is None, 'Predecessor audit failed')
                ordinal = state.ordinal + 1
                if ordinal > 20:
                    return 'FINAL_SERIES_AUDITED'
                require(live_gate(ordinal) == document((fresh / 'proof.json').read_bytes())['node_images'],
                        'Pinned images changed')
                if ordinal == 19:
                    require(newest is not None, 'Fresh restart verification required')
                    verify_current(document((newest / 'maintenance.json').read_bytes()),
                                   document(ATTESTATION.read_bytes()))
                else:
                    study.guard_previous_cohort(ledger)
                    study.prior_checks(OUTPUT, ledger, slots, first_ordinal=19)
                capacity(OUTPUT / f'capacity-{ordinal}-{time.time_ns()}.json', storage, ordinal)
                state = ledger.record('initialization_requested', dict(session=slots[ordinal - 1].run.session))
            require(state.ordinal >= 19 and state.fault is None, 'Unfaulted final slot required')
            slot = slots[state.ordinal - 1]
            directory = OUTPUT / f'{slot.ordinal:02}'
            directory.mkdir(exist_ok=True)
            exact_file(directory / 'final-binding.json', canonical(dict(execution_seal_sha256=sha(FINAL_SEAL),
                       ordinal=slot.ordinal, session=slot.run.session)) + b'\n')
            try:
                if state.phase == 'initialization_requested':
                    initial = directory / 'initial-policy.json'
                    exact_file(initial, original[slot.ordinal - 2].configuration.canonical_bytes + b'\n')
                    initialize_pair(BUNDLE, slot.ordinal, initial, directory / 'initialization', ledger)
                state = ledger.current
                if state is None:
                    raise ValueError('Missing initialized state')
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
                    ledger.record('execution_fault', dict(reason=type(error).__name__ + ': ' + str(error)))
                raise


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('seal', 'run', 'reconcile'))
    parser.add_argument('--docker-storage', type=Path, required=True)
    parser.add_argument('--observe-seconds', type=int, default=1200)
    args = parser.parse_args()
    require(1 <= args.observe_seconds <= 7200, 'Bounded observation required')
    print(run(args.mode, args.docker_storage, args.observe_seconds), flush=True)
