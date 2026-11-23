"""Regression coverage with recorded pilot audits and their original pinned plans."""
from __future__ import annotations

import json
import unittest
from pathlib import Path

from research.core_validation import prepare
from jvm_optimizer.campaign_schedule import load_plan
from jvm_optimizer.configuration import load_configuration, DirectRunConfiguration
from test_online import scratch_directory

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE = ROOT / 'docs/evidence'


class ValidationAssemblyTests(unittest.TestCase):
    def test_two_windows_use_the_last_accepted_candidate_and_new_seed(self):
        plan = EVIDENCE / 'core-pilot-250-plan/plan.json'
        sha = plan.with_suffix('.sha256').read_text().strip()
        audit = EVIDENCE / 'core-pilot-250-runtime/core-pilot-250-b001-bo-hybrid/verification.json'
        expected = json.loads(audit.read_bytes())['trials'][-1]['configuration']
        with scratch_directory() as scratch:
            output = Path(scratch) / 'validation'
            result = prepare(plan, sha, audit, output)
            self.assertEqual('VALIDATION_PREPARED', result['status'])
            self.assertEqual(expected, result['configuration'])
            self.assertEqual(4, result['selected_trial'])
            for n, seed in ((1, 880002), (2, 880003)):
                folder = output / f'window-{n}'
                name = f'core-val-b001-bo-hybrid-w{n}'
                config = load_configuration(folder / f'{name}.json')
                assert isinstance(config, DirectRunConfiguration)
                sel = load_plan(folder/'plan.json', (folder/'plan.sha256').read_text().strip(), name)
                sel.validate_config(config)
                self.assertEqual(expected, config.execution.controller.baseline.to_dict())
                self.assertEqual(seed, config.execution.traffic.runner.seed)
                self.assertEqual('static', config.strategy.method)
                self.assertEqual(1, config.strategy.total_trials)

    def test_rejected_baseline_is_recorded_without_validation_windows(self):
        plan = EVIDENCE / 'core-pilot-plan/plan.json'
        sha = plan.with_suffix('.sha256').read_text().strip()
        audit = EVIDENCE / 'core-pilot-runtime/core-pilot-b001-direct-static/verification.json'
        with scratch_directory() as scratch:
            output = Path(scratch) / 'validation'
            result = prepare(plan, sha, audit, output)
            self.assertEqual('NO_ADMISSIBLE_BASELINE', result['status'])
            self.assertEqual(['selection.json'], [p.name for p in output.iterdir()])
