from __future__ import annotations

import asyncio
import copy
import json
import re
import shutil
import sys
import time
import unittest
import uuid
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / '.tools/python'))
sys.path.insert(0, str(ROOT / 'src/optimizer-engine'))
sys.path.insert(0, str(ROOT / 'src/load-generator'))
from aiohttp import web
from jvm_optimizer.actuation import (INTENT_ANNOTATION, ActuationError, InPlaceActuator,
    RecoveryRequired, ResizePolicy, ResourceIntent, RolloutRequired, configuration_of)
from jvm_optimizer.coordination import KubernetesLease
from jvm_optimizer.domain import Configuration
from jvm_optimizer.journal import Journal
from jvm_optimizer.kubernetes import KubernetesClient, KubernetesOptions, KubernetesStatusError, WorkloadRef


def memory_events_fixture():
    """Declared synthetic kernel contract data, never benchmark evidence."""
    return {'available': True, 'unavailableReason': None, 'cgroupPath': '/',
        'eventsFile': '/sys/fs/cgroup/memory.events.local', 'scope': 'cgroup_v2_local',
        'oomEvents': 0, 'oomKills': 0, 'maxEvents': 0, 'observedAtEpochMillis': int(time.time() * 1000)}


def patched(document, operations):
    """Small independent JSON Pointer fixture; failed test never commits a mutation."""
    result = copy.deepcopy(document)
    for operation in operations:
        parts = [p.replace('~1', '/').replace('~0', '~') for p in operation['path'].split('/')[1:]]
        node = result
        for part in parts[:-1]:
            node = node[int(part)] if isinstance(node, list) else node[part]
        key = int(parts[-1]) if isinstance(node, list) else parts[-1]
        if operation['op'] == 'test':
            if node[key] != operation['value']:
                raise ValueError('JSON test conflict')
        elif operation['op'] in ('add', 'replace'):
            node[key] = copy.deepcopy(operation['value'])
        else:
            raise ValueError('Unsupported fixture operation')
    return result


