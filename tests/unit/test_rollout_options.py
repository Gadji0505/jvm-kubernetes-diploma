from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / '.tools/python'))
sys.path.insert(0, str(ROOT / 'src/optimizer-engine'))
sys.path.insert(0, str(ROOT / 'src/load-generator'))
from jvm_optimizer.actuation import ActuationError
from jvm_optimizer.domain import Configuration
from jvm_optimizer.rollout import configured_spec, heap_options


class RolloutOptionsTests(unittest.TestCase):
    def setUp(self):
        self.config = Configuration(128, 640, 500, 1000, 512, 1024)
        self.spec = {'replicas': 2, 'strategy': {'type': 'RollingUpdate'}, 'template': {'spec': {'containers': [
            {'name': 'target', 'image': 'target:fixed', 'env': [
                {'name': 'JAVA_TOOL_OPTIONS', 'value': '-Dlabel="two words" -XX:+UseG1GC -Xmx512m -Xms64m'},
                {'name': 'KEEP', 'value': 'retained'}], 'resources': {
                    'requests': {'cpu': '500m', 'memory': '512Mi', 'ephemeral-storage': '16Mi'},
                    'limits': {'cpu': '1', 'memory': '1Gi'}}}]}}}

    def test_heap_tokens_replaced_without_requoting_other_flags(self):
        self.assertEqual('-Dlabel="two words" -Xms128m -XX:+UseG1GC -Xmx640m',
            heap_options('-Dlabel="two words" -Xms64m -XX:+UseG1GC "-Xmx512m"', self.config))
        self.assertEqual('-Dpath=C:\\Temp -Xmx640m -Xms128m', heap_options('-Dpath=C:\\Temp -Xmx256m -Xmx512m', self.config))
        self.assertEqual('-Xms128m -Xmx640m', heap_options('', self.config))
        self.assertEqual('-Dlabel=two\u00a0words -Xmx640m -Xms128m',
            heap_options('-Dlabel=two\u00a0words -Xmx512m', self.config))
        with self.assertRaises(ActuationError):
            heap_options('-Dname="broken', self.config)

    def test_only_target_heap_and_resources_change(self):
        initial = copy.deepcopy(self.spec)
        result = configured_spec(self.spec, 'target', self.config)
        self.assertEqual(initial, self.spec)
        target = result['template']['spec']['containers'][0]
        self.assertEqual('target:fixed', target['image'])
        self.assertEqual({'name': 'KEEP', 'value': 'retained'}, target['env'][1])
        self.assertEqual('16Mi', target['resources']['requests']['ephemeral-storage'])
        self.assertEqual(initial['strategy'], result['strategy'])
        self.assertIn('-Xmx640m', target['env'][0]['value'])

    def test_ambiguous_option_sources_rejected_before_write(self):
        for variant in ('valueFrom', 'duplicate', 'other_options', 'command'):
            spec = copy.deepcopy(self.spec)
            c = spec['template']['spec']['containers'][0]
            if variant == 'valueFrom':
                c['env'][0] = {'name': 'JAVA_TOOL_OPTIONS', 'valueFrom': {'configMapKeyRef': {'name': 'options'}}}
            elif variant == 'duplicate':
                c['env'].append(copy.deepcopy(c['env'][0]))
            elif variant == 'other_options':
                c['env'].append({'name': '_JAVA_OPTIONS', 'value': '-Xmx1g'})
            else:
                c['args'] = ['-Xmx1g']
            with self.assertRaises(ActuationError):
                configured_spec(spec, 'target', self.config)
