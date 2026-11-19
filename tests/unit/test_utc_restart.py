import copy
import unittest

from analysis.study_bundle import document
from jvm_optimizer.journal import Journal
from recovery.utc_restart import MAINTENANCE, OUTPUT, attest, verify_cohort


class UtcRestartTests(unittest.TestCase):
    def test_actual_sealed_history_and_restart_boundary(self):
        proof = attest()
        self.assertEqual(19, proof['first_ordinal'])
        self.assertEqual(111, proof['wal_sequence'])
        self.assertEqual(2, len(proof['cohort']))

    def test_foreign_pod_or_unchanged_jvm_is_rejected(self):
        report = document(MAINTENANCE.read_bytes())
        with Journal(OUTPUT / '18/session/operations.jsonl') as journal:
            measurement, = [e for e in journal.events if e['kind'] == 'controller_measurement']
        previous = measurement['runtime_after']
        for field in ('uid', 'container_id', 'jvm_run_id'):
            altered = copy.deepcopy(report)
            altered['evidence']['after']['pods'][0]['identity'][field] = (
                'foreign-pod' if field == 'uid' else previous['pods'][0]['identity'][field])
            with self.subTest(field=field), self.assertRaises(ValueError):
                verify_cohort(altered, previous)
