"""Archived real read-only proof checks; no live mutation in these unit cases."""
import copy
import json
import unittest
from pathlib import Path

from analysis.study_operator import run_operation, validate_preflight
from analysis.warmup_statistics import ROOT, sha
from jvm_optimizer.configuration import load_configuration
from test_online import scratch_directory

POLICY = ROOT / 'infra/optimizer/pilot-allocation-1.json'
CAPTURE = ROOT / 'docs/evidence/phase-7-study-maintenance-preflight-v2.json'


class StudyOperatorTests(unittest.TestCase):
    def verify(self, report):
        policy = load_configuration(POLICY)
        return validate_preflight(report, policy, policy.execution.controller.baseline,
            policy_sha256=sha(POLICY), expected_policy_sha256=sha(POLICY))

    def test_actual_maintenance_report_recomputes_without_relabelling(self):
        report = json.loads(CAPTURE.read_bytes())
        original = copy.deepcopy(report)
        proof = self.verify(report)
        self.assertEqual('PASS_MAINTENANCE_ONLY', proof['status'])
        self.assertFalse(proof['measurement_eligible'])
        self.assertEqual(original, report)

    def test_forged_pass_policy_hash_and_summary_are_rejected(self):
        original = json.loads(CAPTURE.read_bytes())
        mutations = [lambda r: r.update(status='PASS'), lambda r: r.update(measurement_eligible=True),
            lambda r: r.update(maintenance=False), lambda r: r.update(policy_sha256='0' * 64),
            lambda r: r.update(expected_policy_sha256='0' * 64),
            lambda r: r.update(at=r['at'] + 1), lambda r: r['pods'][0].update(restarts=0)]
        for index, mutate in enumerate(mutations):
            with self.subTest(index=index):
                report = copy.deepcopy(original)
                mutate(report)
                with self.assertRaises(ValueError):
                    self.verify(report)

    def test_existing_output_artifacts_fail_before_any_api_access(self):
        for which in ('journal', 'report'):
            with self.subTest(which=which), scratch_directory() as directory:
                base = Path(directory)
                journal, report = base / 'operator.jsonl', base / 'operator.json'
                existing = journal if which == 'journal' else report
                existing.write_bytes(b'unit-retained-evidence')
                with self.assertRaisesRegex(ValueError, 'explicit recovery'):
                    run_operation(POLICY, POLICY, CAPTURE, journal, report, study='unit-study')
                self.assertEqual(b'unit-retained-evidence', existing.read_bytes())
                self.assertEqual([existing], list(base.iterdir()))

    def test_output_input_alias_and_invalid_study_fail_without_mutation(self):
        with scratch_directory() as directory:
            base = Path(directory)
            with self.assertRaises(ValueError):
                run_operation(POLICY, POLICY, CAPTURE, base / 'same', base / 'same', study='unit-study')
            with self.assertRaises(ValueError):
                run_operation(POLICY, POLICY, CAPTURE, base / 'journal', base / 'report', study='../invalid')
            self.assertEqual([], list(base.iterdir()))


if __name__ == '__main__':
    unittest.main()
