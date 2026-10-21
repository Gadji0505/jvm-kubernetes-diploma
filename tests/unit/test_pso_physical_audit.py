"""Regression checks on the recorded physical PSO trace, never synthetic JVM data."""
from __future__ import annotations

import copy
import json
import shutil
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
from verify_pso_kinematics import verify
from test_online import scratch_directory

TRACE = ROOT / 'docs/evidence/phase-7-direct-pso'


class PsoPhysicalAuditTests(unittest.TestCase):
    def test_actual_trace_has_initial_and_two_velocity_updates(self):
        result = verify(TRACE)
        self.assertEqual(6, result['physical_attempts'])
        self.assertEqual(5, result['population_evaluations'])
        self.assertEqual(1026, result['segment_seed'])
        self.assertEqual([{'kind': 'initial_population', 'rows': 2},
            {'kind': 'velocity_update', 'inertia': .7, 'rows': 2},
            {'kind': 'velocity_update', 'inertia': .5, 'rows': 1}], result['batches'])
        self.assertLessEqual(result['max_raw_coordinate_error'], 1e-14)

    def test_corrupted_initial_or_updated_coordinate_fails_the_equation_check(self):
        # Deliberately corrupted COPIES test the auditor; original measured data
        # are never altered or presented as a successful run.
        for trial in (2, 4):
            with self.subTest(trial=trial), scratch_directory() as directory:
                cloned = Path(directory) / 'corrupted-copy'
                shutil.copytree(TRACE, cloned)
                path = cloned / 'model.jsonl'
                records = [json.loads(line) for line in path.read_bytes().splitlines()]
                proposal = next(row['event'] for row in records if row['event']['kind'] == 'direct_proposal'
                    and row['event']['proposal']['trial_id'] == trial)
                value = proposal['raw_point'][0]
                proposal['raw_point'][0] = value + .01 if value <= .98 else value - .01
                path.write_text(''.join(json.dumps(row) + '\n' for row in records), encoding='utf-8')
                with self.assertRaisesRegex(AssertionError, 'PSO raw coordinate mismatch'):
                    verify(cloned)

    def test_changed_real_feedback_reverses_best_and_cannot_match_recorded_velocity(self):
        with scratch_directory() as directory:
            cloned = Path(directory) / 'corrupted-feedback-copy'
            shutil.copytree(TRACE, cloned)
            path = cloned / 'verification.json'
            audit = json.loads(path.read_bytes())
            original = copy.deepcopy(audit)
            initial = audit['trials'][1:3]
            best = min(initial, key=lambda row: row['objective'])
            best['objective'] = max(row['objective'] for row in initial) + 100
            path.write_text(json.dumps(audit), encoding='utf-8')
            with self.assertRaisesRegex(AssertionError, 'PSO raw coordinate mismatch'):
                verify(cloned)
            self.assertEqual(original, json.loads((TRACE / 'verification.json').read_bytes()))


if __name__ == '__main__':
    unittest.main()
