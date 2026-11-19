"""Durable continuation across the verified restart after CPU slot 18."""
from __future__ import annotations

from analysis.study_bundle import document
from analysis.study_execution import StudyExecutionLedger
from analysis.warmup_statistics import ROOT, require, sha
from jvm_optimizer.journal import Journal, canonical
from recovery.utc_restart import ATTESTATION
from recovery.utc_suffix import SEAL, UtcSuffixLedger
from scripts.warmup_execution_ledger import State

LIVE = ROOT / 'docs/evidence/utc-restart-live/1795120260057133200'
OUTPUT = ROOT / 'docs/evidence/phase-7-cpu-followup-final'
FINAL_SEAL = ROOT / 'docs/evidence/phase-7-cpu-followup-final-seal.json'


def verify_live_package() -> dict[str, object]:
    proof = document((LIVE / 'proof.json').read_bytes())
    require(proof['status'] == 'PASS_LIVE_RESTART_PREREQUISITES' and proof['first_ordinal'] == 19
            and proof['attestation_sha256'] == sha(ATTESTATION)
            and proof['maintenance_sha256'] == sha(LIVE / 'maintenance.json')
            and proof['capacity_sha256'] == sha(LIVE / 'capacity.json'), 'Live restart package differs')
    return proof


class FinalLedger(StudyExecutionLedger):
    """Inherit states 1–18 and append global ordinals 19–20 to a separate WAL."""

    def __init__(self, journal: Journal, previous: UtcSuffixLedger, seal_sha: str) -> None:
        require(len(seal_sha) == 64 and all(c in '0123456789abcdef' for c in seal_sha), 'Seal SHA required')
        proof = verify_live_package()
        attested = document(ATTESTATION.read_bytes())
        state = previous.current
        require(state is not None and state.ordinal == 18 and len(previous.states) == 18
                and state.phase == 'slot_audited' and state.safe_to_continue and state.fault is None
                and state.job_uid == attested['previous_job_uid']
                and sha(previous.journal.path) == proof['predecessor_wal_sha256'] == attested['wal_sha256'],
                'Audited restart boundary differs')
        self.journal, self.contract = journal, previous.contract
        self.states, self.sessions = previous.states, previous.sessions
        header = dict(kind='final_suffix_bound', schema=1, first_ordinal=19,
                      previous_wal_sha256=sha(previous.journal.path), previous_seal_sha256=sha(SEAL),
                      restart_attestation_sha256=sha(ATTESTATION), live_proof_sha256=sha(LIVE / 'proof.json'),
                      execution_seal_sha256=seal_sha, binding=dict(previous.journal.events[0]['binding']))
        if not journal.events:
            journal.append(header)
        require(canonical(header) == canonical(journal.events[0]), 'Final continuation binding differs')
        for event in journal.events[1:]:
            self.states = self._apply(event)

    def _apply(self, event: dict[str, object]) -> tuple[State, ...]:
        require(type(event.get('ordinal')) is int and event['ordinal'] >= 19, 'Historical slots are immutable')
        return super()._apply(event)