class ActuationFixture(unittest.IsolatedAsyncioTestCase):
    """Stateful HTTP protocol tests; real cluster tests provide independent validation."""

    async def asyncSetUp(self) -> None:
        self.version = 100
        self.mode = 'normal'
        self.vpa_active = False
        self.resize_available = True
        self.rollout_controller = False
        self.rollout_fault = None
        self.rollout_pending = False
        self.oom_on_resource_write = self.oom_in_new_cohort = False
        self.writes = []
        self.lease = None
        self.service_api = {'apiVersion': 'v1', 'kind': 'Service', 'metadata': {
            'name': 'target', 'namespace': 'jvm-opt', 'uid': '00000000-0000-0000-0000-000000000099', 'resourceVersion': '1'},
            'spec': {'type': 'ClusterIP', 'clusterIP': '10.96.0.10', 'clusterIPs': ['10.96.0.10'],
                'selector': {'app': 'target'}, 'ports': [{'name': 'http', 'port': 8080, 'protocol': 'TCP', 'targetPort': 'http'}]}}
        self.endpoint_slices_override = None
        self.route_revision, self.previous_route = 1, None
        self.baseline = Configuration(128, 512, 500, 1000, 512, 1024)
        self.candidate = replace(self.baseline, cpu_request_m=600, cpu_limit_m=1100)
        self.ref = WorkloadRef('jvm-opt', 'target', 'target', 'app=target')
        self.deployment = {'metadata': {'name': 'target', 'namespace': 'jvm-opt', 'uid': 'deployment-uid',
            'generation': 1, 'resourceVersion': '1', 'annotations': {'preserve-me': 'existing'}},
            'spec': {'replicas': 2}, 'status': {'observedGeneration': 1, 'replicas': 2, 'readyReplicas': 2,
                'updatedReplicas': 2, 'availableReplicas': 2}}
        self.rs = {'metadata': {'uid': 'rs-uid', 'ownerReferences': [
            {'controller': True, 'kind': 'Deployment', 'uid': 'deployment-uid'}]}}
        self.pods, self.configs = {}, {}
        for i, name in enumerate(('target-a', 'target-b'), 1):
            resources = {'requests': {'cpu': '500m', 'memory': '512Mi', 'ephemeral-storage': '16Mi'},
                         'limits': {'cpu': '1', 'memory': '1Gi', 'ephemeral-storage': '64Mi'}}
            self.pods[name] = {'metadata': {'name': name, 'namespace': 'jvm-opt', 'uid': f'12345678-1234-1234-1234-{i:012d}',
                'generation': 1, 'resourceVersion': str(i), 'labels': {'research.jvm-opt/owner': 'diploma', 'app': 'target'},
                'ownerReferences': [{'controller': True, 'kind': 'ReplicaSet', 'uid': 'rs-uid'}]},
                'spec': {'nodeName': f'worker-{i}', 'containers': [{'name': 'target', 'resources': copy.deepcopy(resources),
                    'ports': [{'name': 'http', 'containerPort': 8080, 'protocol': 'TCP'}],
                    'resizePolicy': [{'resourceName': 'cpu', 'restartPolicy': 'NotRequired'},
                                     {'resourceName': 'memory', 'restartPolicy': 'NotRequired'}]}]},
                'status': {'phase': 'Running', 'qosClass': 'Burstable', 'conditions': [{'type': 'Ready', 'status': 'True'}],
                    'podIPs': [{'ip': f'10.244.0.{i}'}], 'podIP': f'10.244.0.{i}',
                    'containerStatuses': [{'name': 'target', 'state': {'running': {}}, 'lastState': {}, 'ready': True,
                    'restartCount': 0, 'containerID': 'containerd://' + str(i) * 64, 'resources': copy.deepcopy(resources)}]}}
            self.configs[name] = {'jvmRunId': f'jvm-process-{i}', 'initialHeapBytes': 128 * 1024 ** 2,
                                 'maximumHeapBytes': 512 * 1024 ** 2, 'availableProcessors': 1, 'memoryEvents': memory_events_fixture()}
        template = copy.deepcopy(self.pods['target-a']['spec'])
        template.pop('nodeName')
        template['containers'][0].update({'image': 'target:fixture', 'env': [
            {'name': 'JAVA_TOOL_OPTIONS', 'value': '-XX:+UseG1GC -Xms128m -Xmx512m'},
            {'name': 'KEEP_ENV', 'value': 'unchanged'}]})
        self.deployment['spec']['template'] = {'metadata': {'labels': {'research.jvm-opt/owner': 'diploma', 'app': 'target'}}, 'spec': template}

        async def handler(request: web.Request) -> web.Response:
            path = request.path
            if path.endswith('/services/target'):
                return web.json_response(self.service_api) if self.service_api is not None else web.Response(status=404)
            if path.endswith('/endpointslices'):
                return web.json_response({'metadata': {'resourceVersion': str(self.route_revision)},
                    'items': self.endpoint_slices_override if self.endpoint_slices_override is not None else self.render_endpoint_slices()})
            if path == '/api/v1':
                return web.json_response({'resources': [{'name': 'pods/resize', 'namespaced': True, 'verbs': ['patch']}] if self.resize_available else []})
            if path == '/apis/autoscaling.k8s.io/v1':
                return web.json_response({'resources': [{'name': 'verticalpodautoscalers'}]})
            if path.endswith('/verticalpodautoscalers'):
                return web.json_response({'metadata': {'resourceVersion': '1'}, 'items': [{'spec': {'updatePolicy': {'updateMode': 'Auto'}}}] if self.vpa_active else []})
            if path.endswith('/replicasets'):
                return web.json_response({'metadata': {'resourceVersion': str(self.version)}, 'items': [self.rs]})
            if path.endswith('/pods'):
                return web.json_response({'metadata': {'resourceVersion': str(self.version)}, 'items': list(self.pods.values())})
            if path.endswith('/proxy/configuration'):
                name = path.split('/pods/')[1].split(':')[0]
                if self.configs[name].get('memoryEvents') is not None:
                    self.configs[name]['memoryEvents']['observedAtEpochMillis'] = int(time.time() * 1000)
                return web.json_response(self.configs[name])
            if '/leases' in path:
                if request.method == 'GET':
                    return web.json_response(self.lease) if self.lease else web.Response(status=404)
                if request.method == 'POST':
                    if self.lease is not None:
                        return web.Response(status=409)
                    self.lease = await request.json()
                    self.lease['metadata'].update({'uid': 'lease-uid', 'resourceVersion': str(self.version)})
                    return web.json_response(self.lease, status=201)
                current, kind, name = self.lease, 'lease', ''
            elif '/deployments/target' in path:
                current, kind, name = self.deployment, 'deployment', ''
            elif '/pods/' in path:
                name = path.split('/pods/')[1].split('/')[0]
                current, kind = self.pods[name], 'pod'
            else:
                return web.Response(status=404)
            if request.method == 'GET':
                return web.json_response(current)
            operations = await request.json()
            if kind == 'deployment' and self.mode == 'annotation_cas_once':
                self.version += 1
                current['metadata']['resourceVersion'] = str(self.version)
                self.mode = 'normal'
            try:
                changed = patched(current, operations)
            except (ValueError, KeyError):
                return web.Response(status=422)
            if kind == 'deployment' and self.rollout_controller:
                for container in changed['spec']['template']['spec']['containers']:
                    for values in container['resources'].values():
                        cpu = values.get('cpu', '')
                        if cpu.endswith('m') and int(cpu[:-1]) % 1000 == 0:
                            values['cpu'] = str(int(cpu[:-1]) // 1000)
                        memory = values.get('memory', '')
                        if memory.isdigit():
                            size = int(memory)
                            values['memory'] = str(size // 1024 ** 3) + 'Gi' if size % 1024 ** 3 == 0 else str(size // 1024 ** 2) + 'Mi'
            if request.query.get('dryRun') == 'All':
                return web.json_response(changed)
            self.writes.append((kind, name, copy.deepcopy(operations)))
            if kind == 'pod':
                if self.oom_on_resource_write:
                    self.oom_on_resource_write = False
                    memory = self.configs[name]['memoryEvents']
                    for field in ('oomKills', 'oomEvents', 'maxEvents'):
                        memory[field] += 1
                cpu = changed['spec']['containers'][0]['resources']['requests']['cpu']
                candidate = cpu == '600m'
                if self.mode == 'fail_second' and name == 'target-b' and candidate:
                    return web.Response(status=422)
                status = changed['status']
                status['conditions'] = [{'type': 'Ready', 'status': 'True'}]
                if candidate and self.mode == 'infeasible':
                    status['conditions'].append({'type': 'PodResizePending', 'status': 'True', 'reason': 'Infeasible'})
                else:
                    status['containerStatuses'][0]['resources'] = copy.deepcopy(changed['spec']['containers'][0]['resources'])
                ready = not (candidate and self.mode == 'unready')
                status['containerStatuses'][0]['ready'] = ready
                status['conditions'][0]['status'] = 'True' if ready else 'False'
                self.configs[name]['availableProcessors'] = 2 if candidate else 1
                if candidate and self.mode == 'vpa_after_first':
                    self.vpa_active = True
                if candidate and self.mode == 'generation_change':
                    self.deployment['metadata']['generation'] = 2
                    self.deployment['spec']['replicas'] = 3
                if candidate and self.mode == 'lease_lost':
                    self.lease['spec']['holderIdentity'] = 'other-writer'
            self.version += 1
            spec_changed = kind == 'deployment' and changed['spec'] != current['spec']
            if kind == 'deployment' and (spec_changed or changed['metadata'].get('annotations') != current['metadata'].get('annotations')):
                changed['metadata']['generation'] = current['metadata']['generation'] + 1
                changed['status']['observedGeneration'] = changed['metadata']['generation']
            changed['metadata']['resourceVersion'] = str(self.version)
            current.clear()
            current.update(changed)
            if self.rollout_controller and spec_changed:
                self.render_rollout()
            ready_count = sum(p['status']['containerStatuses'][0]['ready'] for p in self.pods.values())
            if not self.rollout_pending:
                self.deployment['status']['readyReplicas'] = ready_count
                self.deployment['status']['availableReplicas'] = ready_count
            if kind == 'pod' and self.mode == 'unknown_write':
                return web.Response(status=500)
            if kind == 'deployment' and self.mode == 'unknown_rollout_write':
                return web.Response(status=500)
            return web.json_response(current)

        app = web.Application()
        app.router.add_route('*', '/{path:.*}', handler)
        self.server = web.AppRunner(app)
        await self.server.setup()
        await web.TCPSite(self.server, '127.0.0.1', 0).start()
        self.url = 'http://127.0.0.1:' + str(self.server.addresses[0][1])
        self.scratch = ROOT / 'artifacts/test-runs' / ('actuation-' + uuid.uuid4().hex)
        self.scratch.mkdir(parents=True, mode=0o777)
        self.journal = Journal(self.scratch / 'events.jsonl')
        # The fixture tests protocol/CAS/recovery, not a sub-100ms Windows
        # scheduling guarantee. Browser/Docker startup can pause this event loop
        # longer than that; use bounded timeouts that still permit real rollback.
        self.client = KubernetesClient(self.url, KubernetesOptions(request_timeout_s=1, total_timeout_s=3, backoff_s=0), allow_loopback_http=True)
        await self.client.__aenter__()

    async def asyncTearDown(self) -> None:
        self.journal.close()
        await self.client.__aexit__()
        await self.server.cleanup()
        outcome = self._outcome
        result = None if outcome is None else outcome.result
        failed = result is not None and any(
            case is self or getattr(case, 'test_case', None) is self
            for case, _ in result.failures + result.errors)
        if failed:
            print('Retained failing HTTP protocol evidence: ' + str(self.scratch), file=sys.stderr)
        elif self.scratch.resolve().is_relative_to((ROOT / 'artifacts/test-runs').resolve()):
            shutil.rmtree(self.scratch)

    def actuator(self, lease, *, timeout=0.4):
        return InPlaceActuator(self.client, self.ref, lease, self.journal, ResizePolicy(timeout_s=timeout, poll_s=0.01))

    def stored(self):
        return ResourceIntent.decode(self.deployment['metadata']['annotations'][INTENT_ANNOTATION])

    def target_writes(self):
        return [w for w in self.writes if w[0] != 'lease']

    def render_endpoint_slices(self):
        endpoints = [{'addresses': [p['status']['podIP']], 'conditions': {'ready': True, 'serving': True, 'terminating': False},
            'targetRef': {'kind': 'Pod', 'namespace': 'jvm-opt', 'name': name, 'uid': p['metadata']['uid']}}
            for name, p in sorted(self.pods.items())]
        signature = json.dumps(endpoints, sort_keys=True)
        if signature != self.previous_route:
            self.previous_route = signature
            self.route_revision += 1
        return [{'addressType': 'IPv4',
            'metadata': {'name': 'target-slice', 'namespace': 'jvm-opt', 'uid': '00000000-0000-0000-0000-000000000098',
                'resourceVersion': str(self.route_revision), 'labels': {'kubernetes.io/service-name': 'target',
                    'endpointslice.kubernetes.io/managed-by': 'endpointslice-controller.k8s.io'},
                'ownerReferences': [{'controller': True, 'kind': 'Service', 'name': 'target', 'uid': self.service_api['metadata']['uid']}]},
            'ports': [{'name': 'http', 'port': 8080, 'protocol': 'TCP'}], 'endpoints': endpoints}]

    def render_rollout(self):
        """Explicit protocol controller fixture, independently checked by live Deployment tests."""
        template = self.deployment['spec']['template']
        container = template['spec']['containers'][0]
        status = self.deployment['status']
        status['conditions'] = []
        if self.rollout_fault and container['resources']['requests']['cpu'] == '2100m':
            self.rollout_pending = True
            status.update({'updatedReplicas': 1, 'readyReplicas': 1, 'availableReplicas': 1})
            if self.rollout_fault == 'quota':
                status['conditions'] = [{'type': 'ReplicaFailure', 'status': 'True', 'reason': 'FailedCreate'}]
            return
        self.rollout_pending = False
        self.rs['metadata']['uid'] = 'rs-' + str(self.version)
        options = next(e['value'] for e in container['env'] if e['name'] == 'JAVA_TOOL_OPTIONS')
        initial = int(re.search(r'-Xms(\d+)m', options)[1]) * 1024 ** 2
        maximum = int(re.search(r'-Xmx(\d+)m', options)[1]) * 1024 ** 2
        prototypes = list(self.pods.values())
        self.pods, self.configs = {}, {}
        for i, prototype in enumerate(prototypes):
            pod = copy.deepcopy(prototype)
            name = f'target-rollout-{self.version}-{i}'
            pod['metadata'].update({'name': name, 'uid': str(uuid.uuid4()), 'resourceVersion': str(self.version),
                'ownerReferences': [{'controller': True, 'kind': 'ReplicaSet', 'uid': self.rs['metadata']['uid']}]})
            pod['spec'] = copy.deepcopy(template['spec'])
            pod['spec']['nodeName'] = f'worker-{i}'
            pod['status']['conditions'] = [{'type': 'Ready', 'status': 'True'}]
            target = pod['status']['containerStatuses'][0]
            target.update({'ready': True, 'restartCount': 0, 'containerID': 'containerd://' + uuid.uuid4().hex * 2,
                           'resources': copy.deepcopy(container['resources'])})
            self.pods[name] = pod
            self.configs[name] = {'jvmRunId': 'jvm-rollout-' + uuid.uuid4().hex, 'initialHeapBytes': initial,
                                  'maximumHeapBytes': maximum, 'availableProcessors': 1, 'memoryEvents': memory_events_fixture()}
            if self.oom_in_new_cohort:
                self.oom_in_new_cohort = False
                for field in ('oomKills', 'oomEvents', 'maxEvents'):
                    self.configs[name]['memoryEvents'][field] = 1
        status.update({'replicas': len(self.pods), 'updatedReplicas': len(self.pods),
                       'readyReplicas': len(self.pods), 'availableReplicas': len(self.pods)})


class ActuationHttpTests(ActuationFixture):
    async def test_planned_operation_identity_survives_remote_apply_and_rejects_reuse(self):
        planned = str(uuid.uuid4())
        async with KubernetesLease(self.client, 'jvm-opt') as lease:
            actor = self.actuator(lease)
            result = await actor.apply(self.candidate, 1, operation_id=planned)
            self.assertEqual(planned, result.intent.operation_id)
            self.assertEqual(planned, self.stored().operation_id)
            await actor.accept(planned)
            writes_before = copy.deepcopy(self.target_writes())
            with self.assertRaises(RecoveryRequired):
                await actor.apply(self.candidate, 1, operation_id=planned)
            self.assertEqual(writes_before, self.target_writes())
            await actor.rollback(planned)

    async def test_invalid_planned_identity_is_rejected_without_remote_writes(self):
        async with KubernetesLease(self.client, 'jvm-opt') as lease:
            actor = self.actuator(lease)
            writes_before = copy.deepcopy(self.target_writes())
            events_before = self.journal.events
            for value in ('', 'not-a-uuid', uuid.uuid4().hex, str(uuid.uuid4()).upper()):
                with self.assertRaises(ValueError):
                    await actor.apply(self.candidate, 1, operation_id=value)
            self.assertEqual(writes_before, self.target_writes())
            self.assertEqual(events_before, self.journal.events)

    async def test_cohort_apply_accept_rollback_and_extra_keys(self) -> None:
        async with KubernetesLease(self.client, 'jvm-opt') as lease:
            actuator = self.actuator(lease)
            result = await actuator.apply(self.candidate, 1)
            self.assertEqual('applied', self.stored().state)
            self.assertEqual(self.candidate, configuration_of(result.after))
            self.assertGreater(result.after.deployment_generation, result.before.deployment_generation)
            self.assertEqual(result.before.identities, result.after.identities)
            self.assertEqual('existing', self.deployment['metadata']['annotations']['preserve-me'])
            for pod in self.pods.values():
                self.assertEqual('16Mi', pod['spec']['containers'][0]['resources']['requests']['ephemeral-storage'])
                self.assertEqual('64Mi', pod['spec']['containers'][0]['resources']['limits']['ephemeral-storage'])
            await actuator.accept(result.intent.operation_id)
            self.assertEqual('accepted', self.stored().state)
            restored = await actuator.rollback(result.intent.operation_id)
            self.assertEqual(self.baseline, configuration_of(restored))
            self.assertEqual('rolled_back', self.stored().state)
        kinds = [e['kind'] for e in self.journal.events]
        self.assertLess(kinds.index('intent_write_pending'), kinds.index('pod_resize_pending'))

    async def test_partial_failure_restores_every_pod(self) -> None:
        self.mode = 'fail_second'
        async with KubernetesLease(self.client, 'jvm-opt') as lease:
            actuator = self.actuator(lease)
            with self.assertRaises(KubernetesStatusError):
                await actuator.apply(self.candidate, 1)
            self.assertEqual('rolled_back', self.stored().state)
            self.assertEqual(self.baseline, configuration_of(await actuator.reader.snapshot()))

    async def test_annotation_status_conflict_rereads_instead_of_stale_retry(self) -> None:
        self.mode = 'annotation_cas_once'
        async with KubernetesLease(self.client, 'jvm-opt') as lease:
            result = await self.actuator(lease).apply(self.candidate, 1)
            self.assertEqual(self.candidate, configuration_of(result.after))
        self.assertTrue(any(e['kind'] == 'intent_cas_conflict_reread' for e in self.journal.events))

    async def test_infeasible_and_unready_candidates_roll_back(self) -> None:
        async with KubernetesLease(self.client, 'jvm-opt') as lease:
            actuator = self.actuator(lease, timeout=1)
            for index, mode in enumerate(('infeasible', 'unready'), 1):
                self.mode = mode
                with self.assertRaises(ActuationError) as rejected:
                    await actuator.apply(self.candidate, index)
                self.assertEqual('rolled_back', self.stored().state,
                    f'{type(rejected.exception).__name__}: {rejected.exception}; cause={rejected.exception.__cause__!r}')
                self.assertEqual(self.baseline, configuration_of(await actuator.reader.snapshot()))

    async def test_heap_qos_native_reserve_and_restart_policy_reject_before_intent(self) -> None:
        async with KubernetesLease(self.client, 'jvm-opt') as lease:
            actuator = self.actuator(lease)
            for config in (replace(self.baseline, xmx_mib=640),
                           replace(self.baseline, memory_limit_mib=576),
                           replace(self.baseline, cpu_request_m=1000, memory_request_mib=1024)):
                with self.assertRaises((ActuationError, RolloutRequired)):
                    await actuator.apply(config, 1)
                self.assertEqual([], self.target_writes())
            self.pods['target-a']['spec']['containers'][0]['resizePolicy'][1]['restartPolicy'] = 'RestartContainer'
            with self.assertRaises(RolloutRequired):
                await actuator.apply(replace(self.baseline, memory_request_mib=640), 1)
            self.assertEqual([], self.target_writes())

    async def test_unknown_pod_write_is_read_back_without_duplicate(self) -> None:
        self.mode = 'unknown_write'
        async with KubernetesLease(self.client, 'jvm-opt') as lease:
            result = await self.actuator(lease).apply(self.candidate, 1)
            self.assertEqual(self.candidate, configuration_of(result.after))
            self.assertEqual(2, sum(kind == 'pod' for kind, *_ in self.writes))

    async def test_pending_trial_recovered_with_new_lease_and_journal(self) -> None:
        async with KubernetesLease(self.client, 'jvm-opt') as lease:
            await self.actuator(lease).apply(self.candidate, 1)
        self.journal.close()
        self.journal = Journal(self.scratch / 'fresh-process.jsonl')
        async with KubernetesLease(self.client, 'jvm-opt') as lease:
            restored = await self.actuator(lease).recover()
            self.assertEqual(self.baseline, configuration_of(restored))
            self.assertEqual('rolled_back', self.stored().state)

    async def test_accepted_intent_reconciles_replacement_pod(self) -> None:
        async with KubernetesLease(self.client, 'jvm-opt') as lease:
            actuator = self.actuator(lease)
            result = await actuator.apply(self.candidate, 1)
            await actuator.accept(result.intent.operation_id)
            pod = self.pods['target-b']
            pod['metadata']['uid'] = '12345678-1234-1234-1234-000000000099'
            pod['status']['containerStatuses'][0]['containerID'] = 'containerd://' + 'f' * 64
            self.configs['target-b']['jvmRunId'] = 'replacement-process'
            base = copy.deepcopy(self.pods['target-a']['spec']['containers'][0]['resources'])
            base['requests']['cpu'], base['limits']['cpu'] = '500m', '1000m'
            pod['spec']['containers'][0]['resources'] = copy.deepcopy(base)
            pod['status']['containerStatuses'][0]['resources'] = copy.deepcopy(base)
            reconciled = await actuator.recover()
            self.assertEqual(self.candidate, configuration_of(reconciled))
            self.assertEqual('accepted', self.stored().state)

    async def test_replaced_process_cannot_accept_original_trial(self) -> None:
        async with KubernetesLease(self.client, 'jvm-opt') as lease:
            actuator = self.actuator(lease)
            result = await actuator.apply(self.candidate, 1)
            self.configs['target-a']['jvmRunId'] = 'other-process'
            with self.assertRaisesRegex(ActuationError, 'cohort changed'):
                await actuator.accept(result.intent.operation_id)
            self.assertEqual('applied', self.stored().state)

    async def test_vpa_or_lost_lease_prevents_blind_rollback_then_recovery(self) -> None:
        for mode in ('vpa_after_first', 'lease_lost'):
            self.mode = mode
            async with KubernetesLease(self.client, 'jvm-opt') as lease:
                actuator = self.actuator(lease)
                with self.assertRaises(RecoveryRequired):
                    await actuator.apply(self.candidate, 1)
                self.assertEqual('applying', self.stored().state)
            self.mode, self.vpa_active = 'normal', False
            self.lease['spec']['holderIdentity'] = ''
            async with KubernetesLease(self.client, 'jvm-opt') as lease:
                self.assertEqual(self.baseline, configuration_of(await self.actuator(lease).recover()))

    async def test_changed_deployment_generation_and_corrupt_intent_block(self) -> None:
        self.mode = 'generation_change'
        async with KubernetesLease(self.client, 'jvm-opt') as lease:
            actuator = self.actuator(lease)
            with self.assertRaises(RecoveryRequired):
                await actuator.apply(self.candidate, 1)
            with self.assertRaises(RecoveryRequired):
                await actuator.recover()
            self.deployment['metadata']['annotations'][INTENT_ANNOTATION] = '{broken json'
            with self.assertRaises(RecoveryRequired):
                await actuator.intent()

    async def test_no_resize_api_returns_explicit_rollout_requirement(self) -> None:
        self.resize_available = False
        async with KubernetesLease(self.client, 'jvm-opt') as lease:
            with self.assertRaises(RolloutRequired):
                await self.actuator(lease).apply(self.candidate, 1)
        self.assertEqual([], self.target_writes())


if __name__ == '__main__':
    unittest.main()
