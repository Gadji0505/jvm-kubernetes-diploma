"""Actual completed operator reports/journals and damaged copies, no new rollout."""
import copy
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
from warmup_initialization import check_lag, exact_file, verify_reports
from test_online import scratch_directory

EVIDENCE = ROOT / 'docs/evidence'
FIRST = EVIDENCE / 'phase-7-cohort-refresh-192.json'
SECOND = EVIDENCE / 'phase-7-cohort-refresh-128.json'
PREFLIGHT = EVIDENCE / 'phase-7-allocation-preflight.json'
JOURNALS = (EVIDENCE / 'phase-7-cohort-refresh-192.jsonl', EVIDENCE / 'phase-7-cohort-refresh-128.jsonl')


class WarmupInitializationTests(unittest.TestCase):
    def test_actual_two_rollouts_bind_to_journals_and_final_preflight(self):
        result = verify_reports(FIRST, SECOND, PREFLIGHT, *JOURNALS)
        expected = json.loads(PREFLIGHT.read_bytes())
        self.assertEqual({p['uid'] for p in expected['pods']}, {p[0] for p in result['cohort']})
        self.assertEqual(2, len(result['cohort']))
        self.assertEqual(64, len(result['report_sha256']))

    def test_changed_report_cannot_override_actual_journal(self):
        with scratch_directory() as directory:
            path = Path(directory) / 'changed.json'
            report = json.loads(SECOND.read_bytes())
            report['after']['pods'][0]['identity']['jvm_run_id'] = 'changed-runtime'
            path.write_text(json.dumps(report), encoding='utf-8')
            with self.assertRaisesRegex(AssertionError, 'differs from durable journal'):
                verify_reports(FIRST, path, PREFLIGHT, *JOURNALS)

    def test_final_preflight_with_another_cohort_is_rejected(self):
        with scratch_directory() as directory:
            path = Path(directory) / 'changed-preflight.json'
            report = json.loads(PREFLIGHT.read_bytes())
            report['pods'][0]['uid'] = 'another-pod'
            path.write_text(json.dumps(report), encoding='utf-8')
            with self.assertRaisesRegex(AssertionError, 'Final preflight differs'):
                verify_reports(FIRST, SECOND, path, *JOURNALS)

    def test_lag_boundaries_and_nonfinite_values(self):
        self.assertEqual(0, check_lag(100, 100))
        self.assertEqual(60, check_lag(100, 160))
        for start, end in ((100, 99), (100, 160.0001), (True, 2), (float('nan'), 1), (0, float('inf'))):
            with self.assertRaises(ValueError):
                check_lag(start, end)

    def test_existing_operator_evidence_is_never_overwritten(self):
        with scratch_directory() as directory:
            path = Path(directory) / 'artifact.json'
            exact_file(path, b'original\n')
            exact_file(path, b'original\n')
            with self.assertRaises(ValueError):
                exact_file(path, b'changed\n')
            self.assertEqual(b'original\n', path.read_bytes())
