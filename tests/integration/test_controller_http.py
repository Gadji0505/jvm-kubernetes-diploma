from __future__ import annotations

import asyncio
import copy
import json
import sys
import uuid
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for directory in (".tools/python", "src/optimizer-engine", "src/load-generator"):
    sys.path.insert(0, str(ROOT / directory))

from aiohttp import web
import test_actuation_http as protocol
from jvm_load.runner import ClockSample, RunnerOptions, run_load
from jvm_load.clock_projection import MAX_SAMPLE_GAP_S, fit_projection
from jvm_load.schedule import TrafficStage
from jvm_optimizer.actuation import InPlaceActuator, RecoveryRequired, ResizePolicy, configuration_of
from jvm_optimizer.controller import (BaselineRejected, ControllerPolicy, OnlineController, TrialFailureLimit,
    TrafficProgram, _sample_traffic_clock, controller_binding)
from jvm_optimizer.coordination import KubernetesLease
from jvm_optimizer.domain import Axis, ChangeLimits, SearchSpace
from jvm_optimizer.objective import ObjectivePolicy, SLO
from jvm_optimizer.online import OnlineOptimizer, OnlineOptions
from jvm_optimizer.prometheus import ClientOptions, PrometheusClient, range_grid
from jvm_optimizer.rollout import RolloutActuator, RolloutPolicy
from jvm_optimizer.search import SearchOptions
from jvm_optimizer.service_route import ServiceRef
from jvm_optimizer.telemetry import MetricScope, PodIdentity, TelemetryCollector, WindowPolicy
from jvm_optimizer.trials import TrialLedger


