"""Durable metadata lifecycle tests; not sealed launches or JVM measurements."""
import hashlib
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
from warmup_execution_ledger import ExecutionLedger
from warmup_schedule import build
from jvm_optimizer.journal import Journal
from test_online import scratch_directory


class WarmupExecutionLedgerTests(unittest.TestCase):
    def setUp(self):
        self.sessions = tuple(r.session for r in build())
        self.report_path = ROOT / 'docs/evidence/phase-7-cohort-refresh-128.json'
        self.report = json.loads(self.report_path.read_bytes())
        self.proof = hashlib.sha256(self.report_path.read_bytes()).hexdigest()
        # Binding structure is tested with actual file hashes, not a claimed
        # execution seal: no API-writing driver is invoked by these unit tests.
        self.binding = {key: self.proof for key in ('archive_sha256', 'protocol_sha256',
            'controller_sha256', 'runtime_sha256', 'execution_seal_sha256')}
        self.cohort = [[p['identity']['uid'], p['identity']['container_id'], p['identity']['jvm_run_id']]
            for p in self.report['after']['pods']]

    def init(self, ledger):
        ledger.record('initialization_requested', {'session': self.sessions[len(ledger.states)]})
        ledger.record('initialization_ready', {'report_sha256': self.proof, 'cohort': self.cohort,
            'completed_at': self.report['after']['completed_at']})

    def to_attempt(self, ledger):
        self.init(ledger)
        ledger.record('config_map_intent', {'manifest_sha256': self.proof})
        ledger.record('config_map_attempt', {})
        ledger.record('config_map_receipt', {'uid': 'unit-cm-metadata'})
        ledger.record('job_intent', {'manifest_sha256': self.proof})
        ledger.record('job_attempt', {})

    def finish(self, ledger, safe=True):
        ledger.record('job_receipt', {'uid': 'unit-job-metadata'})
        ledger.record('job_terminal', {'outcome': 'Complete', 'evidence_sha256': self.proof})
        ledger.record('slot_audited', {'proof_sha256': self.proof, 'safe_to_continue': safe})

    def test_fsynced_attempt_replay_never_allows_second_attempt(self):
        with scratch_directory() as directory:
            path = Path(directory) / 'execution.jsonl'
            with Journal(path) as journal:
                ledger = ExecutionLedger(journal, self.binding, self.sessions)
                self.to_attempt(ledger)
                state = ledger.current
            before = path.read_bytes()
            with Journal(path) as journal:
                resumed = ExecutionLedger(journal, self.binding, self.sessions)
                self.assertEqual(state, resumed.current)
                with self.assertRaisesRegex(ValueError, 'skip, repeat or reorder'):
                    resumed.record('job_attempt', {})
                self.assertEqual(before, path.read_bytes())
                self.finish(resumed)
                self.assertEqual('slot_audited', resumed.current.phase)
                self.assertTrue(path.read_bytes().startswith(before))

    def test_binding_change_fails_without_changing_journal(self):
        with scratch_directory() as directory:
            path = Path(directory) / 'execution.jsonl'
            with Journal(path) as journal:
                ExecutionLedger(journal, self.binding, self.sessions)
            before = path.read_bytes()
            changed = dict(self.binding, archive_sha256='0' * 64)
            with Journal(path) as journal, self.assertRaisesRegex(ValueError, 'binding'):
                ExecutionLedger(journal, changed, self.sessions)
            self.assertEqual(before, path.read_bytes())

    def test_no_skipped_phase_or_unsafe_successor(self):
        with scratch_directory() as directory, Journal(Path(directory) / 'execution.jsonl') as journal:
            ledger = ExecutionLedger(journal, self.binding, self.sessions)
            self.to_attempt(ledger)
            with self.assertRaises(ValueError):
                ledger.record('job_terminal', {'outcome': 'Complete', 'evidence_sha256': self.proof})
            self.finish(ledger, safe=False)
            with self.assertRaisesRegex(ValueError, 'Predecessor'):
                ledger.record('initialization_requested', {'session': self.sessions[1]})

    def test_fault_halts_until_evidenced_remediation(self):
        with scratch_directory() as directory, Journal(Path(directory) / 'execution.jsonl') as journal:
            ledger = ExecutionLedger(journal, self.binding, self.sessions)
            self.to_attempt(ledger)
            ledger.record('execution_fault', {'reason': 'unit uncertain API outcome metadata'})
            with self.assertRaisesRegex(ValueError, 'halted'):
                ledger.record('job_receipt', {'uid': 'unit-job-metadata'})
            ledger.record('execution_remediated', {'reason': 'unit identity reconciliation checked', 'proof_sha256': self.proof})
            self.finish(ledger)
            self.assertIsNone(ledger.current.fault)

    def test_reused_cohort_cannot_be_independent_next_run(self):
        with scratch_directory() as directory, Journal(Path(directory) / 'execution.jsonl') as journal:
            ledger = ExecutionLedger(journal, self.binding, self.sessions)
            self.to_attempt(ledger)
            self.finish(ledger)
            ledger.record('initialization_requested', {'session': self.sessions[1]})
            with self.assertRaisesRegex(ValueError, 'cohort reused'):
                ledger.record('initialization_ready', {'report_sha256': self.proof,
                    'cohort': self.cohort, 'completed_at': self.report['after']['completed_at']})
