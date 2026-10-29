"""Audit actual operator rollout and the frozen pilot schedule, without fake measurements."""
from __future__ import annotations

import json
import unittest
from pathlib import Path

from jvm_optimizer.configuration import DirectRunConfiguration, load_configuration
from jvm_optimizer.journal import Journal

ROOT = Path(__file__).resolve().parents[2]


class ResearchInitializationTests(unittest.TestCase):
    def test_actual_operator_rollout_created_independent_initial_configuration(self):
        report = json.loads((ROOT / 'docs/evidence/phase-7-pilot-initialization.json').read_bytes())
        self.assertEqual('PASS', report['status'])
        self.assertTrue(report['no_traffic'])
        self.assertTrue(report['new_pods'])
        before, after = report['before'], report['after']
        self.assertEqual(before['deployment_uid'], after['deployment_uid'])
        self.assertTrue({p['identity']['uid'] for p in before['pods']}.isdisjoint({p['identity']['uid'] for p in after['pods']}))
        self.assertEqual(2, len(after['pods']))
        for pod in after['pods']:
            self.assertEqual((128 * 1024**2, 512 * 1024**2), (pod['initial_heap_bytes'], pod['maximum_heap_bytes']))
            self.assertEqual({'cpu_request_m': 500, 'cpu_limit_m': 1000,
                'memory_request_bytes': 512 * 1024**2, 'memory_limit_bytes': 1024 * 1024**2}, pod['applied_resources'])
            self.assertEqual(pod['desired_resources'], pod['applied_resources'])
            self.assertEqual(0, pod['restarts'])
            self.assertEqual(0, pod['memory_events']['oom_kills'])

    def test_real_operator_journal_has_accepted_intent_and_no_optimizer_observation(self):
        with Journal(ROOT / 'docs/evidence/phase-7-pilot-initialization.jsonl') as journal:
            self.assertEqual('research_baseline_initialization', journal.events[0]['kind'])
            self.assertEqual('research_baseline_ready', journal.events[-1]['kind'])
            accepted = [event for event in journal.events if event['kind'] == 'rollout_write_pending'
                and event['intent']['state'] == 'accepted']
            self.assertEqual(1, len(accepted))
            self.assertEqual(['applying', 'applied', 'accepted'], [event['state'] for event in journal.events
                if event['kind'] == 'rollout_write_confirmed'])
            self.assertEqual({'research_baseline_initialization', 'research_baseline_ready',
                'rollout_trial_begin', 'rollout_write_pending', 'rollout_write_confirmed'}, {event['kind'] for event in journal.events})

    def test_frozen_pilot_counts_and_configuration_are_independent_of_prior_best(self):
        document = load_configuration(ROOT / 'infra/optimizer/pilot-pressure.json')
        self.assertIsInstance(document, DirectRunConfiguration)
        assert isinstance(document, DirectRunConfiguration)
        self.assertEqual(('static', 5, 29), (document.strategy.method, document.strategy.total_trials, document.strategy.seed))
        self.assertEqual(29, document.execution.traffic.runner.seed)
        self.assertEqual(128, document.execution.controller.baseline.xms_mib)
        self.assertEqual(512, document.execution.controller.baseline.xmx_mib)
        counts = []
        for factor in (2.5, 5, 10, 20, 40):
            stage, = document.execution.traffic.scaled(factor)
            self.assertEqual(stage.start_rps, stage.end_rps)
            counts.append(int(stage.start_rps * stage.duration_s))
        self.assertEqual([3000, 6000, 12000, 24000, 48000], counts)
        self.assertEqual(93000, sum(counts))


if __name__ == '__main__':
    unittest.main()
