from __future__ import annotations

import asyncio
import hashlib
import json
import unittest
from dataclasses import replace
from pathlib import Path

from jvm_optimizer.campaign_schedule import ABLATION_FROZEN_AXES, METHODS, parse_plan
from jvm_optimizer.cli import _arguments, _campaign, _schedule, _verify_campaign_binding, execute
from jvm_optimizer.configuration import DirectRunConfiguration, RunConfiguration, load_configuration, parse_configuration
from jvm_optimizer.journal import Journal, canonical
from jvm_optimizer.online import Proposal
from research.prepare_campaign_plan import prepare
from scripts.render_optimizer_job import render
from test_online import scratch_directory

ROOT = Path(__file__).resolve().parents[2]


class CampaignScheduleTests(unittest.TestCase):
    def setUp(self) -> None:
        config = load_configuration(ROOT / 'infra/optimizer/example.json')
        assert isinstance(config, RunConfiguration)
        self.config = config
        self.scales = (1.0, 2.0, 1.0, 0.9, 1.0, 1.0)
        self.plan, self.configs = prepare(config, study='comparison-test', blocks=2, order_seed=55,
                                          trial_seed=75, scales=self.scales)
        self.sha = hashlib.sha256(self.plan).hexdigest()
        self.static = 'comparison-test-b001-direct-static'
        self.bo = 'comparison-test-b001-bo-hybrid'

    def test_reproducible_complete_blocks_with_fair_seeds_and_budget(self) -> None:
        regenerated, configs = prepare(self.config, study='comparison-test', blocks=2, order_seed=55,
                                       trial_seed=75, scales=self.scales, methods=tuple(reversed(METHODS)))
        self.assertEqual(self.plan, regenerated)
        self.assertEqual(self.configs, configs)
        rows = json.loads(self.plan)['arms']
        self.assertEqual(18, len(rows))
        for block in (1, 2):
            current = [row for row in rows if row['block'] == block]
            self.assertEqual(list(range(1, 10)), [row['order'] for row in current])
            self.assertEqual(set(METHODS), {row['method'] for row in current})
            self.assertEqual(1, len({row['traffic_seed'] for row in current}))
        self.assertEqual(18, len({row['search_seed'] for row in rows}))
        self.assertEqual(2, len({row['traffic_seed'] for row in rows}))
        for session, config in self.configs.items():
            bound = parse_plan(self.plan, self.sha, session)
            bound.validate_config(config)
            self.assertEqual(self.scales, bound.scales)
            if isinstance(config, DirectRunConfiguration):
                self.assertEqual(len(self.scales), config.strategy.total_trials)

    def test_programmatic_template_uses_typed_config_bytes_after_disk_roundtrip(self) -> None:
        template = replace(self.config, traffic=replace(self.config.traffic, warmup_s=160))
        plan, configs = prepare(template, study='int-warmup', blocks=1, order_seed=55, trial_seed=75,
                                scales=self.scales)
        digest = hashlib.sha256(plan).hexdigest()
        for session, config in configs.items():
            parsed = parse_configuration(config.canonical_bytes + b'\n')
            parse_plan(plan, digest, session).validate_config(parsed)

    def test_ablation_preserves_common_policy_and_seals_each_axis_mask(self) -> None:
        template = load_configuration(ROOT / 'docs/evidence/core-comparison-plan/core-comparison-b001-bo-hybrid.json')
        assert isinstance(template, RunConfiguration)
        methods = tuple(ABLATION_FROZEN_AXES)
        options = dict(study='axis-test', blocks=2, order_seed=71, trial_seed=90, scales=(1.0,) * 12)
        plan, configs = prepare(template, **options, methods=methods)
        self.assertEqual((plan, configs), prepare(template, **options, methods=methods[::-1]))
        with self.assertRaisesRegex(ValueError, 'three axis modes'):
            prepare(template, **options, methods=methods[:2])
        sha = hashlib.sha256(plan).hexdigest()
        for session, config in configs.items():
            assert isinstance(config, RunConfiguration)
            bound = parse_plan(plan, sha, session)
            bound.validate_config(parse_configuration(config.canonical_bytes))
            self.assertEqual(template.space, config.space)
            self.assertEqual(template.objective, config.objective)
            self.assertEqual(template.slo, config.slo)
            self.assertEqual(template.online.search, config.online.search)
            self.assertEqual(template.controller.baseline, config.controller.baseline)
            self.assertEqual(template.traffic, replace(config.traffic,
                runner=replace(config.traffic.runner, seed=template.traffic.runner.seed)))
            frozen = ABLATION_FROZEN_AXES[bound.arm.method]
            baseline = config.controller.baseline
            limits = config.controller.change_limits
            region = limits.region(config.space, baseline)
            self.assertEqual(frozen, tuple(i for i, a in enumerate(region.axes) if a.low == a.high))
            self.assertEqual(tuple(0 if i in frozen else d for i, d in
                enumerate(template.controller.change_limits.max_delta)), limits.max_delta)
            if frozen:
                wrong = replace(config, controller=replace(config.controller,
                    change_limits=template.controller.change_limits))
                document = json.loads(plan)
                row = next(row for row in document['arms'] if row['session'] == session)
                row['config_sha256'] = hashlib.sha256(wrong.canonical_bytes).hexdigest()
                resealed = canonical(document) + b'\n'
                with self.assertRaisesRegex(ValueError, 'ablation axes'):
                    parse_plan(resealed, hashlib.sha256(resealed).hexdigest(), session).validate_config(wrong)
                drifted = (replace(baseline, xms_mib=baseline.xms_mib + config.space.axes[0].step)
                           if 0 in frozen else
                           replace(baseline, cpu_request_m=baseline.cpu_request_m + config.space.axes[2].step))
                config.space.validate(drifted)
                proposal = Proposal(1, drifted, config.traffic.context(1.0), 0, 'baseline')
                with self.assertRaisesRegex(ValueError, 'frozen ablation axis'):
                    bound.verify_prefix(config, [proposal])

    def test_plan_rejects_wrong_hash_and_reordered_arm_even_with_new_hash(self) -> None:
        with self.assertRaisesRegex(ValueError, 'pinned SHA'):
            parse_plan(self.plan[:-1], self.sha, self.bo)
        obj = json.loads(self.plan)
        obj['arms'][0], obj['arms'][1] = obj['arms'][1], obj['arms'][0]
        payload = canonical(obj) + b'\n'
        with self.assertRaisesRegex(ValueError, 'block order'):
            parse_plan(payload, hashlib.sha256(payload).hexdigest(), self.bo)
        with self.assertRaisesRegex(ValueError, 'absent'):
            parse_plan(self.plan, self.sha, 'unknown-session')

    def test_policy_and_attempt_prefix_reject_edited_budget_method_or_traffic(self) -> None:
        direct = self.configs[self.static]
        assert isinstance(direct, DirectRunConfiguration)
        bound = parse_plan(self.plan, self.sha, self.static)
        with self.assertRaisesRegex(ValueError, 'physical budget'):
            bound.validate_config(replace(direct, strategy=replace(direct.strategy, total_trials=7)))
        with self.assertRaisesRegex(ValueError, 'method or seed'):
            bound.validate_config(self.configs[self.bo])
        traffic = direct.execution.traffic
        baseline = direct.execution.controller.baseline
        proposals = [Proposal(i, baseline, traffic.context(scale), 0, 'static')
                     for i, scale in enumerate(self.scales, 1)]
        bound.verify_prefix(direct, proposals[:2])
        corrupt = replace(proposals[1], context=traffic.context(1.0))
        with self.assertRaisesRegex(ValueError, 'Trial 2'):
            bound.verify_prefix(direct, [proposals[0], corrupt])
        with self.assertRaisesRegex(ValueError, 'Trial 7'):
            bound.verify_prefix(direct, [*proposals, replace(proposals[-1], trial_id=7)])

    def test_render_and_cli_bind_exact_bytes_and_detect_illegal_resume(self) -> None:
        config = self.configs[self.static]
        arm = parse_plan(self.plan, self.sha, self.static)
        options = dict(image='runner@sha256:' + 'a' * 64, job='plan-check', session=self.static,
                       mode='resume', campaign=arm)
        manifest = render(config, **options)
        bundle, job = manifest['items']
        self.assertTrue(bundle['immutable'])
        self.assertEqual(self.plan, bundle['data']['campaign-plan.json'].encode('utf-8'))
        container = job['spec']['template']['spec']['containers'][0]
        self.assertEqual(['/config/campaign-plan.json', '--campaign-plan-sha256', self.sha,
                          '--campaign-arm', self.static], container['args'][-5:])
        with self.assertRaisesRegex(ValueError, 'deadline'):
            render(config, **options, active_deadline_seconds=600)
        with scratch_directory() as directory:
            state = Path(directory) / self.static
            path = Path(directory) / 'plan.json'
            path.write_bytes(self.plan)
            flags = ['--campaign-plan', str(path), '--campaign-plan-sha256', self.sha,
                     '--campaign-arm', self.static]
            cli = _arguments(['resume', 'unused.json', '--state-dir', str(state), *flags])
            self.assertEqual(arm, _campaign(cli, config))
            with Journal(state / 'operations.jsonl') as operations:
                with self.assertRaisesRegex(ValueError, 'binding'):
                    _verify_campaign_binding(operations, 'resume', arm)
                start = {'kind': 'cli_session_started', 'mode': 'new', 'schedule': list(self.scales),
                         'campaign': arm.binding(), 'config_sha256': arm.arm.config_sha256,
                         'reset_failure_budget': False}
                operations.append(start)
                _verify_campaign_binding(operations, 'resume', arm)
                self.assertEqual(self.scales, _schedule(cli, operations, config, arm))
                with self.assertRaisesRegex(ValueError, 'binding'):
                    _verify_campaign_binding(operations, 'resume', None)
                operations.append({**start, 'mode': 'resume', 'schedule': [1.0]})
                with self.assertRaisesRegex(ValueError, 'schedule'):
                    _verify_campaign_binding(operations, 'resume', arm)

    def test_resume_without_plan_fails_before_starting_or_touching_the_history(self) -> None:
        document = self.configs[self.static]
        arm = parse_plan(self.plan, self.sha, self.static)
        with scratch_directory() as directory:
            state = Path(directory) / arm.arm.session
            state.mkdir()
            config = state / 'configuration.json'
            config.write_bytes(document.canonical_bytes + b'\n')
            operations_file = state / 'operations.jsonl'
            with Journal(operations_file) as operations:
                operations.append({'kind': 'cli_session_started', 'mode': 'new',
                    'schedule': list(self.scales), 'campaign': arm.binding(),
                    'config_sha256': arm.arm.config_sha256, 'reset_failure_budget': False})
            original = operations_file.read_bytes()
            args = _arguments(['resume', str(config), '--state-dir', str(state)])
            execution = execute(args, document, asyncio.Event())
            try:
                with self.assertRaisesRegex(ValueError, 'Campaign binding differs'):
                    execution.send(None)
            finally:
                execution.close()
            self.assertEqual(original, operations_file.read_bytes())
            self.assertFalse((state / 'model.jsonl').exists())