class ControllerFixture(protocol.ActuationFixture):
    """Real HTTP adapters/state machine, with explicitly synthetic protocol metrics."""

    async def measured_traffic(self, name):
        before = ClockSample.capture()
        samples = []
        sampler = asyncio.create_task(_sample_traffic_clock(samples, 0.1))
        try:
            _, load = await run_load(self.service, self.program.stages, self.program.runner,
                self.scratch / name, warmup_s=self.program.warmup_s, clock=before)
        finally:
            after = ClockSample.capture()
            sampler.cancel()
            await asyncio.gather(sampler, return_exceptions=True)
        projection = fit_projection([before, *samples, after], max_gap_s=MAX_SAMPLE_GAP_S,
                                    residual_budget_s=self.window.clock_offset_budget_s)
        return load, (projection.traffic_time_to_utc(load.started_at),
                      projection.traffic_time_to_utc(load.offered_end_at))

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.rollout_controller = True
        self.rs['metadata']['resourceVersion'] = '1'
        for pod in self.pods.values():
            pod['status']['containerStatuses'][0]['imageID'] = 'containerd://sha256:' + 'a' * 64
        self.prom_mode, self.work_status = 'normal', 200
        self.restart_on_gc = False
        self.memory_fault_on_work = self.memory_fault_on_gc = None
        self.route_change_on_gc = None
        self.work_requests = 0
        self.prom_queries = []
        self.window = WindowPolicy(step_s=0.1, rate_window_s=1, max_sample_age_s=1)
        self.model = self.ledger = None

        async def work(request):
            self.work_requests += 1
            if self.memory_fault_on_work is not None:
                fault, self.memory_fault_on_work = self.memory_fault_on_work, None
                self.inject_memory_fault(fault)
            return web.json_response({'profile': request.query['profile']}, status=self.work_status)

        async def prometheus(request):
            expression = request.query['query']
            self.prom_queries.append(expression)
            if self.prom_mode == 'unavailable':
                return web.Response(status=503)
            identities = tuple(PodIdentity(name, p['metadata']['uid'], self.configs[name]['jvmRunId'],
                p['status']['containerStatuses'][0]['containerID']) for name, p in sorted(self.pods.items()))
            scope = MetricScope('jvm-opt', 'target', identities, 1)
            if request.path.endswith('query_range'):
                roles = self.collector.queries(scope)
                role = next(k for k, v in roles.items() if v == expression)
                start, end, step = (float(request.query[k]) for k in ('start', 'end', 'step'))
                first_ms, interval_ms, steps = range_grid(start, end, step)
                number = (100 * 1024 ** 2 if role == 'memory' else 50 * 1024 ** 2 if role == 'heap'
                          else 0.05 if role == 'cpu' else 0.01 if role.endswith('_age') else 0.1 if role == 'throttle' else 1)
                records = []
                for pod in identities:
                    labels = {'pod': pod.name}
                    if role == 'identity':
                        labels.update({'pod_uid': pod.uid, 'jvm_run_id': pod.jvm_run_id, 'instance': pod.name + ':8080'})
                    values = [[(first_ms + i * interval_ms) / 1000, str(number)] for i in range(steps)]
                    records.append({'metric': labels, 'values': values})
                data = {'resultType': 'matrix', 'result': records}
            else:
                end = float(request.query['time'])
                data = {'resultType': 'vector', 'result': [{'metric': {'pod': p.name}, 'value': [end, '0']} for p in identities]}
                if self.restart_on_gc:
                    self.restart_on_gc = False
                    name = next(iter(self.pods))
                    status = self.pods[name]['status']['containerStatuses'][0]
                    status['restartCount'] += 1
                    status['containerID'] = 'containerd://' + 'f' * 64
                    self.configs[name]['jvmRunId'] += '-restarted'
                if self.memory_fault_on_gc is not None:
                    fault, self.memory_fault_on_gc = self.memory_fault_on_gc, None
                    self.inject_memory_fault(fault)
                if self.route_change_on_gc is not None:
                    change, self.route_change_on_gc = self.route_change_on_gc, None
                    if change == 'delete':
                        self.service_api = None
                    elif change == 'recreate':
                        self.service_api['metadata']['uid'] = '00000000-0000-0000-0000-000000000094'
                    elif change == 'spec':
                        self.service_api['spec']['selector'] = {'app': 'foreign'}
                    elif change == 'endpoint':
                        self.endpoint_slices_override = self.render_endpoint_slices()
                        self.endpoint_slices_override[0]['endpoints'][0]['targetRef']['uid'] = 'foreign'
                    else:
                        raise ValueError('Unknown route fault in explicit protocol fixture')
            return web.json_response({'status': 'success', 'data': data})

        app = web.Application()
        app.router.add_get('/work', work)
        app.router.add_get('/api/v1/query', prometheus)
        app.router.add_get('/api/v1/query_range', prometheus)
        self.extra = web.AppRunner(app)
        await self.extra.setup()
        await web.TCPSite(self.extra, '127.0.0.1', 0).start()
        self.service = 'http://127.0.0.1:' + str(self.extra.addresses[0][1])
        self.traffic_service = ServiceRef('jvm-opt', 'target', allow_loopback_proxy=True)
        self.prom = PrometheusClient(self.service, ClientOptions(request_timeout_s=0.5, total_timeout_s=1, attempts=1))
        await self.prom.__aenter__()
        self.collector = TelemetryCollector(self.prom, self.window)

    async def asyncTearDown(self):
        if self.ledger is not None:
            self.ledger.close()
        if self.model is not None:
            self.model.close()
        await self.prom.__aexit__()
        await self.extra.cleanup()
        await super().asyncTearDown()

    async def make_controller(self, route='auto', seed=17, limits=None, max_failures=3,
                              objective=ObjectivePolicy()):
        self.space = SearchSpace((Axis(64, 128, 64), Axis(448, 512, 64), Axis(400, 500, 100),
            Axis(900, 1000, 100), Axis(448, 512, 64), Axis(960, 1024, 64)))
        self.slo = SLO(latency_p95_ms=500, min_duration_s=0.2, min_started=4)
        self.objective = objective
        self.options = OnlineOptions(seed=seed, initial_points=2, history_size=8, repeat_every=7,
            tune_every=2, search=SearchOptions(budget=32, population=4))
        self.model = OnlineOptimizer(self.scratch / 'model.jsonl', self.space, self.slo, policy=self.objective, options=self.options)
        self.program = TrafficProgram((TrafficStage('steady', 0.3, 24, 24),), warmup_s=1.1,
            runner=RunnerOptions(max_scheduler_lag_s=0.3, timeout_s=0.5))
        self.policy = ControllerPolicy(self.baseline, route=route, cooldown_s=0,
            max_consecutive_failures=max_failures,
            route_timeout_s=0.3, route_poll_s=0.01,
            change_limits=limits if limits is not None else ChangeLimits(),
            resize=ResizePolicy(timeout_s=1, poll_s=0.01), rollout=RolloutPolicy(timeout_s=1, poll_s=0.01))
        binding = await controller_binding(self.client, self.ref, self.model, self.collector, self.service, self.program, self.policy, traffic_service=self.traffic_service)
        self.ledger = TrialLedger(self.scratch / 'trials.jsonl', binding, space=self.space, slo=self.slo, policy=self.objective)
        self.controller = OnlineController(self.client, self.ref, self.model, self.ledger, self.journal,
            self.collector, self.service, self.program, self.policy, self.scratch / 'requests', traffic_service=self.traffic_service)
        return self.controller

    async def current(self):
        return configuration_of(await self.controller.reader.snapshot())

    async def reopen_controller(self):
        self.ledger.close()
        self.model.close()
        self.model = OnlineOptimizer(self.scratch / 'model.jsonl', self.space, self.slo, policy=self.objective, options=self.options)
        binding = TrialLedger.read_binding(self.scratch / 'trials.jsonl')
        self.ledger = TrialLedger(self.scratch / 'trials.jsonl', binding, space=self.space, slo=self.slo, policy=self.objective)
        self.controller = OnlineController(self.client, self.ref, self.model, self.ledger, self.journal,
            self.collector, self.service, self.program, self.policy, self.scratch / 'requests', traffic_service=self.traffic_service)
        return self.controller

    async def wait_measuring(self):
        async with asyncio.timeout(5):
            while self.ledger.pending is None or self.ledger.pending.phase != 'measuring':
                await asyncio.sleep(0.01)

    def inject_memory_fault(self, fault):
        memory = self.configs[next(iter(self.configs))]['memoryEvents']
        if fault == 'kill':
            memory['oomKills'] += 1
            memory['oomEvents'] += 1
            memory['maxEvents'] += 1
        elif fault == 'missing':
            self.configs[next(iter(self.configs))]['memoryEvents'] = None
        elif fault == 'path':
            memory['cgroupPath'] += 'moved'
        else:
            raise ValueError('Unknown declared memory fault fixture')



















    async def check_changed_binding(self, change):
        controller = await self.make_controller()
        before = copy.deepcopy(self.target_writes())
        if change == 'image':
            for pod in self.pods.values():
                pod['status']['containerStatuses'][0]['imageID'] = 'containerd://sha256:' + 'b' * 64
        else:
            self.deployment['spec']['template']['spec']['containers'][0]['env'].append({'name': 'EXTERNAL', 'value': 'changed'})
        with self.assertRaises(RecoveryRequired):
            await controller.run([1])
        self.assertEqual(before, self.target_writes())
        self.assertEqual((), self.ledger.records)







    async def check_route_change_rolls_back(self, change):
        controller = await self.make_controller(seed=14)
        await controller.run([1])
        self.route_change_on_gc = change
        records = await controller.run([1])
        self.assertTrue(records[-1].decision.accept)
        self.assertFalse(records[-1].keep_candidate)
        self.assertIn('route_verification_failed', records[-1].revocation)
        self.assertEqual(self.baseline, await self.current())
        self.assertEqual(2, len(self.model.observations))
        self.assertIsNone(self.ledger.pending)






