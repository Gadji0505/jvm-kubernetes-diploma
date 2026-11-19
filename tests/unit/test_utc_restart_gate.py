import copy
import unittest

from analysis.study_bundle import document
from recovery.utc_restart import ATTESTATION, MAINTENANCE
from recovery.utc_restart_gate import verify_current


class RestartLiveGateTests(unittest.TestCase):
    def test_actual_snapshot_matches_and_subsequent_restart_is_rejected(self):
        expected = document(ATTESTATION.read_bytes())
        actual = document(MAINTENANCE.read_bytes())
        verify_current(actual, expected)
        changed = copy.deepcopy(actual)
        changed['evidence']['after']['pods'][0]['restarts'] += 1
        with self.assertRaisesRegex(ValueError, 'cohort changed'):
            verify_current(changed, expected)

    def test_measurement_eligibility_cannot_replace_maintenance_status(self):
        expected = document(ATTESTATION.read_bytes())
        actual = document(MAINTENANCE.read_bytes())
        actual['measurement_eligible'] = True
        with self.assertRaisesRegex(ValueError, 'maintenance report'):
            verify_current(actual, expected)
