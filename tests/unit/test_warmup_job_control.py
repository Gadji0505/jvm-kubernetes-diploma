"""Real recorded Job/ConfigMap contracts and explicitly damaged status copies."""
import copy
import json
import sys
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
from warmup_job_control import reconcile, slot, verify_config_map


class WarmupJobControlTests(unittest.TestCase):
    def setUp(self):
        with zipfile.ZipFile(ROOT / 'docs/evidence/phase-7-allocation-plan-snapshot.zip') as z:
            manifest = json.loads(z.read('phase-7-allocation-1-job.json'))
        self.cm, self.job = manifest['items']
        self.actual = json.loads((ROOT / 'docs/evidence/phase-7-allocation-1-terminal.json').read_bytes())
        # kubectl create on a List emitted consecutive JSON objects, not a List
        # response. Keep the original receipt unchanged and decode its first CM.
        receipt = (ROOT / 'docs/evidence/phase-7-allocation-1-created.json').read_text(encoding='utf-8-sig')
        self.actual_cm, _ = json.JSONDecoder().raw_decode(receipt.lstrip())
        self.assertEqual('ConfigMap', self.actual_cm['kind'])
        self.uid = self.actual['metadata']['uid']

    def test_recorded_terminal_and_config_map_identity(self):
        result = reconcile(self.job, self.actual, recorded_uid=self.uid, create_intent=True)
        self.assertEqual(('terminal', self.uid, 'Complete'), (result.action, result.uid, result.outcome))
        cm_uid = self.actual_cm['metadata']['uid']
        self.assertEqual(cm_uid, verify_config_map(self.cm, self.actual_cm, cm_uid))

    def test_nonterminal_copy_remains_observation_not_retry(self):
        changed = copy.deepcopy(self.actual)
        changed['status'] = {'active': 1}
        self.assertEqual('observe', reconcile(self.job, changed, recorded_uid=self.uid, create_intent=True).action)

    def test_missing_recorded_job_and_unowned_job_cannot_restart(self):
        with self.assertRaisesRegex(ValueError, 'disappeared'):
            reconcile(self.job, None, recorded_uid=self.uid, create_intent=True)
        with self.assertRaisesRegex(ValueError, 'without durable create intent'):
            reconcile(self.job, self.actual, recorded_uid=None, create_intent=False)
        self.assertEqual('create', reconcile(self.job, None, recorded_uid=None, create_intent=True).action)
        with self.assertRaisesRegex(ValueError, 'Uncertain create'):
            reconcile(self.job, None, recorded_uid=None, create_intent=True, create_attempted=True)
        self.assertEqual('terminal', reconcile(self.job, self.actual, recorded_uid=None,
            create_intent=True, create_attempted=True).action)

    def test_changed_identity_command_or_config_rejected(self):
        for mutation in ('uid', 'args', 'command', 'volume_mode'):
            changed = copy.deepcopy(self.actual)
            if mutation == 'uid':
                changed['metadata']['uid'] = 'another-job'
            elif mutation == 'volume_mode':
                changed['spec']['template']['spec']['volumes'][1]['configMap']['defaultMode'] = 511
            else:
                c = changed['spec']['template']['spec']['containers'][0]
                c[mutation] = ['unexpected']
            with self.subTest(mutation=mutation), self.assertRaises(AssertionError):
                reconcile(self.job, changed, recorded_uid=self.uid, create_intent=True)
        changed = copy.deepcopy(self.actual_cm)
        changed['data']['run.json'] += ' '
        with self.assertRaises(AssertionError):
            verify_config_map(self.cm, changed)

    def test_actual_prepared_bundle_reconstructs_slot_without_mutation(self):
        prepared = slot(ROOT / 'docs/evidence/phase-7-warmup-prepared-v2.zip', 1)
        self.assertEqual(160, prepared.configuration.execution.traffic.warmup_s)
        self.assertEqual('warmup-7-b1-alloc-w160', prepared.job['metadata']['labels']['jvm-opt/session'])
