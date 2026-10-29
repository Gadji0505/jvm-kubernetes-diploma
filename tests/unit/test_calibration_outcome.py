"""Actual calibration plus explicitly corrupted copies, not performance results."""
from __future__ import annotations

import json
import sys
import unittest
from dataclasses import asdict, replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
from calibration_outcome import classify
from jvm_optimizer.configuration import DirectRunConfiguration, load_configuration
from jvm_optimizer.domain import Measurement


class CalibrationOutcomeTests(unittest.TestCase):
    def setUp(self):
        path = ROOT / 'docs/evidence/phase-7-cpu-pilot'
        document = load_configuration(path / 'configuration.json')
        assert isinstance(document, DirectRunConfiguration)
        self.slo = document.execution.slo
        audit = json.loads((path / 'verification.json').read_bytes())
        self.measurement = Measurement.from_dict(audit['trials'][0]['measurement'])

    def test_actual_accepted_window_has_observation_but_no_imputed_objective(self):
        outcome = classify(self.measurement, self.slo, failure=None)
        self.assertEqual('accepted', outcome.category)
        self.assertTrue(outcome.data_valid and outcome.slo_feasible)
        self.assertEqual('observation', outcome.model_resolution)
        self.assertNotIn('objective', asdict(outcome))

    def test_negative_copies_can_violate_slo_while_remaining_valid_observations(self):
        original = asdict(self.measurement)
        latency = replace(self.measurement, latency_p95_ms=201, latency_p99_ms=250)
        errors = replace(self.measurement, succeeded=1470, failed=30)
        dropped = replace(self.measurement, started=1400, succeeded=1400, dropped=100)
        for copied, expected in ((latency, 'latency_slo'), (errors, 'error_slo'), (dropped, 'completion_slo')):
            with self.subTest(expected=expected):
                result = classify(copied, self.slo, failure=None)
                self.assertEqual('slo_rejected', result.category)
                self.assertTrue(result.data_valid)
                self.assertFalse(result.slo_feasible)
                self.assertEqual('observation', result.model_resolution)
                self.assertIn(expected, result.reasons)
        self.assertEqual(original, asdict(self.measurement))

    def test_invalid_telemetry_is_not_a_valid_training_observation(self):
        copied = replace(self.measurement, coverage_fraction=.5)
        result = classify(copied, self.slo, failure='invalid_measurement:incomplete_telemetry')
        self.assertEqual('invalid_data', result.category)
        self.assertEqual('failure', result.model_resolution)
        self.assertFalse(result.data_valid)
        with self.assertRaises(ValueError):
            classify(copied, self.slo, failure=None)

    def test_missing_or_revoked_measurement_cannot_be_an_accepted_calibration(self):
        result = classify(None, self.slo, failure='recorded_transport_failure')
        self.assertEqual('unmeasured_failure', result.category)
        self.assertIsNone(result.slo_feasible)
        with self.assertRaises(ValueError):
            classify(None, self.slo, failure=None)
        revoked = classify(self.measurement, self.slo, failure=None, revocation='negative_copy_safety_veto')
        self.assertEqual('revoked', revoked.category)
        self.assertEqual('failure', revoked.model_resolution)


if __name__ == '__main__':
    unittest.main()
