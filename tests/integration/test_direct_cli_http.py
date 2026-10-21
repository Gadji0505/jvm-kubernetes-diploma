from __future__ import annotations

import asyncio
import hashlib
import json
from pathlib import Path

import test_cli_http as cli_protocol
from test_controller_http import ControllerFixture


class DirectCliHttpTests(ControllerFixture):
    """Real CLI child processes, local HTTP protocol fixtures, actual journals."""
    prepare_cli = cli_protocol.CliHttpTests.prepare_cli
    start_cli = cli_protocol.CliHttpTests.start_cli
    finish_cli = cli_protocol.CliHttpTests.finish_cli
    run_cli = cli_protocol.CliHttpTests.run_cli

    async def prepare_direct_cli(self, method, total=5, short_lease=False):
        await self.prepare_cli(short_lease=short_lease)
        execution = json.loads(self.cli_config.read_bytes())
        self.document = {'schema': 2, 'execution': execution,
            'strategy': {'method': method, 'total_trials': total, 'population': 2, 'seed': 37}}
        self.cli_config.write_text(json.dumps(self.document), encoding='utf-8')

    def events(self, name):
        return [json.loads(line)['event'] for line in (self.cli_state / name).read_text(encoding='utf-8').splitlines()]

    async def exercise(self, method):
        await self.prepare_direct_cli(method)
        code, output, error = await self.run_cli('check')
        self.assertEqual(0, code, error)
        checked_sha = json.loads(output)['config_sha256']
        self.assertFalse(self.cli_state.exists())
        code, output, error = await self.run_cli('new', '--trials', '2')
        self.assertEqual(0, code, error)
        self.assertEqual(2, json.loads(output)['observations'])
        saved = (self.cli_state / 'configuration.json').read_bytes()
        self.assertEqual(checked_sha, hashlib.sha256(saved.rstrip(b'\n')).hexdigest())
        self.assertEqual(self.document['strategy']['method'], json.loads(saved)['strategy']['method'])
        requests = self.work_requests
        before = (self.cli_state / 'model.jsonl').read_bytes()
        code, output, error = await self.run_cli('resume')
        self.assertEqual(0, code, error)
        self.assertEqual(0, json.loads(output)['new_attempts'])
        self.assertEqual(requests, self.work_requests)
        self.assertEqual(before, (self.cli_state / 'model.jsonl').read_bytes())
        code, output, error = await self.run_cli('resume', '--trials', '5')
        self.assertEqual(0, code, error)
        result = json.loads(output)
        self.assertEqual((5, 5, 0, None), (result['total_attempts'], result['observations'],
            result['failed_trials'], result['pending_trial']))
        requests = self.work_requests
        code, output, error = await self.run_cli('recover')
        self.assertEqual(0, code, error)
        self.assertEqual('recovered', json.loads(output)['status'])
        self.assertEqual(requests, self.work_requests)
        model_events = self.events('model.jsonl')
        proposals = [e['proposal'] for e in model_events if e['kind'] == 'direct_proposal']
        mode = method if method in ('static', 'random') else 'direct_' + method
        self.assertEqual(['baseline'] + [mode] * 4, [p['mode'] for p in proposals])
        self.assertTrue(all(p['predicted_mean'] is p['predicted_std'] is None for p in proposals))
        self.assertEqual('direct_header', model_events[0]['kind'])
        binding = self.events('trials.jsonl')[0]['binding']
        self.assertIn('direct_options', binding)
        self.assertNotIn('gp', binding)
        self.assertEqual(saved, (self.cli_state / 'configuration.json').read_bytes())

    async def test_static_check_partial_new_resume_and_recover(self):
        await self.exercise('static')

    async def test_random_check_partial_new_resume_and_recover(self):
        await self.exercise('random')

    async def test_pso_check_partial_new_resume_and_recover(self):
        await self.exercise('pso')

    async def test_bfo_check_partial_new_resume_and_recover(self):
        await self.exercise('bfo')

    async def test_hybrid_check_partial_new_resume_and_recover(self):
        await self.exercise('hybrid')

    async def test_default_schedule_uses_declared_budget_and_changed_strategy_cannot_resume(self):
        await self.prepare_direct_cli('random', total=3)
        code, output, error = await self.run_cli('new')
        self.assertEqual(0, code, error)
        self.assertEqual(3, json.loads(output)['total_attempts'])
        before = {p: p.read_bytes() for p in self.cli_state.glob('*.json*')}
        requests, writes = self.work_requests, len(self.writes)
        self.document['strategy']['seed'] = 38
        self.cli_config.write_text(json.dumps(self.document), encoding='utf-8')
        code, _, error = await self.run_cli('resume')
        self.assertEqual(2, code)
        self.assertIn('Configuration differs', error)
        self.assertEqual((requests, writes), (self.work_requests, len(self.writes)))
        self.assertTrue(all(p.read_bytes() == data for p, data in before.items()))

    async def test_overbudget_refused_before_state_or_target_mutation(self):
        await self.prepare_direct_cli('pso')
        requests, writes = self.work_requests, len(self.writes)
        for schedule in (('--trials', '6'), ('--scales', *('1' for _ in range(6)))):
            code, _, error = await self.run_cli('new', *schedule)
            self.assertEqual(2, code)
            self.assertIn('immutable direct physical trial budget', error)
            self.assertFalse(self.cli_state.exists())
            self.assertEqual((requests, writes), (self.work_requests, len(self.writes)))

    async def test_hard_child_exit_recovers_pending_population_without_new_traffic(self):
        await self.prepare_direct_cli('hybrid', short_lease=True)
        code, _, error = await self.run_cli('new', '--trials', '1')
        self.assertEqual(0, code, error)
        requests = self.work_requests
        process = await self.start_cli('resume', '--trials', '2')
        try:
            async with asyncio.timeout(10):
                while self.work_requests <= requests:
                    await asyncio.sleep(.01)
            process.kill()
            await process.communicate()
        finally:
            if process.returncode is None:
                process.kill()
                await process.communicate()
        requests = self.work_requests
        code, output, error = await self.run_cli('recover')
        self.assertEqual(0, code, error)
        result = json.loads(output)
        self.assertEqual((2, 1, 1, None), (result['total_attempts'], result['observations'],
            result['failed_trials'], result['pending_trial']))
        self.assertEqual(requests, self.work_requests)
        code, output, error = await self.run_cli('resume', '--trials', '5')
        self.assertEqual(0, code, error)
        result = json.loads(output)
        self.assertEqual((5, 4, 1), (result['total_attempts'], result['observations'], result['failed_trials']))
