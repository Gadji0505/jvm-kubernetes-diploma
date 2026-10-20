from __future__ import annotations

import asyncio
import json
import os
import signal
import subprocess
import sys
from dataclasses import asdict, replace
from pathlib import Path

from test_controller_http import ControllerFixture
from jvm_optimizer.coordination import LeasePolicy

ROOT = Path(__file__).resolve().parents[2]


class CliHttpTests(ControllerFixture):
    """Real child interpreter, filesystem locks, HTTP clients and process lifetime."""

    async def prepare_cli(self, *, short_lease=False):
        await self.make_controller(seed=14)
        if short_lease:
            self.policy = replace(self.policy, lease=LeasePolicy(duration_s=6, renew_interval_s=1,
                safety_margin_s=0.2, poll_s=0.05), lease_acquire_timeout_s=10)
        config = {'schema': 1, 'workload': asdict(self.ref), 'service': asdict(self.traffic_service),
            'service_url': self.service, 'prometheus_url': self.service, 'traffic': asdict(self.program),
            'controller': asdict(self.policy), 'space': asdict(self.space), 'slo': asdict(self.slo),
            'objective': asdict(self.model.policy), 'online': asdict(self.options), 'gp': asdict(self.model.gp_parameters),
            'window': asdict(self.window), 'kubernetes_options': asdict(self.client.options),
            'prometheus_options': asdict(self.prom.options)}
        self.cli_config = self.scratch / 'Конфигурация CLI.json'
        self.cli_config.write_text(json.dumps(config, ensure_ascii=False), encoding='utf-8')
        self.cli_state = self.scratch / 'состояние CLI'
        self.cli_env = dict(os.environ)
        self.cli_env['PYTHONUTF8'] = '1'
        self.cli_env['OPENBLAS_NUM_THREADS'] = '1'
        self.cli_env['PYTHONPATH'] = os.pathsep.join(str(ROOT / p) for p in ('.tools/python', 'src/optimizer-engine', 'src/load-generator'))

    async def start_cli(self, mode, *extra, signal_file=None):
        args = [mode, str(self.cli_config), '--state-dir', str(self.cli_state), '--api-server', self.url, '--allow-loopback-api', *extra]
        if signal_file is None:
            command = [sys.executable, '-m', 'jvm_optimizer.cli', *args]
        else:
            # Windows TerminateProcess cannot deliver a graceful SIGTERM. A real
            # child-thread raise_signal, synchronized after traffic starts, tests
            # the actual product callback portably without replacing its event.
            source = """import os, signal, sys, threading, time
from pathlib import Path
from jvm_optimizer.cli import main
def deliver():
    flag=Path(os.environ['JVM_OPT_TEST_SIGNAL_FILE'])
    while not flag.exists():
        time.sleep(0.01)
    signal.raise_signal(signal.SIGTERM)
threading.Thread(target=deliver, daemon=True).start()
raise SystemExit(main(sys.argv[1:]))
"""
            command = [sys.executable, '-c', source, *args]
        env = dict(self.cli_env)
        if signal_file is not None:
            env['JVM_OPT_TEST_SIGNAL_FILE'] = str(signal_file)
        return await asyncio.create_subprocess_exec(*command, cwd=ROOT, env=env,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0)

    async def finish_cli(self, process, timeout=30):
        try:
            stdout, stderr = await asyncio.wait_for(process.communicate(), timeout)
        except BaseException:
            if process.returncode is None:
                process.kill()
            await process.communicate()
            raise
        return process.returncode, stdout.decode('utf-8'), stderr.decode('utf-8')

    async def run_cli(self, mode, *extra):
        return await self.finish_cli(await self.start_cli(mode, *extra))

    async def test_check_new_resume_and_recover_are_real_cli_operations(self):
        await self.prepare_cli()
        code, output, error = await self.run_cli('check')
        self.assertEqual(0, code, error)
        self.assertEqual('configuration_valid', json.loads(output)['status'])
        self.assertFalse(self.cli_state.exists())
        code, output, error = await self.run_cli('new', '--trials', '1')
        self.assertEqual(0, code, error)
        self.assertEqual(1, json.loads(output)['observations'])
        requests = self.work_requests
        code, output, error = await self.run_cli('resume')
        self.assertEqual(0, code, error)
        self.assertEqual(1, json.loads(output)['total_attempts'])
        self.assertEqual(requests, self.work_requests)
        code, output, error = await self.run_cli('resume', '--trials', '2')
        self.assertEqual(0, code, error)
        self.assertEqual(2, json.loads(output)['observations'])
        requests = self.work_requests
        code, output, error = await self.run_cli('recover')
        self.assertEqual(0, code, error)
        self.assertEqual('recovered', json.loads(output)['status'])
        self.assertEqual(requests, self.work_requests)
        code, _, error = await self.run_cli('new', '--trials', '1')
        self.assertEqual(2, code)
        self.assertIn('never overwritten', error)

    async def test_cli_sigterm_during_actual_warmup_is_graceful_and_not_a_fake_observation(self):
        await self.prepare_cli()
        flag = self.scratch / 'deliver-sigterm.flag'
        process = await self.start_cli('new', '--trials', '2', signal_file=flag)
        try:
            async with asyncio.timeout(10):
                while self.work_requests == 0:
                    await asyncio.sleep(0.01)
            flag.write_text('SIGTERM', encoding='utf-8')
            code, output, error = await self.finish_cli(process)
        finally:
            if process.returncode is None:
                process.kill()
                await process.communicate()
        self.assertEqual(0, code, error)
        result = json.loads(output)
        self.assertEqual('stopped', result['status'])
        self.assertEqual(0, result['observations'])
        self.assertEqual(1, result['failed_trials'])
        self.assertIsNone(result['pending_trial'])
        logs = list((self.cli_state / 'requests').glob('*.jsonl'))
        self.assertEqual(1, len(logs))
        self.assertEqual('interrupted', json.loads(logs[0].read_text(encoding='utf-8').splitlines()[-1])['kind'])

    async def test_cli_hard_process_exit_recovers_under_a_new_lease_without_repeating_old_traffic(self):
        await self.prepare_cli(short_lease=True)
        code, _, error = await self.run_cli('new', '--trials', '1')
        self.assertEqual(0, code, error)
        requests = self.work_requests
        process = await self.start_cli('resume', '--trials', '2')
        try:
            async with asyncio.timeout(10):
                while self.work_requests <= requests:
                    await asyncio.sleep(0.01)
            self.assertIsNone(process.returncode)
            process.kill()
            await process.communicate()
        finally:
            if process.returncode is None:
                process.kill()
                await process.communicate()
        code, output, error = await self.run_cli('recover')
        self.assertEqual(0, code, error)
        result = json.loads(output)
        self.assertEqual(2, result['total_attempts'])
        self.assertEqual(1, result['observations'])
        self.assertEqual(1, result['failed_trials'])
        self.assertIsNone(result['pending_trial'])
        self.assertEqual(self.baseline, await self.current())
