from __future__ import annotations

import copy
import hashlib
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for directory in ('src/optimizer-engine', 'src/load-generator', 'scripts'):
    sys.path.insert(0, str(ROOT / directory))

from jvm_optimizer.configuration import (DirectRunConfiguration, RunConfiguration,
    execution_configuration, load_configuration, make_optimizer, parse_configuration, validate_trial_budget)
from jvm_optimizer.direct import DirectOptimizer
from jvm_optimizer.online import OnlineOptimizer
from render_optimizer_job import render
from test_domain import MEASUREMENT
from test_online import CONTEXT, scratch_directory


class StrategyConfigurationTests(unittest.TestCase):
    def setUp(self):
        self.execution = json.loads((ROOT / 'infra/optimizer/example.json').read_text(encoding='utf-8'))
        self.raw = {'schema': 2, 'execution': self.execution,
                    'strategy': {'method': 'hybrid', 'total_trials': 5, 'population': 2, 'seed': 31}}

    def parse(self, raw):
        return parse_configuration(json.dumps(raw).encode('utf-8'))

    def test_legacy_schema1_canonical_hash_remains_exactly_the_prechange_value(self):
        config = load_configuration(ROOT / 'infra/optimizer/example.json')
        self.assertIsInstance(config, RunConfiguration)
        self.assertEqual('a153732ca7be1cbcc65507cee5d08a55114e8e1433266a2bde8d01d44fbcf78b',
            hashlib.sha256(config.canonical_bytes).hexdigest())
        self.assertIs(config, execution_configuration(config))
        with scratch_directory() as directory, make_optimizer(Path(directory) / 'bo', config) as model:
            self.assertIsInstance(model, OnlineOptimizer)
            self.assertIn('gp', model.binding_options)

    def test_all_five_strategies_roundtrip_and_construct_concrete_non_gp_models(self):
        for method in ('static', 'random', 'pso', 'bfo', 'hybrid'):
            with self.subTest(method=method), scratch_directory() as directory:
                raw = copy.deepcopy(self.raw)
                raw['strategy']['method'] = method
                config = self.parse(raw)
                self.assertIsInstance(config, DirectRunConfiguration)
                self.assertEqual(config, parse_configuration(config.canonical_bytes))
                self.assertEqual(self.parse(self.execution), execution_configuration(config))
                path = Path(directory) / 'direct'
                with make_optimizer(path, config) as model:
                    self.assertIsInstance(model, DirectOptimizer)
                    proposal = model.ask(CONTEXT, baseline=config.execution.controller.baseline)
                    model.tell(proposal.trial_id, MEASUREMENT)
                    following = model.ask(CONTEXT)
                    self.assertNotIn('gp', model.binding_options)
                    self.assertIsNone(following.predicted_mean)
                with make_optimizer(path, config) as reopened:
                    self.assertEqual(following, reopened.pending)
                    self.assertEqual(1, len(reopened.observations))

    def test_nested_closed_types_and_schema_dispatch_reject_ambiguous_documents(self):
        defects = ((('schema',), True), (('schema',), 3), (('schema',), 2.0),
            (('strategy', 'method'), 'bayesian'), (('strategy', 'total_trials'), True),
            (('strategy', 'seed'), '31'), (('strategy', 'population'), 2.0),
            (('strategy', 'unknown'), 1), (('execution', 'schema'), 2),
            (('execution', 'online', 'foreign'), 'import.module'))
        for path, value in defects:
            with self.subTest(path=path, value=value):
                bad = copy.deepcopy(self.raw)
                node = bad
                for field in path[:-1]:
                    node = node.setdefault(field, {})
                node[path[-1]] = value
                with self.assertRaises(ValueError):
                    self.parse(bad)
        for field in ('strategy', 'execution'):
            bad = copy.deepcopy(self.raw)
            del bad[field]
            with self.assertRaises(ValueError):
                self.parse(bad)
        with self.assertRaises(ValueError):
            parse_configuration(b'{"schema":2,"strategy":{"seed":1,"seed":2}}')

    def test_direct_budget_is_immutable_while_partial_invocations_are_allowed(self):
        config = self.parse(self.raw)
        for total in (1, 2, 5):
            validate_trial_budget(config, total)
        for total in (0, True, 6, 1.0):
            with self.assertRaises(ValueError):
                validate_trial_budget(config, total)
        # Legacy BO retains its existing extendable invocation schedule semantics.
        validate_trial_budget(self.parse(self.execution), 100)

    def test_renderer_keeps_full_envelope_and_rejects_overbudget_traffic(self):
        config = self.parse(self.raw)
        options = dict(image='runner@sha256:' + 'a' * 64, job='direct-1', session='direct-series', mode='new')
        manifest = render(config, trials=2, **options)
        configmap, job = manifest['items']
        self.assertEqual(json.loads(config.canonical_bytes), json.loads(configmap['data']['run.json']))
        self.assertEqual(config.execution.workload.namespace, job['metadata']['namespace'])
        self.assertIn('--trials', job['spec']['template']['spec']['containers'][0]['args'])
        for override in ({'trials': 6}, {'scales': (1,) * 6}):
            with self.assertRaises(ValueError):
                render(config, **(options | override))


if __name__ == '__main__':
    unittest.main()
