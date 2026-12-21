"""Local seal metadata and pre-mutation gates, not execution receipts.

Unit seal documents reside only in disposable scratch directories. A live seal
is published by the CLI only after current object/image checks.
"""
import json
import unittest
from pathlib import Path

from analysis.execute_study import finish_audit, recipe, reconcile_fault, run_one, write_seal
from analysis.study_bundle import contract, load_slots
from analysis.study_execution import StudyExecutionLedger
from analysis.warmup_statistics import ROOT, sha
from jvm_optimizer.journal import Journal
from test_online import scratch_directory

BUNDLE=ROOT/'docs/evidence/phase-7-cpu-followup-prepared.zip'


class StudyExecutorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.slots=load_slots(BUNDLE)

    def test_current_engine_cannot_prepare_historical_recipe(self):
        with self.assertRaisesRegex(ValueError, "Pinned host/runner runtime differs"):
            recipe(BUNDLE)

    def test_existing_seal_is_preserved_before_any_cluster_query(self):
        with scratch_directory() as directory:
            path=Path(directory)/'retained.json';path.write_bytes(b'unit retained seal')
            with self.assertRaises(ValueError):write_seal(BUNDLE,path)
            self.assertEqual(b'unit retained seal',path.read_bytes())

    def test_invalid_execution_inputs_never_create_state_directory(self):
        with scratch_directory() as directory:
            base=Path(directory)
            for seconds in (True,0,7201):
                with self.subTest(seconds=seconds),self.assertRaises(ValueError):
                    run_one(BUNDLE,base/'absent-seal',base/'state',base/'absent.vhdx',seconds=seconds)
                self.assertFalse((base/'state').exists())
            bad=base/'bad.json';bad.write_text(json.dumps(dict(schema=1,status='PREPARED')),encoding='utf-8')
            with self.assertRaises(ValueError):run_one(BUNDLE,bad,base/'state',base/'absent.vhdx')
            self.assertFalse((base/'state').exists())

    def test_no_full_audit_event_from_an_unmeasured_slot(self):
        with scratch_directory() as directory:
            root=Path(directory)
            binding={key:sha(BUNDLE) for key in ('archive_sha256','protocol_sha256','controller_sha256','runtime_sha256','execution_seal_sha256')}
            with Journal(root/'unit-host.jsonl') as journal:
                ledger=StudyExecutionLedger(journal,binding,contract(self.slots))
                ledger.record('initialization_requested',dict(session=self.slots[0].run.session))
                before=journal.events
                with self.assertRaisesRegex(ValueError,'terminal slot required'):
                    finish_audit(self.slots[0],root,ledger)
                self.assertEqual(before,journal.events)
                self.assertFalse((root/'audit.json').exists())

    def test_initializer_fault_is_not_reconciled_as_an_uncertain_job_create(self):
        with scratch_directory() as directory:
            root=Path(directory)
            binding={key:sha(BUNDLE) for key in ('archive_sha256','protocol_sha256','controller_sha256','runtime_sha256','execution_seal_sha256')}
            with Journal(root/'unit-host.jsonl') as journal:
                ledger=StudyExecutionLedger(journal,binding,contract(self.slots))
                ledger.record('initialization_requested',dict(session=self.slots[0].run.session))
                ledger.record('execution_fault',dict(reason='unit interrupted initializer'))
                before=journal.events
                with self.assertRaises(ValueError):reconcile_fault(root,self.slots[0],ledger)
                self.assertEqual(before,journal.events)
