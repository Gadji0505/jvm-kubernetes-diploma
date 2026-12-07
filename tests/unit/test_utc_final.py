import shutil
import tempfile
import unittest
from pathlib import Path

from analysis.warmup_statistics import sha
from jvm_optimizer.journal import Journal
from recovery.utc_final import FinalLedger
from recovery.utc_suffix import OUTPUT, SEAL, UtcSuffixLedger, historical_ledger


class FinalContinuationTests(unittest.TestCase):
    def test_inherits_history_replays_and_rejects_changed_seal(self):
        path = OUTPUT / 'execution.jsonl'
        before = sha(path)
        with tempfile.TemporaryDirectory() as directory:
            scratch = Path(directory)
            previous_path = scratch / 'previous.jsonl'
            shutil.copyfile(path, previous_path)
            final_path = scratch / 'execution.jsonl'
            with historical_ledger() as history, Journal(previous_path) as previous_wal:
                previous = UtcSuffixLedger(previous_wal, history, sha(SEAL))
                with Journal(final_path) as journal:
                    ledger = FinalLedger(journal, previous, '1' * 64)
                    with self.assertRaises(ValueError):
                        ledger.record('initialization_requested', dict(session=previous.sessions[19]))
                    ledger.record('initialization_requested', dict(session=previous.sessions[18]))
                    self.assertEqual(previous.states, ledger.states[:18])
                    self.assertEqual(19, ledger.current.ordinal)
                    with self.assertRaisesRegex(ValueError, 'Historical slots'):
                        ledger._apply(dict(kind='execution_remediated', ordinal=18))
                with Journal(final_path) as journal:
                    self.assertEqual(19, FinalLedger(journal, previous, '1' * 64).current.ordinal)
                    with self.assertRaisesRegex(ValueError, 'binding differs'):
                        FinalLedger(journal, previous, '2' * 64)
        self.assertEqual(before, sha(path))
