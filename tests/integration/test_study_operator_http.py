"""Stateful loopback HTTP/CAS integration, not Kubernetes performance evidence."""
from __future__ import annotations

import copy
import time
from dataclasses import asdict, replace

import test_actuation_http as protocol
from analysis.study_operator import initialize_checked
from jvm_optimizer.coordination import KubernetesLease
from jvm_optimizer.kubernetes import RuntimeReader
from jvm_optimizer.journal import canonical
from jvm_optimizer.rollout import ROLLOUT_ANNOTATION, RolloutActuator, RolloutIntent, RolloutPolicy


class StudyOperatorHttpTests(protocol.ActuationFixture):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.rollout_controller = True
        self.decorate_fixture()

    def decorate_fixture(self):
        for name, config in self.configs.items():
            config['collectors'] = ['G1 Young Generation', 'G1 Concurrent GC', 'G1 Old Generation']
            self.pods[name]['spec']['containers'][0]['env'] = copy.deepcopy(
                self.deployment['spec']['template']['spec']['containers'][0]['env'])

    def render_rollout(self):
        super().render_rollout()
        self.decorate_fixture()

    async def initial_snapshot(self):
        return asdict(await RuntimeReader(self.client, self.ref).snapshot())

    async def initialize(self, snapshot, desired=None, maintenance=True, at=None):
        async with KubernetesLease(self.client, 'jvm-opt') as lease:
            actor = RolloutActuator(self.client, self.ref, lease, self.journal, RolloutPolicy(timeout_s=1, poll_s=0.01))
            return await initialize_checked(actor, self.journal, expected=self.baseline,
                desired=desired or replace(self.baseline, xms_mib=192, cpu_limit_m=2000),
                snapshot=snapshot, preflight_at=snapshot['completed_at'] if at is None else at,
                maintenance=maintenance, policy_sha256='1' * 64, preflight_sha256='2' * 64, study='unit-http-study')

    async def test_restarted_before_gets_fresh_cohort_and_durable_ready(self):
        for pod in self.pods.values():
            pod['status']['containerStatuses'][0]['restartCount'] = 1
        initial = await self.initial_snapshot()
        result = await self.initialize(initial)
        self.assertEqual('PASS', result['status'])
        self.assertTrue(result['new_pods'] and result['no_traffic'])
        self.assertEqual(2000, result['desired']['cpu_limit_m'])
        self.assertTrue(all(p['restarts'] == 0 for p in result['after']['pods']))
        self.assertFalse({p['identity']['uid'] for p in initial['pods']}
                         & {p['identity']['uid'] for p in result['after']['pods']})
        self.assertEqual('research_baseline_ready', self.journal.events[-1]['kind'])
        self.assertEqual(canonical(result['after']), canonical(self.journal.events[-1]['actual']))
        self.assertEqual('accepted', RolloutIntent.decode(self.deployment['metadata']['annotations'][ROLLOUT_ANNOTATION]).state)

    async def test_same_resources_but_replaced_jvm_under_lease_blocks_target_writes(self):
        snapshot = await self.initial_snapshot()
        self.configs['target-a']['jvmRunId'] = 'unit-replaced-process'
        with self.assertRaisesRegex(ValueError, 'Under-Lease initial cohort differs'):
            await self.initialize(snapshot)
        self.assertEqual([], self.target_writes())

    async def test_expired_preflight_blocks_target_writes(self):
        snapshot = await self.initial_snapshot()
        with self.assertRaisesRegex(ValueError, 'lag outside'):
            await self.initialize(snapshot, at=time.time() - 61)
        self.assertEqual([], self.target_writes())

    async def test_restarted_cohort_cannot_enter_clean_measurement_mode(self):
        self.pods['target-a']['status']['containerStatuses'][0]['restartCount'] = 1
        snapshot = await self.initial_snapshot()
        with self.assertRaisesRegex(ValueError, 'restart/OOM'):
            await self.initialize(snapshot, maintenance=False)
        self.assertEqual([], self.target_writes())

    async def test_oom_after_apply_rolls_back_without_ready_event(self):
        snapshot = await self.initial_snapshot()
        self.oom_in_new_cohort = True
        with self.assertRaisesRegex(ValueError, 'restart/OOM'):
            await self.initialize(snapshot)
        self.assertEqual('1', self.deployment['spec']['template']['spec']['containers'][0]['resources']['limits']['cpu'])
        self.assertFalse(any(e['kind'] == 'research_baseline_ready' for e in self.journal.events))
        self.assertTrue(any(e['kind'] == 'rollout_rollback_confirmed' for e in self.journal.events))

    async def test_unchanged_heap_is_rejected_before_target_write(self):
        with self.assertRaisesRegex(ValueError, 'heap change'):
            await self.initialize(await self.initial_snapshot(), desired=self.baseline)
        self.assertEqual([], self.target_writes())
