"""Metadata lifecycle vectors only: no study launch or fabricated measurement."""
import hashlib
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from analysis.study_execution import StudyContract, StudyExecutionLedger
from analysis.prepare_cpu_followup import schedule
from warmup_execution_ledger import ExecutionLedger
from jvm_optimizer.journal import Journal
from test_online import scratch_directory


class StudyExecutionTests(unittest.TestCase):
    def setUp(self):
        self.contract = StudyContract('cpu-followup-v1', 20, tuple(r.session for r in schedule()))
        # Actual file digest is used as a structural hash vector. This is not
        # a claimed execution seal, API receipt or measured trial.
        self.digest = hashlib.sha256((ROOT / 'docs/cpu-followup-protocol.md').read_bytes()).hexdigest()
        self.binding = {k: self.digest for k in ('archive_sha256', 'protocol_sha256',
            'controller_sha256', 'runtime_sha256', 'execution_seal_sha256')}

    def initialize(self, ledger, ordinal):
        ledger.record('initialization_requested', {'session': ledger.sessions[ordinal - 1]})
        ledger.record('initialization_ready', {'report_sha256': self.digest,
            'completed_at': 1., 'cohort': [[f'unit-pod-{ordinal}-{i}', f'unit-container-{ordinal}-{i}', f'unit-jvm-{ordinal}-{i}'] for i in range(2)]})

    def attempt(self, ledger, ordinal):
        self.initialize(ledger, ordinal)
        ledger.record('config_map_intent', {'manifest_sha256': self.digest})
        ledger.record('config_map_attempt', {})
        ledger.record('config_map_receipt', {'uid': f'unit-cm-{ordinal}'})
        ledger.record('job_intent', {'manifest_sha256': self.digest})
        ledger.record('job_attempt', {})

    def finish(self, ledger, ordinal, safe=True):
        ledger.record('job_receipt', {'uid': f'unit-job-{ordinal}'})
        ledger.record('job_terminal', {'outcome': 'Complete', 'evidence_sha256': self.digest})
        ledger.record('slot_audited', {'proof_sha256': self.digest, 'safe_to_continue': safe})

    def test_exact_twenty_and_replay_and_no_twenty_first(self):
        with scratch_directory() as directory:
            path = Path(directory) / 'execution.jsonl'
            with Journal(path) as journal:
                ledger = StudyExecutionLedger(journal, self.binding, self.contract)
                for ordinal in range(1, 21):
                    self.attempt(ledger, ordinal)
                    self.finish(ledger, ordinal)
                before = path.read_bytes()
                with self.assertRaisesRegex(ValueError, 'exceed'):
                    ledger.record('initialization_requested', {'session': 'unit-extra'})
                self.assertEqual(before, path.read_bytes())
                states = ledger.states
            with Journal(path) as journal:
                resumed = StudyExecutionLedger(journal, self.binding, self.contract)
                self.assertEqual(states, resumed.states)
                self.assertEqual(201, len(journal.events))

    def test_contract_changes_and_legacy_header_cannot_rebind(self):
        with scratch_directory() as directory:
            path = Path(directory) / 'execution.jsonl'
            with Journal(path) as journal:
                StudyExecutionLedger(journal, self.binding, self.contract)
            before = path.read_bytes()
            changed = [StudyContract('other-study', 20, self.contract.sessions),
                StudyContract('cpu-followup-v1', 20, tuple(reversed(self.contract.sessions)))]
            for contract in changed:
                with Journal(path) as journal, self.assertRaisesRegex(ValueError, 'binding'):
                    StudyExecutionLedger(journal, self.binding, contract)
                self.assertEqual(before, path.read_bytes())
            with Journal(path) as journal, self.assertRaises(ValueError):
                ExecutionLedger(journal, self.binding, self.contract.sessions)

    def test_replayed_attempt_cannot_repeat_and_fault_requires_evidence(self):
        with scratch_directory() as directory:
            path = Path(directory) / 'execution.jsonl'
            with Journal(path) as journal:
                ledger = StudyExecutionLedger(journal, self.binding, self.contract)
                self.attempt(ledger, 1)
            prefix = path.read_bytes()
            with Journal(path) as journal:
                resumed = StudyExecutionLedger(journal, self.binding, self.contract)
                with self.assertRaises(ValueError):
                    resumed.record('job_attempt', {})
                self.assertEqual(prefix, path.read_bytes())
                resumed.record('execution_fault', {'reason': 'unit ambiguous API response'})
                with self.assertRaises(ValueError):
                    self.finish(resumed, 1)
                with self.assertRaises(ValueError):
                    resumed.record('execution_remediated', {'reason': 'no proof'})
                resumed.record('execution_remediated', {'reason': 'unit reconciliation proof', 'proof_sha256': self.digest})
                self.finish(resumed, 1)

    def test_unsafe_predecessor_and_foreign_stage_do_not_append(self):
        with scratch_directory() as directory, Journal(Path(directory) / 'execution.jsonl') as journal:
            ledger = StudyExecutionLedger(journal, self.binding, self.contract)
            self.attempt(ledger, 1)
            with self.assertRaises(ValueError):
                ledger.record('job_terminal', {'outcome': 'Complete', 'evidence_sha256': self.digest})
            self.finish(ledger, 1, safe=False)
            before = journal.events
            with self.assertRaises(ValueError):
                ledger.record('initialization_requested', {'session': self.contract.sessions[1]})
            self.assertEqual(before, journal.events)

    def test_duplicate_jvm_container_and_object_uid_rejected(self):
        for damaged_column in (1, 2):
            with self.subTest(column=damaged_column), scratch_directory() as directory, Journal(Path(directory) / 'execution.jsonl') as journal:
                ledger = StudyExecutionLedger(journal, self.binding, self.contract)
                self.attempt(ledger, 1); self.finish(ledger, 1)
                ledger.record('initialization_requested', {'session': self.contract.sessions[1]})
                cohort = [[f'unit-pod-2-{i}', f'unit-container-2-{i}', f'unit-jvm-2-{i}'] for i in range(2)]
                cohort[0][damaged_column] = ledger.states[0].cohort[0][damaged_column]
                with self.assertRaisesRegex(ValueError, 'identity reused'):
                    ledger.record('initialization_ready', {'report_sha256': self.digest, 'completed_at': 2., 'cohort': cohort})
        with scratch_directory() as directory, Journal(Path(directory) / 'execution.jsonl') as journal:
            ledger = StudyExecutionLedger(journal, self.binding, self.contract)
            self.attempt(ledger, 1); self.finish(ledger, 1); self.attempt(ledger, 2)
            with self.assertRaisesRegex(ValueError, 'UID reused'):
                ledger.record('job_receipt', {'uid': 'unit-job-1'})

    def test_generic_contract_can_cross_legacy_thirty_bound_without_padding(self):
        contract = StudyContract('unit-only-31', 31, tuple(f'unit-session-{i}' for i in range(31)))
        with scratch_directory() as directory, Journal(Path(directory) / 'execution.jsonl') as journal:
            ledger = StudyExecutionLedger(journal, self.binding, contract)
            for ordinal in range(1, 32):
                self.attempt(ledger, ordinal); self.finish(ledger, ordinal)
            self.assertEqual(31, ledger.current.ordinal)

    def test_invalid_contracts_and_changed_binding_rejected(self):
        for count, sessions in [(True, self.contract.sessions), (19, self.contract.sessions), (20, ('same',) * 20)]:
            with self.assertRaises(ValueError):
                StudyContract('cpu-followup-v1', count, sessions)
        with scratch_directory() as directory, Journal(Path(directory) / 'execution.jsonl') as journal:
            StudyExecutionLedger(journal, self.binding, self.contract)
            with self.assertRaises(ValueError):
                StudyExecutionLedger(journal, dict(self.binding, archive_sha256='0' * 64), self.contract)

    def test_original_thirty_run_source_and_real_journal_unchanged(self):
        seal = json.loads((ROOT / 'docs/evidence/phase-7-warmup-execution-seal.json').read_bytes())
        parent = ROOT / 'scripts/warmup_execution_ledger.py'
        self.assertEqual(seal['files_sha256']['scripts/warmup_execution_ledger.py'], hashlib.sha256(parent.read_bytes()).hexdigest())
        path = ROOT / 'docs/evidence/phase-7-warmup-v2/execution.jsonl'
        before = path.read_bytes()
        header = json.loads(before.splitlines()[0])['event']
        with Journal(path) as journal:
            legacy = ExecutionLedger(journal, header['binding'], tuple(header['sessions']))
            self.assertEqual(30, len(legacy.states))
            self.assertTrue(all(s.safe_to_continue and s.fault is None for s in legacy.states))
            with self.assertRaisesRegex(ValueError, 'binding'):
                StudyExecutionLedger(journal, header['binding'], StudyContract('legacy-isolation', 30, tuple(header['sessions'])))
        self.assertEqual(before, path.read_bytes())


if __name__ == '__main__':
    unittest.main()
