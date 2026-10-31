"""Negative pre-mutation gates. The live two-rollout path is verified separately.

No substitute operator, fake Job or fabricated initialization success is used.
"""
import unittest
from pathlib import Path

from analysis.study_bundle import contract, load_slots
from analysis.study_execution import StudyExecutionLedger
from analysis.study_initialize import initialize_pair, run_module
from analysis.warmup_statistics import ROOT, sha
from jvm_optimizer.journal import Journal
from test_online import scratch_directory

BUNDLE = ROOT / 'docs/evidence/phase-7-cpu-followup-prepared.zip'
INITIAL = ROOT / 'infra/optimizer/pilot-allocation-1.json'


class StudyInitializeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.contract = contract(load_slots(BUNDLE))
        cls.digest = sha(ROOT / 'docs/cpu-followup-protocol.md')

    def ledger(self, journal, archive=None):
        binding = {k:self.digest for k in ('archive_sha256', 'protocol_sha256', 'controller_sha256',
                                         'runtime_sha256', 'execution_seal_sha256')}
        binding['archive_sha256'] = archive or sha(BUNDLE)
        return StudyExecutionLedger(journal, binding, self.contract)

    def test_invalid_stage_and_ordinal_never_create_initialization_files(self):
        for ordinal in (True, 0, 21, 1):
            with self.subTest(ordinal=ordinal), scratch_directory() as directory:
                root = Path(directory)
                with Journal(root / 'host.jsonl') as journal:
                    ledger = self.ledger(journal)
                    before = journal.events
                    with self.assertRaises(ValueError):
                        initialize_pair(BUNDLE, ordinal, INITIAL, root / 'initialization', ledger)
                    self.assertEqual(before, journal.events)
                    self.assertFalse((root / 'initialization').exists())

    def test_wrong_archive_or_fault_blocks_before_any_operator_artifact(self):
        for reason in ('archive', 'fault'):
            with self.subTest(reason=reason), scratch_directory() as directory:
                root = Path(directory)
                with Journal(root / 'host.jsonl') as journal:
                    ledger = self.ledger(journal, archive='0' * 64 if reason == 'archive' else None)
                    ledger.record('initialization_requested', dict(session=self.contract.sessions[0]))
                    if reason == 'fault':
                        ledger.record('execution_fault', dict(reason='unit retained fault'))
                    before = journal.events
                    with self.assertRaises(ValueError):
                        initialize_pair(BUNDLE, 1, INITIAL, root / 'initialization', ledger)
                    self.assertEqual(before, journal.events)
                    self.assertFalse((root / 'initialization').exists())

    def test_partial_directory_is_preserved_and_never_reapplied(self):
        with scratch_directory() as directory:
            root = Path(directory)
            evidence = root / 'initialization'
            evidence.mkdir()
            retained = evidence / 'operator-192.jsonl'
            retained.write_bytes(b'unit interrupted evidence')
            with Journal(root / 'host.jsonl') as journal:
                ledger = self.ledger(journal)
                ledger.record('initialization_requested', dict(session=self.contract.sessions[0]))
                with self.assertRaisesRegex(ValueError, 'New workspace initialization directory'):
                    initialize_pair(BUNDLE, 1, INITIAL, evidence, ledger)
            self.assertEqual(b'unit interrupted evidence', retained.read_bytes())
            self.assertEqual([retained], list(evidence.iterdir()))

    def test_helper_allowlist_and_log_exclusivity_precede_process_creation(self):
        with scratch_directory() as directory:
            log = Path(directory) / 'helper.log'
            with self.assertRaises(ValueError):
                run_module('unit.unsupported', [], log)
            self.assertFalse(log.exists())
            log.write_bytes(b'unit prior helper log')
            with self.assertRaises(ValueError):
                run_module('analysis.study_operator', [], log)
            self.assertEqual(b'unit prior helper log', log.read_bytes())


if __name__ == '__main__':
    unittest.main()
