"""Recorded hybrid math and resume continuity; damaged data exist only in test copies."""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
from verify_chemotaxis_trace import verify as verify_equations
from verify_session_continuity import verify as verify_continuity
from test_online import scratch_directory

TRACE = ROOT / 'docs/evidence/phase-7-direct-hybrid'
INITIAL = ROOT / 'docs/evidence/phase-7-direct-hybrid-initial-failure'


def replace_exported_file(directory: Path, name: str, data: bytes) -> None:
    """Reseal a deliberately altered copy to exercise the semantic prefix guard."""
    (directory / name).write_bytes(data)
    path = directory / 'export-manifest.json'
    manifest = json.loads(path.read_bytes())
    row = next(item for item in manifest['files'] if item['path'] == name)
    row['bytes'], row['sha256'] = len(data), hashlib.sha256(data).hexdigest()
    path.write_text(json.dumps(manifest), encoding='utf-8')


class HybridPhysicalAuditTests(unittest.TestCase):
    def test_actual_trace_executes_pso_and_chemotaxis(self):
        result = verify_equations(TRACE)
        self.assertEqual('hybrid', result['method'])
        self.assertEqual(6, result['physical_attempts'])
        self.assertEqual(5, result['population_evaluations'])
        self.assertEqual(['initial_population', 'pso_velocity', 'chemotaxis'], [s['kind'] for s in result['stages']])
        self.assertEqual([2, 2, 1], [s['rows'] for s in result['stages']])
        self.assertAlmostEqual(.7, result['stages'][1]['inertia'])
        self.assertEqual([], result['reproduction_cycles'])
        self.assertLessEqual(result['max_raw_coordinate_error'], 1e-14)

    def test_changed_initial_pso_or_chemotaxis_coordinate_is_detected(self):
        for trial in (2, 4, 6):
            with self.subTest(trial=trial), scratch_directory() as directory:
                cloned = Path(directory) / 'damaged-hybrid-coordinates'
                shutil.copytree(TRACE, cloned)
                path = cloned / 'model.jsonl'
                records = [json.loads(line) for line in path.read_bytes().splitlines()]
                event = next(row['event'] for row in records if row['event']['kind'] == 'direct_proposal'
                    and row['event']['proposal']['trial_id'] == trial)
                value = event['raw_point'][0]
                event['raw_point'][0] = value + .01 if value <= .98 else value - .01
                path.write_text(''.join(json.dumps(row) + '\n' for row in records), encoding='utf-8')
                with self.assertRaisesRegex(AssertionError, 'Chemotaxis raw coordinate mismatch'):
                    verify_equations(cloned)

    def test_changed_initial_best_feedback_breaks_recorded_hybrid_motion(self):
        with scratch_directory() as directory:
            cloned = Path(directory) / 'damaged-hybrid-feedback'
            shutil.copytree(TRACE, cloned)
            path = cloned / 'verification.json'
            audit = json.loads(path.read_bytes())
            initial = audit['trials'][1:3]
            best = min(initial, key=lambda row: row['objective'])
            best['objective'] = max(row['objective'] for row in initial) + 100
            path.write_text(json.dumps(audit), encoding='utf-8')
            with self.assertRaisesRegex(AssertionError, 'Chemotaxis raw coordinate mismatch'):
                verify_equations(cloned)

    def test_resume_preserves_original_three_journals_verbatim(self):
        result = verify_continuity(INITIAL, TRACE)
        self.assertTrue(result['configuration_unchanged'])
        self.assertEqual([2, 1, 1], [row['prefix_events'] for row in result['journals']])
        self.assertTrue(all(row['final_events'] > row['prefix_events'] for row in result['journals']))

    def test_self_consistent_foreign_journal_header_cannot_replace_prefix(self):
        with scratch_directory() as directory:
            cloned = Path(directory) / 'foreign-prefix-copy'
            shutil.copytree(INITIAL, cloned)
            foreign = (ROOT / 'docs/evidence/phase-7-direct-static/model.jsonl').read_bytes().splitlines(keepends=True)[0]
            replace_exported_file(cloned, 'model.jsonl', foreign)
            with self.assertRaisesRegex(AssertionError, 'Journal prefix changed'):
                verify_continuity(cloned, TRACE)

    def test_resealed_configuration_change_is_not_same_campaign(self):
        with scratch_directory() as directory:
            cloned = Path(directory) / 'different-config-copy'
            shutil.copytree(INITIAL, cloned)
            config = json.loads((cloned / 'configuration.json').read_bytes())
            config['strategy']['seed'] += 1
            replace_exported_file(cloned, 'configuration.json', json.dumps(config).encode('utf-8'))
            with self.assertRaisesRegex(AssertionError, 'Campaign configuration changed'):
                verify_continuity(cloned, TRACE)


if __name__ == '__main__':
    unittest.main()
