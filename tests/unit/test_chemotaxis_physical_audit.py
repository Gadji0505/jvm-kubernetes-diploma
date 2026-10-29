"""Audit actual BFO feedback; deliberately damaged copies are negative tests only."""
from __future__ import annotations

import json
import shutil
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
from verify_chemotaxis_trace import verify
from test_online import scratch_directory

TRACE = ROOT / 'docs/evidence/phase-7-direct-bfo'


class ChemotaxisPhysicalAuditTests(unittest.TestCase):
    def test_actual_trace_has_feedback_selected_second_swim(self):
        result = verify(TRACE)
        self.assertEqual(6, result['physical_attempts'])
        self.assertEqual(5, result['population_evaluations'])
        self.assertEqual(1026, result['segment_seed'])
        stages = result['stages']
        self.assertEqual(['initial_population', 'chemotaxis', 'chemotaxis'], [s['kind'] for s in stages])
        self.assertEqual([2, 2, 1], [s['rows'] for s in stages])
        self.assertEqual([1], stages[1]['improved_particles'])
        self.assertEqual([1], stages[2]['active_particles'])
        self.assertEqual([], stages[2]['improved_particles'])
        self.assertEqual([], result['reproduction_cycles'])
        self.assertLessEqual(result['max_raw_coordinate_error'], 1e-14)

    def test_changed_initial_tumble_or_swim_coordinate_is_detected(self):
        for trial in (2, 4, 6):
            with self.subTest(trial=trial), scratch_directory() as directory:
                cloned = Path(directory) / 'damaged-coordinates'
                shutil.copytree(TRACE, cloned)
                path = cloned / 'model.jsonl'
                records = [json.loads(line) for line in path.read_bytes().splitlines()]
                proposal = next(row['event'] for row in records if row['event']['kind'] == 'direct_proposal'
                    and row['event']['proposal']['trial_id'] == trial)
                value = proposal['raw_point'][0]
                proposal['raw_point'][0] = value + .01 if value <= .98 else value - .01
                path.write_text(''.join(json.dumps(row) + '\n' for row in records), encoding='utf-8')
                with self.assertRaisesRegex(AssertionError, 'Chemotaxis raw coordinate mismatch'):
                    verify(cloned)

    def test_feedback_without_improvement_cannot_explain_recorded_second_swim(self):
        original = (TRACE / 'verification.json').read_bytes()
        with scratch_directory() as directory:
            cloned = Path(directory) / 'damaged-feedback'
            shutil.copytree(TRACE, cloned)
            path = cloned / 'verification.json'
            audit = json.loads(path.read_bytes())
            rows = {row['trial']: row for row in audit['trials']}
            rows[5]['objective'] = rows[3]['objective'] + 100
            path.write_text(json.dumps(audit), encoding='utf-8')
            with self.assertRaisesRegex(AssertionError, 'Chemotaxis raw coordinate mismatch'):
                verify(cloned)
        self.assertEqual(original, (TRACE / 'verification.json').read_bytes())


if __name__ == '__main__':
    unittest.main()
