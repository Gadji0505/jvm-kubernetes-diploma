"""Local seal metadata and pre-mutation gates, not execution receipts.

Unit seal documents reside only in disposable scratch directories. A live seal
is published by the CLI only after current object/image checks.
"""
import copy
import json
import unittest
from pathlib import Path

from analysis.execute_study import FROZEN, PREREQUISITE, finish_audit, recipe, reconcile_fault, run_one, validate_seal, write_seal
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
        cls.local_recipe=recipe(BUNDLE)

    def unit_seal(self):
        from analysis.prepare_cpu_followup import IMAGE
        # Explicit synthetic envelope, containing a real local source recipe.
        return dict(schema=1,status=FROZEN,recipe=copy.deepcopy(self.local_recipe),runner_image=IMAGE,
            node_images={n:dict(id='unit-image-id',repo_digests=[IMAGE]) for n in
                ('jvm-opt-control-plane','jvm-opt-worker','jvm-opt-worker2')},
            prerequisite_archive_sha256=json.loads(PREREQUISITE.read_bytes())['archive_sha256'])

    def test_local_recipe_roundtrip_covers_analysis_legacy_core_and_data_gates(self):
        with scratch_directory() as directory:
            path=Path(directory)/'unit-seal-metadata.json'
            path.write_text(json.dumps(self.unit_seal()),encoding='utf-8')
            binding=validate_seal(BUNDLE,path)
            self.assertEqual(sha(BUNDLE),binding['archive_sha256'])
            files=self.local_recipe['files_sha256']
            for relative in ('analysis/execute_study.py','analysis/study_telemetry.py','analysis/study_storage.py',
                'analysis/study_initialize.py','scripts/execute_warmup.py','scripts/session_archive_stream.py',
                'src/optimizer-engine/jvm_optimizer/controller.py'):
                self.assertIn(relative,files)
            self.assertEqual(20,self.local_recipe['study']['expected_count'])

    def test_missing_added_and_changed_dependencies_block_before_execution(self):
        for damage in ('missing','added','changed'):
            with self.subTest(damage=damage),scratch_directory() as directory:
                seal=self.unit_seal(); files=seal['recipe']['files_sha256']
                if damage=='missing': files.pop('analysis/study_telemetry.py')
                elif damage=='added': files['analysis/unit-extra-source.py']='0'*64
                else: files['analysis/execute_study.py']='0'*64
                path=Path(directory)/'bad.json';path.write_text(json.dumps(seal),encoding='utf-8')
                with self.assertRaises(ValueError):validate_seal(BUNDLE,path)

    def test_runtime_contract_image_and_schema_corruption_are_not_accepted(self):
        mutations=[lambda s:s.update(schema=True),lambda s:s.update(status='PREPARED'),
            lambda s:s['recipe']['host_runtime'].update(numpy='unit-other-runtime'),
            lambda s:s['recipe']['study'].update(sessions=s['recipe']['study']['sessions'][::-1]),lambda s:s['node_images'].pop('jvm-opt-worker'),
            lambda s:s.update(prerequisite_archive_sha256='0'*64)]
        for index,mutate in enumerate(mutations):
            with self.subTest(index=index),scratch_directory() as directory:
                seal=self.unit_seal();mutate(seal)
                path=Path(directory)/'bad.json';path.write_text(json.dumps(seal),encoding='utf-8')
                with self.assertRaises(ValueError):validate_seal(BUNDLE,path)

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
