from __future__ import annotations

import hashlib
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from jvm_optimizer.campaign_schedule import ABLATION_FROZEN_AXES
from jvm_optimizer.configuration import DirectRunConfiguration, RunConfiguration, execution_configuration, load_configuration
from jvm_optimizer.direct import DirectOptions
from jvm_optimizer.journal import canonical
from research.continue_comparison import CORE, SeriesPaths, observe, observe_job, predecessor, run
from research.prepare_campaign_plan import prepare
from research.run_core_validation import saved_window
from test_online import scratch_directory


class SeriesExecutionTests(unittest.TestCase):
    def test_terminal_observation_uses_retained_uid_and_logs_without_cluster_calls(self) -> None:
        source = CORE.search / 'core-comparison-b003-bo-hybrid'
        session = source.name
        with scratch_directory() as temp:
            folder = Path(temp)
            for name in ('job-created.json', 'job-terminal.json', 'job-logs.txt'):
                (folder / name).write_bytes((source / name).read_bytes())
            with patch('research.continue_comparison.kubectl') as api:
                state, logs, uid = observe_job(folder, session, seconds=1)
                self.assertEqual('Complete', state)
                self.assertTrue(uid)
                self.assertIn('"status"', logs)
                api.assert_not_called()

    def test_replaced_uid_cannot_supply_logs_for_an_old_terminal_record(self) -> None:
        source = CORE.search / 'core-comparison-b003-bo-hybrid'
        with scratch_directory() as temp:
            folder = Path(temp)
            for name in ('job-created.json', 'job-terminal.json'):
                (folder / name).write_bytes((source / name).read_bytes())
            replacement = canonical(dict(metadata=dict(uid='replacement'))).decode()
            with patch('research.continue_comparison.kubectl', return_value=replacement) as api:
                with self.assertRaisesRegex(ValueError, 'UID changed before log collection'):
                    observe_job(folder, source.name, seconds=1)
                self.assertEqual('get', api.call_args.args[2])
                self.assertFalse((folder / 'job-logs.txt').exists())

    def test_old_audit_and_fixed_window_reopen_from_retained_files(self) -> None:
        session = 'core-comparison-b003-bo-hybrid'
        predecessor(CORE, session, wait_minutes=0)
        folder = CORE.validation / session / 'window-2'
        name = 'core-val-b003-bo-hybrid-w2'
        digest = (folder / 'plan.sha256').read_text().strip()
        saved_window(folder / 'execution', name, folder / 'plan.json', digest)

    def test_first_separate_campaign_binds_plan_before_a_single_create(self) -> None:
        template = load_configuration(CORE.plan.with_name('core-comparison-b001-bo-hybrid.json'))
        assert isinstance(template, RunConfiguration)
        with scratch_directory() as temp:
            folder = Path(temp)
            plan, configs = prepare(template, study='series-test', blocks=1, order_seed=14,
                trial_seed=25, scales=(1.0,), methods=tuple(ABLATION_FROZEN_AXES))
            digest = hashlib.sha256(plan).hexdigest()
            paths = SeriesPaths(folder / 'plan/plan.json', folder / 'search', folder / 'validation',
                folder / 'runner-image.json', folder / 'exports', folder / 'initial-policy.json', digest)
            paths.plan.parent.mkdir()
            paths.plan.write_bytes(plan)
            paths.plan.with_suffix('.sha256').write_text(digest, encoding='ascii')
            for session, config in configs.items():
                paths.plan.with_name(session + '.json').write_bytes(config.canonical_bytes)
            start = replace(template.controller.baseline, xms_mib=192)
            initial = DirectRunConfiguration(2, replace(template, controller=replace(template.controller, baseline=start)),
                                             DirectOptions(method='static', total_trials=1))
            assert paths.initial_policy is not None
            paths.initial_policy.write_bytes(initial.canonical_bytes)
            paths.image.write_bytes(canonical(dict(status='PASS', cluster_reference='runner@sha256:' + 'a' * 64)))
            session = next(iter(configs))
            live = paths.search / session
            original = dict(metadata=dict(name='jvm-' + session, namespace='jvm-opt', uid='original'))

            def initialize(desired: Path, expected: Path, output: Path) -> None:
                self.assertEqual(live, output)
                self.assertEqual(start, execution_configuration(load_configuration(expected)).controller.baseline)
                self.assertEqual(template.controller.baseline,
                                 execution_configuration(load_configuration(desired)).controller.baseline)
                output.mkdir()
                (output / 'initialization-proof.json').write_bytes(b'{}')

            def kubectl(*args: str) -> str:
                if '--ignore-not-found' in args or '--dry-run=server' in args:
                    return ''
                if args[2] == 'create':
                    self.assertTrue((live / 'launch-intent.json').is_file())
                    return ''
                return canonical(original).decode()

            paths.plan.with_suffix('.sha256').write_text('0' * 64, encoding='ascii')
            with patch('research.continue_comparison.kubectl') as api:
                with self.assertRaisesRegex(ValueError, 'pin differs'):
                    run(session, 1, paths)
                api.assert_not_called()
            paths.plan.with_suffix('.sha256').write_text(digest, encoding='ascii')
            with (patch('research.continue_comparison.initialize', side_effect=initialize),
                  patch('research.continue_comparison.inventory'),
                  patch('research.continue_comparison.isolated'),
                  patch('research.continue_comparison.kubectl', side_effect=kubectl) as api,
                  patch('research.continue_comparison.observe') as observer):
                run(session, 1, paths)
                actual_create = [c for c in api.call_args_list if c.args[2] == 'create'
                                 and '--dry-run=server' not in c.args]
                self.assertEqual(1, len(actual_create))
                observer.assert_called_once_with(session, paths, seconds=5580)
                with self.assertRaisesRegex(ValueError, 'existing session'):
                    run(session, 1, paths)
            replaced = dict(metadata=dict(original['metadata'], uid='replacement'))
            with patch('research.continue_comparison.kubectl', return_value=canonical(replaced).decode()) as api:
                with self.assertRaisesRegex(ValueError, 'UID changed'):
                    observe(session, paths, seconds=1)
                api.assert_called_once()
                self.assertEqual('get', api.call_args.args[2])
