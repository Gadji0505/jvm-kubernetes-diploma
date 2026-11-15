from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from analysis.study_bundle import contract, document, load_slots
from analysis.study_execution import StudyExecutionLedger
from analysis.warmup_statistics import sha
from jvm_optimizer.journal import Journal
from recovery.timing_suffix import BUNDLE, CONTINUATION, FIRST, WAL, SuffixLedger, inputs


class TimingSuffixLedgerTests(unittest.TestCase):
    def test_next_slot_replays_without_reclassifying_old_failure(self) -> None:
        original_sha = sha(WAL)
        binding = document(CONTINUATION.read_bytes())['static']['original_binding']
        slots = load_slots(BUNDLE)
        with tempfile.TemporaryDirectory() as directory, Journal(WAL) as original_wal:
            historical = StudyExecutionLedger(original_wal, binding, contract(slots))
            path = Path(directory) / 'execution.jsonl'
            seal = '1' * 64
            with Journal(path) as journal:
                ledger = SuffixLedger(journal, historical, seal)
                with self.assertRaisesRegex(ValueError, 'Historical slots'):
                    ledger.record('execution_remediated', dict(reason='wrong', proof_sha256='2' * 64))
                with self.assertRaisesRegex(ValueError, 'next frozen slot'):
                    ledger.record('initialization_requested', dict(session=slots[FIRST].run.session))
                ledger.record('initialization_requested', dict(session=slots[FIRST - 1].run.session))
                self.assertEqual(historical.states, ledger.states[:FIRST - 1])
                self.assertFalse(ledger.states[FIRST - 2].safe_to_continue)
                with self.assertRaisesRegex(ValueError, 'Predecessor'):
                    ledger.record('initialization_requested', dict(session=slots[FIRST].run.session))
                ledger.record('initialization_ready', dict(report_sha256='3' * 64,
                    cohort=[['fresh-pod-1', 'fresh-container-1', 'fresh-jvm-1'],
                            ['fresh-pod-2', 'fresh-container-2', 'fresh-jvm-2']], completed_at=1))
                ledger.record('config_map_intent', dict(manifest_sha256='4' * 64))
                ledger.record('config_map_attempt', {})
                ledger.record('config_map_receipt', dict(uid='new-configmap'))
                ledger.record('job_intent', dict(manifest_sha256='5' * 64))
                ledger.record('job_attempt', {})
                with self.assertRaisesRegex(ValueError, 'Object UID reused'):
                    ledger.record('job_receipt', dict(uid=historical.states[0].job_uid))
                ledger.record('job_receipt', dict(uid='new-job'))
            with Journal(path) as journal:
                replayed = SuffixLedger(journal, historical, seal)
                self.assertEqual('new-job', replayed.states[-1].job_uid)
                with self.assertRaisesRegex(ValueError, 'binding differs'):
                    SuffixLedger(journal, historical, '6' * 64)
        self.assertEqual(original_sha, sha(WAL))

    def test_actual_inputs_retain_schedule_and_dry_run(self) -> None:
        plan, slots, static = inputs()
        self.assertEqual(20, len(slots))
        self.assertEqual(FIRST, static['first_ordinal'])
        self.assertEqual(plan['slots'][0]['job'], slots[FIRST - 1].job)
