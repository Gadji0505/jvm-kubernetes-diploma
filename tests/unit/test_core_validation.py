"""Regression coverage with recorded pilot audits and their original pinned plans."""
from __future__ import annotations

import hashlib
import json
import unittest
from pathlib import Path

from research.core_validation import prepare
from research.prepare_campaign_plan import prepare as prepare_search
from jvm_optimizer.campaign_schedule import ABLATION_FROZEN_AXES, load_plan
from jvm_optimizer.configuration import load_configuration, DirectRunConfiguration, RunConfiguration
from jvm_optimizer.journal import canonical
from scripts.render_optimizer_job import render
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

    def test_ablation_validation_seeds_are_matched_and_freeze_the_search_result(self):
        template = load_configuration(EVIDENCE / 'core-comparison-plan/core-comparison-b001-bo-hybrid.json')
        assert isinstance(template, RunConfiguration)
        plan, configs = prepare_search(template, study='axis-validation-test', blocks=1, order_seed=14,
            trial_seed=25, scales=(1.0,), methods=tuple(ABLATION_FROZEN_AXES))
        sha = hashlib.sha256(plan).hexdigest()
        matched_seeds: set[tuple[int, ...]] = set()
        search_seeds: set[int] = set()
        with scratch_directory() as scratch:
            path = Path(scratch) / 'plan.json'
            path.write_bytes(plan)
            for session, config in configs.items():
                bound = load_plan(path, sha, session)
                search_seeds.add(bound.arm.traffic_seed)
                path.with_name(session + '.json').write_bytes(config.canonical_bytes)
                audit = path.with_name(session + '-audit.json')
                baseline = template.controller.baseline.to_dict()
                document = dict(status='PASS', campaign=bound.binding(), session=session, attempts=1,
                    unused_attempts=0, trials=[dict(trial=1, mode='baseline', keep_candidate=True,
                                                  configuration=baseline)])
                audit.write_bytes(canonical(document))
                output = path.parent / session
                selection = prepare(path, sha, audit, output)
                self.assertEqual(baseline, selection['configuration'])
                windows = selection['windows']
                matched_seeds.add(tuple(item['traffic_seed'] for item in windows))
                for item in windows:
                    folder = output / f"window-{item['window']}"
                    fixed = load_configuration(folder / (item['session'] + '.json'))
                    assert isinstance(fixed, DirectRunConfiguration)
                    window = load_plan(folder / 'plan.json', item['plan_sha256'], item['session'])
                    window.validate_config(fixed)
                    render(fixed, image='runner@sha256:' + 'a' * 64, job='jvm-' + item['session'],
                           session=item['session'], mode='new', campaign=window, active_deadline_seconds=900)
                    self.assertEqual(baseline, fixed.execution.controller.baseline.to_dict())
                if bound.arm.method == 'bo-hybrid-jvm-only':
                    baseline['cpu_request_m'] += template.space.axes[2].step
                    audit.write_bytes(canonical(document))
                    with self.assertRaisesRegex(ValueError, 'frozen ablation axis'):
                        prepare(path, sha, audit, path.parent / 'corrupt-validation')
        self.assertEqual(1, len(matched_seeds))
        seeds, = matched_seeds
        self.assertEqual(2, len(set(seeds)))
        self.assertTrue(set(seeds).isdisjoint(search_seeds | {880002, 880003}))
