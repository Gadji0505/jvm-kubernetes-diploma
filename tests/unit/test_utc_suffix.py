from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from analysis.warmup_statistics import sha
from jvm_optimizer.journal import Journal
from recovery.utc_suffix import FIRST, PREVIOUS_WAL, WAL, UtcSuffixLedger, historical_ledger


class UtcSuffixLedgerTests(unittest.TestCase):
    def test_replay_keeps_faults_and_rejects_duplicate_objects_or_seal(self) -> None:
        before = sha(WAL), sha(PREVIOUS_WAL)
        seal = '1' * 64
        with tempfile.TemporaryDirectory() as directory, historical_ledger() as history:
            path = Path(directory) / 'execution.jsonl'
            with Journal(path) as journal:
                ledger = UtcSuffixLedger(journal, history, seal)
                with self.assertRaisesRegex(ValueError, 'Historical slots'):
                    ledger.record('execution_remediated', dict(reason='wrong', proof_sha256='2' * 64))
                with self.assertRaisesRegex(ValueError, 'next frozen slot'):
                    ledger.record('initialization_requested', dict(session=history.sessions[FIRST]))
                ledger.record('initialization_requested', dict(session=history.sessions[FIRST - 1]))
                self.assertEqual(history.states, ledger.states[:FIRST - 1])
                self.assertTrue(all(not state.safe_to_continue and state.fault for state in ledger.states[5:7]))
                ledger.record('initialization_ready', dict(report_sha256='3' * 64,
                    cohort=[['fresh-pod-1', 'fresh-container-1', 'fresh-jvm-1'],
                            ['fresh-pod-2', 'fresh-container-2', 'fresh-jvm-2']], completed_at=1))
                ledger.record('config_map_intent', dict(manifest_sha256='4' * 64))
                ledger.record('config_map_attempt', {})
                ledger.record('config_map_receipt', dict(uid='new-configmap'))
                ledger.record('job_intent', dict(manifest_sha256='5' * 64))
                ledger.record('job_attempt', {})
                for previous in history.states:
                    with self.assertRaisesRegex(ValueError, 'Object UID reused'):
                        ledger.record('job_receipt', dict(uid=previous.job_uid))
                ledger.record('job_receipt', dict(uid='new-job'))
            with Journal(path) as journal:
                replayed = UtcSuffixLedger(journal, history, seal)
                self.assertEqual(FIRST, replayed.states[-1].ordinal)
                self.assertEqual('new-job', replayed.states[-1].job_uid)
                with self.assertRaisesRegex(ValueError, 'binding differs'):
                    UtcSuffixLedger(journal, history, '6' * 64)
        self.assertEqual(before, (sha(WAL), sha(PREVIOUS_WAL)))
