from pathlib import Path
import copy
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))
from smoke_vpa import reset_patch, INTENT_ANNOTATION, ROLLOUT_ANNOTATION


class VpaResetTests(unittest.TestCase):
    def baseline(self):
        return {'metadata': {'uid': 'owned', 'resourceVersion': '7', 'annotations': {
            INTENT_ANNOTATION: 'archived-resize', ROLLOUT_ANNOTATION: 'archived-rollout', 'unrelated': 'keep'}},
                'spec': {'replicas': 2, 'template': {'metadata': {'labels': {'app': 'target'}},
                         'spec': {'containers': [{'name': 'target', 'env': [{'name': 'CUSTOM', 'value': 'keep'}]}]}}}}

    def test_conditional_reset_preserves_template_and_archives_only_owned_intents(self):
        baseline = self.baseline()
        original = copy.deepcopy(baseline)
        patch = reset_patch(baseline, baseline, 'run-1')
        self.assertEqual(original, baseline)
        self.assertEqual('/metadata/uid', patch[0]['path'])
        self.assertEqual('/metadata/resourceVersion', patch[1]['path'])
        spec = patch[2]['value']
        self.assertEqual('run-1', spec['template']['metadata']['annotations']['research.jvm-opt/vpa-baseline-reset'])
        self.assertEqual(original['spec']['template']['spec'], spec['template']['spec'])
        self.assertEqual(['/metadata/annotations/research.jvm-opt~1resource-intent',
                          '/metadata/annotations/research.jvm-opt~1rollout-intent'], [p['path'] for p in patch[3:]])

    def test_external_spec_or_identity_change_refuses_reset(self):
        for key in ('uid', 'replicas'):
            original = self.baseline()
            current = copy.deepcopy(original)
            if key == 'uid':
                current['metadata']['uid'] = 'foreign'
            else:
                current['spec']['replicas'] = 3
            with self.subTest(key=key), self.assertRaises(RuntimeError):
                reset_patch(current, original, 'run-1')

    def test_durable_intent_change_refuses_reset(self):
        original = self.baseline()
        current = copy.deepcopy(original)
        current['metadata']['annotations'][INTENT_ANNOTATION] = 'new-operation'
        with self.assertRaises(RuntimeError):
            reset_patch(current, original, 'run-1')
