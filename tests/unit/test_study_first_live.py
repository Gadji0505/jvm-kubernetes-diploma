"""Regression of the actual first follow-up trace; no API writes or new trials."""
import json
import unittest

from analysis.execute_study import prior_checks
from analysis.study_bundle import contract, load_slots
from analysis.study_execution import StudyExecutionLedger
from analysis.warmup_statistics import ROOT, sha
from jvm_optimizer.journal import Journal

BASE=ROOT/'docs/evidence/phase-7-cpu-followup'
BUNDLE=ROOT/'docs/evidence/phase-7-cpu-followup-prepared.zip'
SEAL=ROOT/'docs/evidence/phase-7-cpu-followup-execution-seal.json'


class FirstLiveStudyTests(unittest.TestCase):
    def test_first_uid_replays_but_changed_capture_recipe_blocks_reuse(self):
        slots=load_slots(BUNDLE)
        # Archived-data replay uses the recorded seal, without authorizing API
        # actions or requiring future postcollection analysis files to be absent.
        sealed=json.loads(SEAL.read_bytes()); recipe=sealed['recipe']; files=recipe['files_sha256']
        binding=dict(archive_sha256=recipe['archive_sha256'],protocol_sha256=files['docs/cpu-followup-protocol.md'],
            controller_sha256=files['analysis/execute_study.py'],runtime_sha256=files['docs/evidence/phase-7-direct-runner-image-check.json'],
            execution_seal_sha256=sha(SEAL))
        with Journal(BASE/'execution.jsonl') as journal:
            ledger=StudyExecutionLedger(journal,binding,contract(slots))
            first=ledger.states[0]
            self.assertEqual('slot_audited',first.phase)
            self.assertEqual('9f9db509-5223-4fb8-956c-e812015ba80d',first.job_uid)
            self.assertTrue(first.safe_to_continue)
            self.assertIsNone(first.fault)
            original=sha(BASE/'01/audit.json')
            with self.assertRaisesRegex(ValueError, "Changed/unfinished capture recipe"):
                prior_checks(BASE,ledger,slots)
            self.assertEqual(original,sha(BASE/'01/audit.json'))

    def test_actual_2000m_jvms_and_120s_frozen_measurement(self):
        proof=json.loads((BASE/'01/audit.json').read_bytes())
        initialization=json.loads((BASE/'01/initialization/initialization-proof.json').read_bytes())
        self.assertEqual(2000,initialization['desired']['cpu_limit_m'])
        self.assertEqual([2,2],initialization['available_processors'])
        metrics=proof['window']['metrics']
        self.assertEqual('accepted',proof['window']['outcome']['category'])
        self.assertEqual(48000,metrics['scheduled'])
        self.assertEqual(48000,metrics['succeeded'])
        self.assertEqual(0,metrics['failed']+metrics['dropped']+metrics['restarts']+metrics['oom_kills'])
        self.assertAlmostEqual(120,metrics['ended_at']-metrics['started_at'])
        self.assertLessEqual(proof['actual_initialization_lag_s'],60)

    def test_actual_prospective_capture_and_archive_are_all_bound(self):
        base=BASE/'01'
        proof=json.loads((base/'audit.json').read_bytes())
        telemetry=json.loads((base/'telemetry/audit.json').read_bytes())
        receipt=json.loads((base/'telemetry/receipt.json').read_bytes())
        archive=json.loads((base/'archive/roundtrip.json').read_bytes())
        self.assertEqual(sha(base/'telemetry/audit.json'),proof['telemetry_sha256'])
        self.assertEqual(sha(base/'archive/roundtrip.json'),proof['archival_proof_sha256'])
        self.assertEqual(sha(base/'archive/session.tar.gz'),proof['archival_data_sha256'])
        self.assertEqual(6,len(receipt['queries']))
        self.assertEqual(120,telemetry['measurement_s'])
        self.assertEqual(60,telemetry['half_window_s'])
        self.assertLessEqual(telemetry['maximum_age_s'],30)
        self.assertTrue(archive['source_retained'] and archive['rehydrated_copy_retained'])
        for query in receipt['queries']:
            self.assertEqual(query['sha256'],sha(base/'telemetry'/query['file']))
