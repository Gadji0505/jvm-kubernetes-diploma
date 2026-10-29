"""Guard checks on actual maintenance snapshots, without issuing API writes."""
from __future__ import annotations

import copy
import hashlib
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
from retire_completed_maintenance_intent import plan
from prepare_direct_functional import verify_completed_intents
from jvm_optimizer.actuation import ROLLOUT_ANNOTATION
from jvm_optimizer.journal import Journal


class MaintenanceIntentTests(unittest.TestCase):
    def test_preflight_rejects_the_recorded_maintenance_conflict_before_job_creation(self):
        verify_completed_intents(self.before)
        with self.assertRaisesRegex(ValueError, 'Completed rollout intent differs'):
            verify_completed_intents(self.after)
        result = json.loads((ROOT / 'docs/evidence/phase-7-hybrid-retired-intent.result.json').read_bytes())
        self.assertEqual('PASS', result['status'])
        verify_completed_intents(result['deployment'])

    def test_initial_safety_stop_has_only_headers_and_no_physical_proposal(self):
        directory = ROOT / 'docs/evidence/phase-7-direct-hybrid-initial-failure'
        manifest = json.loads((directory / 'export-manifest.json').read_bytes())
        self.assertEqual('PASS', manifest['status'])
        for row in manifest['files']:
            content = (directory / row['path']).read_bytes()
            self.assertEqual(row['bytes'], len(content))
            self.assertEqual(row['sha256'], hashlib.sha256(content).hexdigest())
        with Journal(directory / 'operations.jsonl') as journal:
            self.assertEqual(['cli_session_started', 'cli_session_error'], [e['kind'] for e in journal.events])
            self.assertEqual('RecoveryRequired', journal.events[-1]['error_type'])
            self.assertIsNone(journal.events[-1]['pending_trial'])
        for name, kind in (('model.jsonl', 'direct_header'), ('trials.jsonl', 'trial_header')):
            with Journal(directory / name) as journal:
                self.assertEqual([kind], [e['kind'] for e in journal.events])
        self.assertFalse((directory / 'requests').exists())

    def setUp(self):
        self.before = json.loads((ROOT / 'docs/evidence/phase-7-hybrid-maintenance-before.json').read_text(encoding='utf-8-sig'))
        self.after = json.loads((ROOT / 'docs/evidence/phase-7-hybrid-maintenance-after.json').read_text(encoding='utf-8-sig'))

    def test_actual_restart_only_plan_preserves_both_snapshots_and_spec(self):
        original = copy.deepcopy((self.before, self.after))
        operations = plan(self.before, self.after)
        self.assertEqual(['test', 'test', 'test', 'test', 'remove'], [p['op'] for p in operations])
        self.assertTrue(operations[-1]['path'].startswith('/metadata/annotations/'))
        self.assertEqual(self.after['spec'], operations[2]['value'])
        self.assertEqual(original, (self.before, self.after))

    def test_pending_intent_cannot_be_retired(self):
        for state in ('applying', 'applied', 'rolling_back'):
            with self.subTest(state=state):
                old, new = copy.deepcopy(self.before), copy.deepcopy(self.after)
                intent = json.loads(old['metadata']['annotations'][ROLLOUT_ANNOTATION])
                intent['state'] = state
                for obj in (old, new):
                    obj['metadata']['annotations'][ROLLOUT_ANNOTATION] = json.dumps(intent)
                with self.assertRaisesRegex(ValueError, 'Only a completed'):
                    plan(old, new)

    def test_changed_resources_or_identity_or_intent_are_rejected(self):
        for change in ('cpu', 'uid', 'intent'):
            with self.subTest(change=change):
                new = copy.deepcopy(self.after)
                if change == 'cpu':
                    new['spec']['template']['spec']['containers'][0]['resources']['limits']['cpu'] = '2'
                elif change == 'uid':
                    new['metadata']['uid'] = 'foreign-deployment'
                else:
                    new['metadata']['annotations'][ROLLOUT_ANNOTATION] = '{}'
                with self.assertRaises(ValueError):
                    plan(self.before, new)

    def test_missing_maintenance_change_or_wrong_durable_baseline_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'explicit restart-annotation'):
            plan(self.before, self.before)
        old = copy.deepcopy(self.before)
        old['spec']['replicas'] = 3
        with self.assertRaisesRegex(ValueError, 'Before snapshot'):
            plan(old, self.after)


if __name__ == '__main__':
    unittest.main()
