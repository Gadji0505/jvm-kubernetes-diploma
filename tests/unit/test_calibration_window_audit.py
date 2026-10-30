"""Recorded CPU/MIXED windows exercise shared rules; no new allocation results."""
from __future__ import annotations

import copy
import json
import sys
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
from verify_calibration_window import verify
from jvm_optimizer.configuration import DirectRunConfiguration, load_configuration
from verify_allocation_pilot import frozen, verify as verify_allocation
from test_online import scratch_directory


class CalibrationWindowAuditTests(unittest.TestCase):
    def test_real_third_allocation_checks_full_chain(self):
        result = verify_allocation(ROOT / 'docs/evidence/phase-7-allocation-3',
            ROOT / 'docs/evidence/phase-7-allocation-plan-snapshot.zip', 3)
        self.assertTrue(result['accepted'] and result['predecessor_checked'])
        self.assertEqual(12000, result['window']['metrics']['succeeded'])

    def test_real_second_allocation_checks_predecessor(self):
        result = verify_allocation(ROOT / 'docs/evidence/phase-7-allocation-2',
            ROOT / 'docs/evidence/phase-7-allocation-plan-snapshot.zip', 2)
        self.assertTrue(result['accepted'])
        self.assertTrue(result['predecessor_checked'])
        self.assertEqual(12000, result['window']['metrics']['succeeded'])

    def test_real_first_allocation_session(self):
        result = verify_allocation(ROOT / 'docs/evidence/phase-7-allocation-1',
            ROOT / 'docs/evidence/phase-7-allocation-plan-snapshot.zip', 1)
        self.assertTrue(result['accepted'])
        self.assertEqual(12000, result['window']['metrics']['succeeded'])

    def test_actual_frozen_allocation_policies(self):
        snapshot = ROOT / 'docs/evidence/phase-7-allocation-plan-snapshot.zip'
        for index in (1, 2, 3):
            document, _, row = frozen(snapshot, index)
            self.assertEqual((1024, 4096, 16384)[index - 1], row['allocation_kib'])
            self.assertEqual(1, document.strategy.total_trials)

    def test_changed_frozen_config_bytes_are_rejected(self):
        snapshot = ROOT / 'docs/evidence/phase-7-allocation-plan-snapshot.zip'
        with scratch_directory() as directory:
            path = Path(directory) / 'damaged.zip'
            with zipfile.ZipFile(snapshot) as source, zipfile.ZipFile(path, 'w') as target:
                for name in source.namelist():
                    raw = source.read(name)
                    if name == 'pilot-allocation-1.json':
                        raw += b' '
                    target.writestr(name, raw)
            with self.assertRaises(AssertionError):
                frozen(path, 1)

    def window(self, name):
        directory = ROOT / 'docs/evidence' / name
        document = load_configuration(directory / 'configuration.json')
        assert isinstance(document, DirectRunConfiguration)
        event = next(json.loads(line)['event'] for line in (directory / 'operations.jsonl').read_bytes().splitlines()
            if json.loads(line)['event']['kind'] == 'controller_measurement')
        trial = json.loads((directory / 'verification.json').read_bytes())['trials'][0]
        return directory, document, event, trial

    def test_real_cpu_and_mixed_calibrations(self):
        for name, scale in (('phase-7-cpu-pilot', 1.25), ('phase-7-pressure-pilot', 2.5)):
            args = self.window(name)
            self.assertEqual('accepted', verify(*args, scale)['outcome']['category'])

    def test_wrong_scale_cannot_match_recorded_header(self):
        with self.assertRaises(AssertionError):
            verify(*self.window('phase-7-cpu-pilot'), 2.5)

    def test_changed_controller_label_is_rejected(self):
        directory, document, event, original = self.window('phase-7-cpu-pilot')
        trial = copy.deepcopy(original)
        trial['keep_candidate'] = False
        with self.assertRaisesRegex(AssertionError, 'Independent acceptance label differs'):
            verify(directory, document, event, trial, 1.25)

    def test_changed_prometheus_measurement_is_rejected(self):
        directory, document, original, trial = self.window('phase-7-cpu-pilot')
        event, trial = copy.deepcopy(original), copy.deepcopy(trial)
        event['report']['measurement']['cpu_mean_cores'] += .1
        trial['measurement'] = event['report']['measurement']
        with self.assertRaisesRegex(AssertionError, 'Prometheus reduction mismatch'):
            verify(directory, document, event, trial, 1.25)