class ControllerHttpTests(ControllerFixture):
    async def test_optimizer_policy_cannot_override_environment_binding(self):
        # Adversarial concrete selector tests the extension boundary; HTTP
        # adapters, workload attestation and journal implementation remain real.
        class ConflictingPolicy(OnlineOptimizer):
            @property
            def binding_options(self):
                return {**super().binding_options, 'deployment_uid': 'foreign'}

        await self.make_controller()
        self.model.close()
        self.model = ConflictingPolicy(self.scratch / 'model.jsonl', self.space, self.slo, policy=self.objective, options=self.options)
        before = copy.deepcopy(self.target_writes())
        with self.assertRaisesRegex(ValueError, 'cannot override workload or runtime'):
            await controller_binding(self.client, self.ref, self.model, self.collector, self.service,
                self.program, self.policy, traffic_service=self.traffic_service)
        self.assertEqual(before, self.target_writes())
        self.assertEqual(0, self.work_requests)

    async def test_child_oom_during_resize_rolls_back_before_sending_new_traffic(self):
        controller = await self.make_controller(seed=14)
        await controller.run([1])
        offered = self.work_requests
        self.oom_on_resource_write = True
        records = await controller.run([1])
        self.assertFalse(records[-1].keep_candidate)
        self.assertIsNone(records[-1].decision.measurement)
        self.assertEqual(offered, self.work_requests)
        self.assertEqual(self.baseline, await self.current())

    async def test_oom_in_new_rollout_container_is_not_treated_as_an_old_historical_event(self):
        controller = await self.make_controller(seed=14, route='rollout')
        await controller.run([1])
        offered = self.work_requests
        self.oom_in_new_cohort = True
        records = await controller.run([1])
        self.assertFalse(records[-1].keep_candidate)
        self.assertIsNone(records[-1].decision.measurement)
        self.assertEqual(offered, self.work_requests)
        self.assertEqual(self.baseline, await self.current())

    async def test_child_oom_during_traffic_is_an_infeasible_observation_without_a_restart(self):
        controller = await self.make_controller(seed=14)
        await controller.run([1])
        identities = (await controller.reader.snapshot()).identities
        self.memory_fault_on_work = 'kill'
        records = await controller.run([1])
        self.assertFalse(records[-1].keep_candidate)
        self.assertEqual(1, self.model.observations[-1].measurement.oom_kills)
        self.assertEqual(0, self.model.observations[-1].measurement.restarts)
        self.assertFalse(self.model.observations[-1].assessment.feasible)
        self.assertEqual(identities, (await controller.reader.snapshot()).identities)
        self.assertEqual(self.baseline, await self.current())

    async def test_sensor_loss_during_traffic_rolls_back_without_a_numeric_observation(self):
        controller = await self.make_controller(seed=14)
        await controller.run([1])
        self.memory_fault_on_work = 'missing'
        records = await controller.run([1])
        self.assertFalse(records[-1].keep_candidate)
        self.assertIsNone(records[-1].decision.measurement)
        self.assertEqual(1, len(self.model.observations))
        self.assertEqual(1, len(self.model.failed_trials))
        self.assertEqual(self.baseline, await self.current())

    async def test_missing_sensor_rejects_new_trial_before_any_target_write(self):
        controller = await self.make_controller(seed=14)
        await controller.run([1])
        self.inject_memory_fault('missing')
        writes = copy.deepcopy(self.target_writes())
        await controller.run([1])
        self.assertEqual(writes, self.target_writes())
        self.assertEqual(1, len(self.model.observations))

    async def test_oom_after_window_vetoes_accept_but_preserves_actual_window_result(self):
        # The resource-saving candidate must reach the post-window OOM guard.
        # Timing is measured and checked by the existing latency SLO.
        objective = ObjectivePolicy(cpu_weight=0.5, memory_weight=0.5, latency_weight=0)
        controller = await self.make_controller(seed=14, objective=objective)
        await controller.run([1])
        self.memory_fault_on_gc = 'kill'
        records = await controller.run([1])
        self.assertTrue(records[-1].decision.accept)
        self.assertFalse(records[-1].keep_candidate)
        self.assertTrue(records[-1].revocation.startswith('memory_event_safety_veto:'))
        # This kill happened after the bracketed window, so its performance
        # observation is retained verbatim; the independent acceptance is vetoed.
        self.assertEqual(0, self.model.observations[-1].measurement.oom_kills)
        self.assertEqual(self.baseline, await self.current())

    async def test_sensor_loss_after_window_vetoes_accept_and_still_restores_resources(self):
        controller = await self.make_controller(seed=14)
        await controller.run([1])
        self.memory_fault_on_gc = 'missing'
        records = await controller.run([1])
        self.assertTrue(records[-1].decision.accept)
        self.assertFalse(records[-1].keep_candidate)
        self.assertTrue(records[-1].revocation.startswith('memory_event_safety_veto:'))
        self.assertEqual(self.baseline, await self.current())

    async def test_reopened_durable_accept_uses_persisted_initial_kernel_counters(self):
        controller = await self.make_controller(seed=14)
        await controller.run([1])
        proposal = self.model.ask(self.program.context(1))
        op = str(uuid.uuid4())
        self.ledger.begin(proposal, self.baseline, 'rollout', operation_id=op,
            reference_objective=self.model.observations[0].assessment.objective)
        async with KubernetesLease(self.client, 'jvm-opt') as lease:
            actor = RolloutActuator(self.client, self.ref, lease, self.journal, self.policy.rollout)
            applied = await actor.apply(proposal.configuration, proposal.trial_id, operation_id=op)
            self.ledger.applied(op, applied.after.identities, tuple(p.restarts for p in applied.after.pods), applied.after.memory_events)
            self.ledger.measuring(op)
            load, query_window = await self.measured_traffic('before-oom-crash.jsonl')
            after = await controller.reader.snapshot()
            scope = MetricScope('jvm-opt', 'target', applied.after.identities, proposal.trial_id)
            report = await self.collector.collect(scope, load, applied.after.window_to(after),
                                                  query_window_utc=query_window)
            self.assertTrue(self.ledger.decide(op, report.measurement).accept)
        self.inject_memory_fault('kill')
        offered = self.work_requests
        controller = await self.reopen_controller()
        records = await controller.run([])
        self.assertFalse(records[-1].keep_candidate)
        self.assertTrue(records[-1].revocation.startswith('memory_event_safety_veto:'))
        self.assertEqual(offered, self.work_requests)
        self.assertEqual(self.baseline, await self.current())
        self.assertEqual(2, len(self.model.observations))

    async def test_baseline_initial_and_bayesian_trials_use_real_http_and_new_measurements(self):
        controller = await self.make_controller()
        records = await controller.run([1, 1, 1])
        self.assertEqual(['baseline', 'initial', 'bayesian'], [r.proposal.mode for r in records])
        self.assertTrue(all(r.phase == 'complete' for r in records))
        self.assertEqual(3, len(self.model.observations))
        self.assertEqual([], self.model.failed_trials)
        self.assertGreater(self.work_requests, 80)
        self.assertTrue(self.prom_queries)
        self.assertIsNone(self.ledger.pending)
        self.ledger.verify_model(self.model)
        for record in records:
            log = self.scratch / 'requests' / f'trial-{record.proposal.trial_id}-{record.operation_id}.requests.jsonl'
            items = [json.loads(line) for line in log.read_text(encoding='utf-8').splitlines()]
            self.assertEqual('summary', items[-1]['kind'])
            event = next(event for event in controller.operations.events
                         if event['kind'] == 'controller_measurement' and event['operation_id'] == record.operation_id)
            clocks = event['traffic_clock']
            evidence = [event for event in controller.operations.events
                        if event['kind'] == 'controller_traffic_clock'
                        and event['operation_id'] == record.operation_id]
            self.assertEqual(1, len(evidence))
            self.assertEqual(clocks, evidence[0]['traffic_clock'])
            anchors = [clocks['before'], clocks['after']]
            before_mid, after_mid = [
                reading['monotonic_before'] + (reading['monotonic_after'] - reading['monotonic_before']) / 2
                for reading in anchors]
            rate = (anchors[1]['wall'] - anchors[0]['wall']) / (after_mid - before_mid)
            for phase, window in (('load', event['report']['query_window_utc']),
                                  ('warmup', event['warmup_window_utc'])):
                for boundary, actual in zip(('started_at', 'offered_end_at'), window, strict=True):
                    expected = anchors[0]['wall'] + (event[phase][boundary] - anchors[0]['wall']) * rate
                    self.assertAlmostEqual(expected, actual, places=6)
            runtime = event['report']['runtime']
            self.assertEqual(items[0]['wall_anchor'], clocks['before']['wall'])
            self.assertEqual(items[-1]['measured'], event['load'])
            self.assertLessEqual(runtime['observed_before'], event['load']['started_at'])
            self.assertLessEqual(event['load']['drain_end_at'], runtime['observed_after'])
        self.assertEqual(self.controller._expected_safe(), await self.current())


    async def test_changed_context_requires_new_baseline_before_exploration(self):
        controller = await self.make_controller()
        records = await controller.run([1, 2])
        self.assertEqual(['baseline', 'baseline'], [r.proposal.mode for r in records])
        self.assertEqual([24, 48], [r.proposal.context.arrival_rps for r in records])
        self.assertEqual(self.baseline, await self.current())


    async def test_prometheus_failure_rolls_back_and_does_not_invent_an_observation(self):
        controller = await self.make_controller()
        await controller.run([1])
        self.prom_mode = 'unavailable'
        records = await controller.run([1])
        self.assertEqual(1, len(records))
        self.assertFalse(records[0].keep_candidate)
        self.assertIsNotNone(records[0].decision.failure)
        self.assertEqual(1, len(self.model.observations))
        self.assertEqual(1, len(self.model.failed_trials))
        self.assertEqual(self.baseline, await self.current())


    async def test_valid_http_errors_are_learned_as_infeasible_after_rollback(self):
        controller = await self.make_controller()
        await controller.run([1])
        self.work_status = 500
        records = await controller.run([1])
        self.assertFalse(records[0].keep_candidate)
        self.assertIsNone(records[0].decision.failure)
        self.assertEqual(2, len(self.model.observations))
        self.assertFalse(self.model.observations[-1].assessment.feasible)
        self.assertEqual(self.baseline, await self.current())


    async def test_bad_baseline_disables_exploration(self):
        controller = await self.make_controller()
        self.work_status = 500
        with self.assertRaises(BaselineRejected):
            await controller.run([1, 1])
        self.assertEqual(1, len(self.ledger.records))
        self.assertIsNone(self.model.pending)
        self.assertEqual(self.baseline, await self.current())


    async def test_clock_rejection_preserves_raw_clock_evidence(self):
        from unittest.mock import patch
        controller = await self.make_controller()
        with patch('jvm_optimizer.controller.fit_projection', side_effect=ValueError('clock rejected')):
            with self.assertRaises(BaselineRejected):
                await controller.run([1])
        events = controller.operations.events
        evidence = [event for event in events if event['kind'] == 'controller_traffic_clock']
        self.assertEqual(1, len(evidence))
        self.assertEqual(self.ledger.records[0].operation_id, evidence[0]['operation_id'])
        samples = evidence[0]['intermediate_clocks']
        self.assertTrue(samples)
        anchors = evidence[0]['traffic_clock']
        self.assertLess(anchors['before']['monotonic_after'], samples[0]['monotonic_before'])
        self.assertLess(samples[-1]['monotonic_after'], anchors['after']['monotonic_before'])
        self.assertFalse(any(event['kind'] == 'controller_measurement' for event in events))

    async def test_baseline_process_change_after_window_disables_exploration(self):
        controller = await self.make_controller()
        self.restart_on_gc = True
        with self.assertRaises(BaselineRejected):
            await controller.run([1, 1])
        self.assertIsNotNone(self.ledger.records[0].revocation)
        self.assertEqual(1, len(self.model.observations))
        self.assertIsNone(self.ledger.pending)


    async def test_stop_during_warmup_rolls_back_and_fsyncs_interrupted_log(self):
        controller = await self.make_controller()
        try:
            await controller.run([1])
        except BaselineRejected as error:
            error.add_note('Unexpected calibration record: ' + repr(self.ledger.records[-1]))
            raise
        stop = asyncio.Event()
        task = asyncio.create_task(controller.run([1], stop=stop))
        await self.wait_measuring()
        # Wait until the real HTTP load writer has created its file.
        await asyncio.sleep(0.05)
        stop.set()
        records = await task
        self.assertFalse(records[-1].keep_candidate)
        self.assertEqual(self.baseline, await self.current())
        record = records[-1]
        raw = self.scratch / 'requests' / f'trial-{record.proposal.trial_id}-{record.operation_id}.requests.jsonl'
        self.assertEqual('interrupted', json.loads(raw.read_text(encoding='utf-8').splitlines()[-1])['kind'])
        evidence = next(event for event in controller.operations.events
                        if event['kind'] == 'controller_traffic_clock' and event['operation_id'] == record.operation_id)
        self.assertLess(evidence['traffic_clock']['before']['monotonic_after'],
                        evidence['traffic_clock']['after']['monotonic_before'])
        self.assertIsNone(self.model.pending)


    async def test_task_cancellation_finishes_rollback_before_propagating(self):
        controller = await self.make_controller()
        await controller.run([1])
        task = asyncio.create_task(controller.run([1]))
        await self.wait_measuring()
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual(self.baseline, await self.current())
        self.assertIsNone(self.model.pending)
        self.assertIsNone(self.ledger.pending)


    async def test_post_measurement_restart_revokes_accept_and_restores_safe_configuration(self):
        # The scenario requires a resource-saving candidate to get as far as
        # provisional acceptance. Loopback latency depends on host scheduling;
        # keep it under the real test SLO, but do not use it to rank this pair.
        objective = ObjectivePolicy(cpu_weight=0.5, memory_weight=0.5, latency_weight=0)
        controller = await self.make_controller(seed=14, objective=objective)
        await controller.run([1])
        self.restart_on_gc = True
        records = await controller.run([1])
        self.assertTrue(records[-1].decision.accept, records[-1])
        self.assertFalse(records[-1].keep_candidate)
        self.assertIsNotNone(records[-1].revocation)
        self.assertEqual(self.baseline, await self.current())
        self.assertEqual(2, len(self.model.observations))


    async def test_auto_selects_real_inplace_route_when_heap_and_qos_stay_fixed(self):
        controller = await self.make_controller(seed=14)
        identities = (await controller.reader.snapshot()).identities
        records = await controller.run([1, 1])
        self.assertEqual('in_place', records[-1].route)
        self.assertTrue(records[-1].keep_candidate)
        self.assertEqual(identities, (await controller.reader.snapshot()).identities)
        self.assertEqual(400, (await self.current()).cpu_request_m)


    async def test_explicit_rollout_resources_route_records_replaced_processes(self):
        controller = await self.make_controller(route='rollout', seed=14)
        identities = (await controller.reader.snapshot()).identities
        records = await controller.run([1, 1])
        self.assertEqual('rollout', records[-1].route)
        self.assertTrue(records[-1].keep_candidate)
        self.assertFalse({p.uid for p in identities} & {p.uid for p in (await controller.reader.snapshot()).identities})


    async def test_new_session_finalizes_durable_accept_without_repeating_the_measurement(self):
        controller = await self.make_controller(seed=14)
        await controller.run([1])
        proposal = self.model.ask(self.program.context(1))
        op = str(uuid.uuid4())
        self.ledger.begin(proposal, self.baseline, 'rollout', operation_id=op,
            reference_objective=self.model.observations[0].assessment.objective)
        async with KubernetesLease(self.client, 'jvm-opt') as lease:
            actor = RolloutActuator(self.client, self.ref, lease, self.journal, self.policy.rollout)
            applied = await actor.apply(proposal.configuration, proposal.trial_id, operation_id=op)
            self.ledger.applied(op, applied.after.identities, tuple(p.restarts for p in applied.after.pods), applied.after.memory_events)
            self.ledger.measuring(op)
            load, query_window = await self.measured_traffic('pre-crash-traffic.jsonl')
            after = await controller.reader.snapshot()
            scope = MetricScope('jvm-opt', 'target', applied.after.identities, proposal.trial_id)
            report = await self.collector.collect(scope, load, applied.after.window_to(after),
                                                  query_window_utc=query_window)
            self.assertTrue(self.ledger.decide(op, report.measurement).accept)
        traffic_before = self.work_requests
        controller = await self.reopen_controller()
        recovered = await controller.run([])
        self.assertTrue(recovered[0].keep_candidate)
        self.assertEqual(proposal.configuration, await self.current())
        self.assertEqual(traffic_before, self.work_requests)
        self.assertEqual(2, len(self.model.observations))


    async def test_active_vpa_blocks_before_any_target_write(self):
        controller = await self.make_controller()
        self.vpa_active = True
        before = copy.deepcopy(self.target_writes())
        from jvm_optimizer.coordination import CompetingController
        with self.assertRaises(CompetingController):
            await controller.run([1])
        self.assertEqual(before, self.target_writes())
        self.assertEqual((), self.ledger.records)


    async def test_new_session_rolls_back_interrupted_applied_trial(self):
        controller = await self.make_controller()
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
        controller = await self.reopen_controller()
        recovered = await controller.run([])
        self.assertEqual(1, len(recovered))
        self.assertFalse(recovered[0].keep_candidate)
        self.assertEqual(self.baseline, await self.current())
        self.assertEqual(1, len(self.model.failed_trials))


    async def test_deleted_service_is_not_required_to_reopen_and_recover_an_interrupted_trial(self):
        controller = await self.make_controller(seed=14)
        await controller.run([1])
        proposal = self.model.ask(self.program.context(1))
        op = str(uuid.uuid4())
        self.ledger.begin(proposal, self.baseline, 'rollout', operation_id=op,
            reference_objective=self.model.observations[0].assessment.objective)
        async with KubernetesLease(self.client, 'jvm-opt') as lease:
            actor = RolloutActuator(self.client, self.ref, lease, self.journal, self.policy.rollout)
            applied = await actor.apply(proposal.configuration, proposal.trial_id, operation_id=op)
            self.ledger.applied(op, applied.after.identities, tuple(p.restarts for p in applied.after.pods), applied.after.memory_events)
        self.service_api = None
        controller = await self.reopen_controller()
        records = await controller.run([])
        self.assertFalse(records[-1].keep_candidate)
        self.assertEqual(self.baseline, await self.current())
        self.assertIsNone(self.model.pending)


    async def test_orphan_model_proposal_is_preserved_as_unapplied_failure(self):
        controller = await self.make_controller()
        await controller.run([1])
        proposal = self.model.ask(self.program.context(1))
        before = copy.deepcopy(self.target_writes())
        controller = await self.reopen_controller()
        records = await controller.run([])
        self.assertEqual('unapplied', records[-1].route)
        self.assertEqual(proposal, self.model.failed_trials[-1][0])
        self.assertEqual(before, self.target_writes())
        self.assertEqual(self.baseline, await self.current())


    async def test_program_shape_cannot_change_under_the_same_history(self):
        controller = await self.make_controller()
        controller.program = replace(self.program, stages=(replace(self.program.stages[0], profile='CPU'),))
        with self.assertRaises(RecoveryRequired):
            await controller.run([1])
        self.assertEqual((), self.ledger.records)


    async def test_unexpected_initial_actual_config_is_rejected_without_overwriting_it(self):
        controller = await self.make_controller()
        for pod in self.pods.values():
            pod['spec']['containers'][0]['resources']['requests']['cpu'] = '400m'
            pod['status']['containerStatuses'][0]['resources']['requests']['cpu'] = '400m'
        before = copy.deepcopy(self.target_writes())
        with self.assertRaises(RecoveryRequired):
            await controller.run([])
        self.assertEqual(before, self.target_writes())
        self.assertEqual(400, (await self.current()).cpu_request_m)


    async def test_external_image_change_prevents_any_trial_write(self):
        await self.check_changed_binding('image')


    async def test_nonmanaged_spec_change_prevents_any_trial_write(self):
        await self.check_changed_binding('spec')


    async def test_frozen_search_runs_new_http_measurements_instead_of_stalling_or_caching(self):
        controller = await self.make_controller(limits=ChangeLimits((0,) * 6))
        records = await controller.run([1, 1, 1])
        self.assertEqual(['baseline', 'remeasure', 'remeasure'], [r.proposal.mode for r in records])
        self.assertTrue(all(r.proposal.configuration == self.baseline for r in records))
        errors = [e for e in self.journal.events if e.get('kind') == 'controller_trial_error']
        self.assertEqual(3, len(self.model.observations), repr(errors))
        self.assertEqual(3, len({o.measurement.started_at for o in self.model.observations}))
        self.assertGreater(self.work_requests, 80)
        self.assertEqual(self.baseline, await self.current())


    async def test_resources_only_region_preserves_real_jvm_identities_and_bounds(self):
        limits = ChangeLimits((0, 0, 100, 100, 64, 64))
        controller = await self.make_controller(limits=limits)
        before = (await controller.reader.snapshot()).identities
        records = await controller.run([1, 1, 1])
        for record in records:
            limits.validate_change(self.space, record.safe_before, record.proposal.configuration)
            self.assertEqual((128, 512), record.proposal.configuration.values()[:2])
        self.assertTrue(all(r.route == 'in_place' for r in records[1:]))
        self.assertEqual(before, (await controller.reader.snapshot()).identities)


    async def test_apply_preflight_rejects_a_caller_proposal_outside_the_bound_region(self):
        controller = await self.make_controller(limits=ChangeLimits((0,) * 6))
        await controller.run([1])
        proposal = self.model.ask(self.program.context(1))  # Deliberately bypass caller-side regional sampling.
        self.assertNotEqual(self.baseline, proposal.configuration)
        record = self.ledger.begin(proposal, self.baseline, 'rollout', operation_id=str(uuid.uuid4()),
            reference_objective=self.model.observations[0].assessment.objective)
        writes_before = copy.deepcopy(self.target_writes())
        async with KubernetesLease(self.client, 'jvm-opt') as lease:
            resize = InPlaceActuator(self.client, self.ref, lease, self.journal, self.policy.resize)
            rollout = RolloutActuator(self.client, self.ref, lease, self.journal, self.policy.rollout)
            with self.assertRaises(ValueError):
                await controller._measure(lease, resize, rollout, record, 1)
            self.assertEqual(writes_before, self.target_writes())
            await controller._recover(lease, resize, rollout, 'change_policy_rejected')
        self.assertEqual(writes_before, self.target_writes())
        self.assertEqual(self.baseline, await self.current())
        self.assertEqual('change_policy_rejected', self.model.failed_trials[-1][1])


    async def test_failure_stop_allows_recovery_but_new_learning_needs_explicit_recalibration_reset(self):
        controller = await self.make_controller(max_failures=1)
        await controller.run([1])
        self.prom_mode = 'unavailable'
        with self.assertRaises(TrialFailureLimit):
            await controller.run([1])
        self.assertEqual(self.baseline, await self.current())
        self.assertEqual((), await controller.run([]))
        requests_before = self.work_requests
        with self.assertRaises(TrialFailureLimit):
            await controller.run([1])
        self.assertEqual(requests_before, self.work_requests)
        self.prom_mode = 'normal'
        records = await controller.run([1], reset_failure_budget=True)
        self.assertEqual('baseline', records[-1].proposal.mode)
        self.assertEqual(2, len(self.model.observations))
        controller = await self.reopen_controller()
        records = await controller.run([1])
        self.assertEqual('bayesian', records[-1].proposal.mode)


    async def test_deleted_service_does_not_prevent_safe_workload_rollback(self):
        await self.check_route_change_rolls_back('delete')


    async def test_recreated_service_does_not_prevent_safe_workload_rollback(self):
        await self.check_route_change_rolls_back('recreate')


    async def test_changed_service_selector_does_not_prevent_safe_workload_rollback(self):
        await self.check_route_change_rolls_back('spec')


    async def test_foreign_endpoint_after_measurement_revokes_accept(self):
        await self.check_route_change_rolls_back('endpoint')
