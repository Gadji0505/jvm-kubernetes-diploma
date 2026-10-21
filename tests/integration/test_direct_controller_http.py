from __future__ import annotations

import json
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for directory in ('.tools/python', 'src/optimizer-engine', 'src/load-generator'):
    sys.path.insert(0, str(ROOT / directory))

from jvm_optimizer.controller import OnlineController, controller_binding
from jvm_optimizer.coordination import KubernetesLease
from jvm_optimizer.direct import DirectOptimizer, DirectOptions
from jvm_optimizer.rollout import RolloutActuator
from jvm_optimizer.trials import TrialLedger
from test_controller_http import ControllerFixture


class DirectControllerHttpTests(ControllerFixture):
    """Actual HTTP clients/controller/journals; declared synthetic metric server."""

    async def make_direct(self, method, total=5):
        await self.make_controller()
        self.model.close()
        self.ledger.close()
        self.direct_options = DirectOptions(method=method, total_trials=total, population=2, seed=37)
        self.direct_model_path = self.scratch / 'direct-model.jsonl'
        self.direct_trial_path = self.scratch / 'direct-trials.jsonl'
        self.model = DirectOptimizer(self.direct_model_path, self.space, self.slo, options=self.direct_options)
        binding = await controller_binding(self.client, self.ref, self.model, self.collector, self.service,
            self.program, self.policy, traffic_service=self.traffic_service)
        self.ledger = TrialLedger(self.direct_trial_path, binding, space=self.space, slo=self.slo)
        self.controller = OnlineController(self.client, self.ref, self.model, self.ledger, self.journal,
            self.collector, self.service, self.program, self.policy, self.scratch / 'requests',
            traffic_service=self.traffic_service)
        return self.controller

    async def reopen_direct(self):
        self.ledger.close()
        self.model.close()
        self.model = DirectOptimizer(self.direct_model_path, self.space, self.slo, options=self.direct_options)
        binding = TrialLedger.read_binding(self.direct_trial_path)
        self.ledger = TrialLedger(self.direct_trial_path, binding, space=self.space, slo=self.slo)
        self.controller = OnlineController(self.client, self.ref, self.model, self.ledger, self.journal,
            self.collector, self.service, self.program, self.policy, self.scratch / 'requests',
            traffic_service=self.traffic_service)
        return self.controller

    async def exercise(self, method):
        controller = await self.make_direct(method)
        first = await controller.run([1, 1])  # One completed population row after calibration.
        previous_bytes = self.direct_model_path.read_bytes()
        requests_before = self.work_requests
        controller = await self.reopen_direct()
        self.assertEqual(requests_before, self.work_requests)
        self.assertEqual(previous_bytes, self.direct_model_path.read_bytes())
        rest = await controller.run([1, 1, 1])
        self.assertEqual([1, 2, 3, 4, 5], [r.proposal.trial_id for r in first + rest])
        self.assertEqual(5, len(self.model.observations))
        self.assertEqual([], self.model.failed_trials)
        self.assertIsNone(self.model.pending)
        self.assertIsNone(self.ledger.pending)
        self.assertIn('direct_options', self.ledger.binding)
        self.assertNotIn('gp', self.ledger.binding)
        self.assertTrue(all(o.proposal.predicted_mean is None for o in self.model.observations))
        expected_mode = method if method in ('static', 'random') else 'direct_' + method
        self.assertEqual(['baseline'] + [expected_mode] * 4,
                         [r.proposal.mode for r in self.ledger.records])
        logs = sorted((self.scratch / 'requests').glob('*.requests.jsonl'))
        self.assertEqual(5, len(logs))
        summaries = [json.loads(p.read_text().splitlines()[-1]) for p in logs]
        self.assertTrue(all(row['kind'] == 'summary' and row['measured']['succeeded'] > 0 for row in summaries))
        self.assertGreater(self.work_requests, requests_before)

    async def test_static_fresh_trials_and_reopen(self):
        await self.exercise('static')
        self.assertTrue(all(r.proposal.configuration == self.baseline for r in self.ledger.records))

    async def test_random_real_trials_and_reopen(self):
        await self.exercise('random')

    async def test_pso_real_trials_and_partial_population_reopen(self):
        await self.exercise('pso')

    async def test_bfo_real_trials_and_partial_population_reopen(self):
        await self.exercise('bfo')

    async def test_hybrid_real_trials_and_partial_population_reopen(self):
        await self.exercise('hybrid')

    async def test_prometheus_failure_consumes_trial_without_fabricated_observation(self):
        controller = await self.make_direct('hybrid', total=6)
        await controller.run([1])
        self.prom_mode = 'unavailable'
        records = await controller.run([1])
        self.assertIn('PrometheusError', records[0].decision.failure)
        self.assertIsNone(records[0].decision.measurement)
        self.assertEqual(1, len(self.model.observations))
        self.assertEqual(1, len(self.model.failed_trials))
        self.assertEqual(self.baseline, await self.current())
        controller = await self.reopen_direct()
        self.prom_mode = 'normal'
        await controller.run([1, 1, 1, 1])
        self.assertEqual(6, len(self.ledger.records))
        self.assertEqual(5, len(self.model.observations))
        self.assertEqual(1, len(self.model.failed_trials))

    async def test_pending_applied_direct_trial_recovers_without_new_http_or_score(self):
        controller = await self.make_direct('pso', total=5)
        await controller.run([1])
        context = self.program.context(1)
        proposal = self.model.ask(context)
        op = str(uuid.uuid4())
        self.ledger.begin(proposal, self.baseline, 'rollout', operation_id=op,
            reference_objective=self.model.observations[0].assessment.objective)
        async with KubernetesLease(self.client, 'jvm-opt') as lease:
            actor = RolloutActuator(self.client, self.ref, lease, self.journal, self.policy.rollout)
            result = await actor.apply(proposal.configuration, proposal.trial_id, operation_id=op)
            self.ledger.applied(op, result.after.identities, tuple(p.restarts for p in result.after.pods), result.after.memory_events)
            self.ledger.measuring(op)
        requests_before = self.work_requests
        controller = await self.reopen_direct()
        recovered = await controller.run([])
        self.assertEqual(1, len(recovered))
        self.assertEqual('interrupted_before_durable_decision', recovered[0].decision.failure)
        self.assertEqual(requests_before, self.work_requests)
        self.assertEqual(self.baseline, await self.current())
        self.assertEqual(1, len(self.model.observations))
        self.assertEqual(1, len(self.model.failed_trials))
        await controller.run([1, 1, 1])
        self.assertEqual(5, len(self.ledger.records))
        self.assertIsNone(self.ledger.pending)

    async def test_changed_load_context_runs_a_new_physical_calibration(self):
        controller = await self.make_direct('bfo', total=5)
        await controller.run([1, 1])
        records = await controller.run([2, 2, 2])
        self.assertEqual('baseline', records[0].proposal.mode)
        self.assertEqual(2, records[0].proposal.context.arrival_rps / self.program.context(1).arrival_rps)
        self.assertEqual(5, len(self.model.observations))
        self.assertIsNone(self.ledger.pending)
