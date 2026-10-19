from __future__ import annotations

import copy
import sys
import uuid
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / '.tools/python'))
sys.path.insert(0, str(ROOT / 'src/optimizer-engine'))
sys.path.insert(0, str(ROOT / 'src/load-generator'))
import test_actuation_http as protocol
from jvm_optimizer.actuation import INTENT_ANNOTATION, ActuationError, RecoveryRequired, configuration_of
from jvm_optimizer.coordination import KubernetesLease
from jvm_optimizer.journal import Journal
from jvm_optimizer.rollout import ROLLOUT_ANNOTATION, RolloutActuator, RolloutPolicy


class RolloutHttpTests(protocol.ActuationFixture):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.rollout_controller = True

    def roller(self, lease, timeout=0.4):
        return RolloutActuator(self.client, self.ref, lease, self.journal, RolloutPolicy(timeout_s=timeout, poll_s=0.01))

    async def test_planned_rollout_identity_and_reuse_guard(self):
        planned = str(uuid.uuid4())
        async with KubernetesLease(self.client, 'jvm-opt') as lease:
            actor = self.roller(lease)
            result = await actor.apply(replace(self.baseline, xmx_mib=640), 1, operation_id=planned)
            self.assertEqual(planned, result.intent.operation_id)
            self.assertEqual(planned, (await actor.intent()).operation_id)
            await actor.accept(planned)
            writes_before = copy.deepcopy(self.target_writes())
            with self.assertRaises(RecoveryRequired):
                await actor.apply(self.baseline, 1, operation_id=planned)
            self.assertEqual(writes_before, self.target_writes())
            await actor.rollback(planned)

    async def test_invalid_rollout_identity_never_changes_remote_state(self):
        async with KubernetesLease(self.client, 'jvm-opt') as lease:
            actor = self.roller(lease)
            events_before = self.journal.events
            writes_before = copy.deepcopy(self.target_writes())
            with self.assertRaises(ValueError):
                await actor.apply(self.baseline, 1, operation_id='malformed')
            self.assertEqual(events_before, self.journal.events)
            self.assertEqual(writes_before, self.target_writes())

    async def test_heap_rollout_accept_and_rollback(self):
        async with KubernetesLease(self.client, 'jvm-opt') as lease:
            actor = self.roller(lease)
            result = await actor.apply(replace(self.baseline, xmx_mib=640), 1)
            self.assertTrue(result.requires_new_pods)
            self.assertFalse({p.uid for p in result.before.identities} & {p.uid for p in result.after.identities})
            self.assertEqual(640, configuration_of(result.after).xmx_mib)
            self.assertTrue(result.availability)
            await actor.accept(result.intent.operation_id)
            restored = await actor.rollback(result.intent.operation_id)
            self.assertEqual(self.baseline, configuration_of(restored))
            self.assertEqual('rolled_back', (await actor.intent()).state)

    async def test_inplace_promotion_and_actual_previous_config_restore(self):
        async with KubernetesLease(self.client, 'jvm-opt') as lease:
            inplace = self.actuator(lease)
            applied = await inplace.apply(self.candidate, 1)
            await inplace.accept(applied.intent.operation_id)
            old_spec = copy.deepcopy(self.deployment['spec'])
            actor = self.roller(lease)
            result = await actor.apply(self.candidate, 2)
            self.assertTrue(result.requires_new_pods)
            self.assertIsNotNone(result.intent.archived_resource_intent)
            self.assertNotIn(INTENT_ANNOTATION, self.deployment['metadata']['annotations'])
            self.assertNotEqual(old_spec, result.intent.rollback_spec)
            self.assertEqual(self.candidate, result.intent.previous)
            await actor.rollback(result.intent.operation_id)
            self.assertEqual(self.candidate, configuration_of(await actor.reader.snapshot()))
            self.assertEqual('600m', self.deployment['spec']['template']['spec']['containers'][0]['resources']['requests']['cpu'])

    async def test_failed_and_timedout_rollouts_return_previous_config(self):
        async with KubernetesLease(self.client, 'jvm-opt') as lease:
            actor = self.roller(lease, timeout=0.2)
            for trial, fault in enumerate(('quota', 'hang'), 1):
                self.rollout_fault = fault
                with self.assertRaises(ActuationError):
                    await actor.apply(replace(self.baseline, cpu_request_m=2100, cpu_limit_m=2500), trial)
                self.assertEqual(self.baseline, configuration_of(await actor.reader.snapshot()))
                self.assertEqual('rolled_back', (await actor.intent()).state)

    async def test_fresh_journal_recovers_pending_rollout(self):
        async with KubernetesLease(self.client, 'jvm-opt') as lease:
            await self.roller(lease).apply(replace(self.baseline, xmx_mib=640), 1)
            with self.assertRaises(RecoveryRequired):
                await self.actuator(lease).apply(self.candidate, 2)
        self.journal.close()
        self.journal = Journal(self.scratch / 'fresh-rollout-process.jsonl')
        async with KubernetesLease(self.client, 'jvm-opt') as lease:
            self.assertEqual(self.baseline, configuration_of(await self.roller(lease).recover()))

    async def test_pending_inplace_blocks_rollout_and_completed_rollout_delegates_recovery(self):
        async with KubernetesLease(self.client, 'jvm-opt') as lease:
            inplace = self.actuator(lease)
            result = await inplace.apply(self.candidate, 1)
            actor = self.roller(lease)
            with self.assertRaises(RecoveryRequired):
                await actor.apply(replace(self.baseline, xmx_mib=640), 2)
            await inplace.rollback(result.intent.operation_id)
            rollout = await actor.apply(replace(self.baseline, xmx_mib=640), 3)
            await actor.accept(rollout.intent.operation_id)
            later = replace(self.candidate, xmx_mib=640)
            changed = await inplace.apply(later, 4)
            await inplace.accept(changed.intent.operation_id)
            self.assertEqual(later, configuration_of(await actor.recover()))

    async def test_external_spec_and_corrupt_intent_block(self):
        async with KubernetesLease(self.client, 'jvm-opt') as lease:
            actor = self.roller(lease)
            result = await actor.apply(replace(self.baseline, xmx_mib=640), 1)
            self.deployment['spec']['replicas'] = 3
            with self.assertRaises(RecoveryRequired):
                await actor.rollback(result.intent.operation_id)
            self.deployment['metadata']['annotations'][ROLLOUT_ANNOTATION] = '{invalid'
            with self.assertRaises(RecoveryRequired):
                await actor.intent()

    async def test_unknown_rollout_write_is_confirmed_without_duplicate(self):
        self.mode = 'unknown_rollout_write'
        async with KubernetesLease(self.client, 'jvm-opt') as lease:
            result = await self.roller(lease).apply(replace(self.baseline, xmx_mib=640), 1)
            self.assertEqual(640, configuration_of(result.after).xmx_mib)
            self.assertEqual(2, sum(kind == 'deployment' for kind, *_ in self.writes))

    async def test_same_canonical_config_does_not_require_new_pods(self):
        async with KubernetesLease(self.client, 'jvm-opt') as lease:
            result = await self.roller(lease).apply(self.baseline, 1)
            self.assertFalse(result.requires_new_pods)
            self.assertEqual(result.before.identities, result.after.identities)

    async def test_rollout_works_without_resize_api(self):
        self.resize_available = False
        async with KubernetesLease(self.client, 'jvm-opt') as lease:
            result = await self.roller(lease).apply(replace(self.baseline, xmx_mib=640), 1)
            self.assertEqual(640, configuration_of(result.after).xmx_mib)

    async def test_delegated_recovery_preserves_native_reserve_policy(self):
        async with KubernetesLease(self.client, 'jvm-opt') as lease:
            actor = self.roller(lease)
            initial = await actor.apply(self.baseline, 1)
            await actor.accept(initial.intent.operation_id)
            inplace = self.actuator(lease)
            reduced = await inplace.apply(replace(self.baseline, memory_limit_mib=640), 2)
            await inplace.accept(reduced.intent.operation_id)
            strict = RolloutActuator(self.client, self.ref, lease, self.journal,
                RolloutPolicy(timeout_s=0.4, poll_s=0.01, native_reserve_mib=256))
            with self.assertRaisesRegex(ActuationError, 'native memory reserve'):
                await strict.recover()
