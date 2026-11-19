"""Verify the recorded interruption after audited slot 18 before live continuation."""
from __future__ import annotations

from typing import Any

from analysis.study_bundle import document, load_slots
from analysis.study_files import exact_file
from analysis.warmup_statistics import ROOT, require, sha
from jvm_optimizer.journal import Journal, canonical
from recovery.cpu_followup import BUNDLE
from recovery.utc_suffix import OUTPUT, SEAL, UtcSuffixLedger, historical_ledger

MAINTENANCE = ROOT / 'docs/evidence/utc-suffix-restart-2026-11-19.json'
ATTESTATION = ROOT / 'docs/evidence/utc-suffix-restart-attestation.json'


def verify_cohort(report: dict[str, Any], previous: dict[str, Any]) -> list[list[Any]]:
    require(report['status'] == 'PASS_MAINTENANCE_ONLY' and report['measurement_eligible'] is False,
            'Maintenance-only report required')
    after = report['evidence']['after']
    require(after['deployment_uid'] == previous['deployment_uid'], 'Deployment changed during interruption')
    old = {pod['identity']['uid']: pod for pod in previous['pods']}
    pods = after['pods']
    require(len(pods) == len(old) == 2 and {p['identity']['uid'] for p in pods} == set(old),
            'Expected the same two Pods')
    result = []
    for pod in pods:
        identity = pod['identity']
        prior = old[identity['uid']]
        require(pod['restarts'] > prior['restarts']
                and identity['container_id'] != prior['identity']['container_id']
                and identity['jvm_run_id'] != prior['identity']['jvm_run_id'],
                'Expected a documented container and JVM restart')
        result.append([identity['uid'], identity['container_id'], identity['jvm_run_id'], pod['restarts']])
    return sorted(result)


def attest() -> dict[str, Any]:
    sealed = document(SEAL.read_bytes())
    for relative, digest in sealed['static']['files_sha256'].items():
        require(sha(ROOT / relative) == digest, 'Sealed input changed: ' + relative)
    slots = load_slots(BUNDLE)
    report = document(MAINTENANCE.read_bytes())
    require(report['baseline'] == slots[17].configuration.execution.controller.baseline.to_dict(),
            'Restarted baseline differs from slot 18')
    with historical_ledger() as history, Journal(OUTPUT / 'execution.jsonl') as journal:
        require(bool(journal.events), 'Missing execution journal')
        ledger = UtcSuffixLedger(journal, history, sha(SEAL))
        state = ledger.current
        require(state is not None and state.ordinal == 18 and state.phase == 'slot_audited'
                and state.safe_to_continue and state.fault is None, 'Audited slot-18 boundary required')
        audit_path = OUTPUT / '18/audit.json'
        audit = document(audit_path.read_bytes())
        event, = [e for e in journal.events if e['kind'] == 'slot_audited' and e['ordinal'] == 18]
        require(event['payload']['proof_sha256'] == sha(audit_path)
                and audit['primary_sha256'] == sha(OUTPUT / '18/primary.json'), 'Slot-18 audit changed')
        with Journal(OUTPUT / '18/session/operations.jsonl') as operations:
            measurement, = [e for e in operations.events if e['kind'] == 'controller_measurement']
        require(audit['window']['cohort'] == [list(row) for row in sorted(state.cohort)],
                'Audited cohort differs from execution journal')
        cohort = verify_cohort(report, measurement['runtime_after'])
        return dict(status='VERIFIED_RESTART_BOUNDARY_REQUIRES_LIVE_REATTESTATION', first_ordinal=19,
                    previous_job_uid=state.job_uid, previous_audit_sha256=sha(audit_path),
                    original_execution_seal_sha256=sha(SEAL), wal_sha256=sha(journal.path),
                    wal_sequence=len(journal.events), maintenance_sha256=sha(MAINTENANCE),
                    cohort=cohort, producer_sha256=sha(ROOT / 'recovery/utc_restart.py'))


if __name__ == '__main__':
    proof = attest()
    exact_file(ATTESTATION, canonical(proof) + b'\n')
    print(proof['status'])
