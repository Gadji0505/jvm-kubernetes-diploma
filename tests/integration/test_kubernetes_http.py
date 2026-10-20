from __future__ import annotations

import asyncio
import copy
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / '.tools/python'))
sys.path.insert(0, str(ROOT / 'src/optimizer-engine'))
sys.path.insert(0, str(ROOT / 'src/load-generator'))
from aiohttp import web
from jvm_optimizer.kubernetes import (KubernetesClient, KubernetesOptions, KubernetesError,
    KubernetesDataError, KubernetesStatusError, RuntimeReader, WorkloadRef, quantity)


class KubernetesHttpTests(unittest.IsolatedAsyncioTestCase):
    """Actual loopback HTTP API contract fixtures; no cluster efficacy is implied."""

    async def asyncSetUp(self) -> None:
        self.calls = []
        self.mode = 'normal'
        self.pod_lists = 0
        self.resources = {'requests': {'cpu': '500m', 'memory': '512Mi'},
                          'limits': {'cpu': '1', 'memory': '1Gi'}}
        self.deployment = {'metadata': {'uid': 'deployment-uid', 'generation': 1},
            'spec': {'replicas': 1}, 'status': {'observedGeneration': 1, 'replicas': 1,
            'readyReplicas': 1, 'updatedReplicas': 1, 'availableReplicas': 1}}
        self.rs = {'metadata': {'uid': 'rs-uid', 'ownerReferences': [
            {'controller': True, 'kind': 'Deployment', 'uid': 'deployment-uid'}]}}
        self.pod = {'metadata': {'name': 'target-abc', 'namespace': 'jvm-opt',
            'uid': '12345678-1234-1234-1234-123456789abc', 'labels': {'research.jvm-opt/owner': 'diploma'},
            'ownerReferences': [{'controller': True, 'kind': 'ReplicaSet', 'uid': 'rs-uid'}]},
            'spec': {'nodeName': 'worker', 'containers': [{'name': 'target', 'resources': copy.deepcopy(self.resources)}]},
            'status': {'phase': 'Running', 'qosClass': 'Burstable', 'conditions': [{'type': 'Ready', 'status': 'True'}],
            'containerStatuses': [{'name': 'target', 'state': {'running': {'startedAt': '2026-10-19T00:00:00Z'}},
            'ready': True, 'restartCount': 0, 'lastState': {}, 'containerID': 'containerd://' + 'a' * 64,
            'resources': copy.deepcopy(self.resources)}]}}
        self.config = {'jvmRunId': 'test-jvm-uuid', 'initialHeapBytes': 128 * 1024 ** 2,
                       'maximumHeapBytes': 512 * 1024 ** 2, 'availableProcessors': 1,
                       'memoryEvents': {'available': True, 'unavailableReason': None, 'cgroupPath': '/',
                         'eventsFile': '/sys/fs/cgroup/memory.events.local', 'scope': 'cgroup_v2_local',
                         'oomEvents': 0, 'oomKills': 0, 'maxEvents': 0, 'observedAtEpochMillis': int(time.time() * 1000)}}

        async def handler(request: web.Request) -> web.Response:
            self.calls.append((request.path, dict(request.query)))
            if self.mode == 'forbidden':
                return web.json_response({'message': 'private-server-body'}, status=403)
            if self.mode == 'redirect':
                return web.Response(status=302, headers={'Location': '/api/v1/redirected'})
            if self.mode == 'transient' and len(self.calls) == 1:
                return web.Response(status=503)
            if self.mode == 'unavailable':
                return web.Response(status=503)
            if self.mode == 'slow':
                await asyncio.sleep(0.2)
            if self.mode == 'large':
                return web.Response(body=b'x' * 5000)
            if self.mode == 'invalid':
                return web.Response(text='invalid json')
            if request.path.endswith('/deployments/target'):
                return web.json_response(self.deployment)
            if request.path.endswith('/replicasets'):
                return web.json_response({'metadata': {'resourceVersion': '10'}, 'items': [self.rs]})
            if request.path.endswith('/pods'):
                self.pod_lists += 1
                pod = copy.deepcopy(self.pod)
                if self.mode == 'restart_during_snapshot' and self.pod_lists > 1:
                    pod['status']['containerStatuses'][0]['restartCount'] += 1
                    pod['status']['containerStatuses'][0]['containerID'] = 'containerd://' + 'b' * 64
                return web.json_response({'metadata': {'resourceVersion': str(10 + self.pod_lists)}, 'items': [pod]})
            if request.path.endswith('/configuration'):
                if self.config.get('memoryEvents') is not None:
                    self.config['memoryEvents']['observedAtEpochMillis'] = int(time.time() * 1000)
                return web.json_response(self.config)
            if request.path.endswith('/pages'):
                continuation = request.query.get('continue', '')
                return web.json_response({'metadata': {'resourceVersion': '2' if self.mode == 'changed_page' and continuation else '1',
                    'continue': 'token' if not continuation or self.mode == 'repeated_page' else ''}, 'items': [{'page': 2 if continuation else 1}]})
            return web.json_response({'ok': True})

        app = web.Application()
        app.router.add_get('/{path:.*}', handler)
        self.server = web.AppRunner(app)
        await self.server.setup()
        await web.TCPSite(self.server, '127.0.0.1', 0).start()
        self.url = 'http://127.0.0.1:' + str(self.server.addresses[0][1])
        self.ref = WorkloadRef('jvm-opt', 'target', 'target', 'app=target')

    async def asyncTearDown(self) -> None:
        await self.server.cleanup()

    def client(self, **kwargs) -> KubernetesClient:
        return KubernetesClient(self.url, KubernetesOptions(**kwargs), allow_loopback_http=True)

    async def test_complete_snapshot_and_window_are_attributed(self) -> None:
        async with self.client() as client:
            reader = RuntimeReader(client, self.ref)
            before = await reader.snapshot()
            after = await reader.snapshot()
        pod = before.pods[0]
        self.assertEqual(500, pod.applied_resources.cpu_request_m)
        self.assertEqual(1024 ** 3, pod.applied_resources.memory_limit_bytes)
        self.assertEqual(pod.desired_resources, pod.applied_resources)
        self.assertEqual(0, before.window_to(after).restarts)
        self.assertEqual('test-jvm-uuid', before.identities[0].jvm_run_id)
        self.assertTrue(before.started_at <= before.completed_at <= after.started_at <= after.completed_at)

    async def test_unready_and_foreign_owned_workloads_fail_closed(self) -> None:
        for failure in ('not_ready', 'foreign_rs', 'foreign_pod', 'terminating', 'missing_owner'):
            with self.subTest(failure=failure):
                original_pod, original_rs = copy.deepcopy(self.pod), copy.deepcopy(self.rs)
                if failure == 'not_ready':
                    self.pod['status']['containerStatuses'][0]['ready'] = False
                elif failure == 'foreign_rs':
                    self.rs['metadata']['ownerReferences'][0]['uid'] = 'other-deployment'
                elif failure == 'foreign_pod':
                    self.pod['metadata']['ownerReferences'][0]['uid'] = 'other-rs'
                elif failure == 'terminating':
                    self.pod['metadata']['deletionTimestamp'] = '2026-10-19T00:00:00Z'
                else:
                    self.pod['metadata'].pop('ownerReferences')
                async with self.client() as client:
                    with self.assertRaises((KubernetesDataError, ValueError)):
                        await RuntimeReader(client, self.ref).snapshot()
                self.pod, self.rs = original_pod, original_rs

    async def test_absent_restart_count_is_never_zero(self) -> None:
        self.pod['status']['containerStatuses'][0].pop('restartCount')
        async with self.client() as client:
            with self.assertRaisesRegex(KubernetesDataError, 'restart count'):
                await RuntimeReader(client, self.ref).snapshot()

    async def test_child_oom_changes_counter_without_a_container_restart(self) -> None:
        async with self.client() as client:
            reader = RuntimeReader(client, self.ref)
            before = await reader.snapshot()
            self.config['memoryEvents'].update({'oomKills': 1, 'oomEvents': 2, 'maxEvents': 4})
            after = await reader.snapshot()
        window = before.window_to(after)
        self.assertEqual(before.identities, after.identities)
        self.assertEqual(0, window.restarts)
        self.assertEqual(1, window.oom_kills)

    async def test_missing_sensor_still_allows_resource_snapshot_but_not_measurement(self) -> None:
        async with self.client() as client:
            reader = RuntimeReader(client, self.ref)
            before = await reader.snapshot()
            self.config.pop('memoryEvents')
            after = await reader.snapshot()
        self.assertEqual(before.pods[0].desired_resources, after.pods[0].desired_resources)
        with self.assertRaisesRegex(KubernetesDataError, 'memory event'):
            before.window_to(after)

    async def test_memory_counter_reset_and_source_change_invalidate_window(self) -> None:
        async with self.client() as client:
            reader = RuntimeReader(client, self.ref)
            self.config['memoryEvents']['oomKills'] = 1
            before = await reader.snapshot()
            self.config['memoryEvents']['oomKills'] = 0
            after = await reader.snapshot()
            with self.assertRaisesRegex(KubernetesDataError, 'backwards'):
                before.window_to(after)
            self.config['memoryEvents']['oomKills'] = 1
            self.config['memoryEvents']['cgroupPath'] = '/moved'
            after = await reader.snapshot()
            with self.assertRaisesRegex(KubernetesDataError, 'source changed'):
                before.window_to(after)

    async def test_rollout_and_restart_during_snapshot_are_rejected(self) -> None:
        self.deployment['status']['updatedReplicas'] = 0
        async with self.client() as client:
            reader = RuntimeReader(client, self.ref)
            with self.assertRaisesRegex(KubernetesDataError, 'rolled out'):
                await reader.snapshot()
            self.deployment['status']['updatedReplicas'] = 1
            self.mode = 'restart_during_snapshot'
            with self.assertRaisesRegex(KubernetesDataError, 'changed while'):
                await reader.snapshot()

    async def test_windows_reject_restart_and_changed_configuration(self) -> None:
        async with self.client() as client:
            reader = RuntimeReader(client, self.ref)
            before = await reader.snapshot()
            self.config['maximumHeapBytes'] *= 2
            after = await reader.snapshot()
            with self.assertRaisesRegex(KubernetesDataError, 'configuration changed'):
                before.window_to(after)
            self.config['maximumHeapBytes'] //= 2
            self.pod['status']['containerStatuses'][0]['restartCount'] = 1
            self.pod['status']['containerStatuses'][0]['lastState'] = {'terminated': {'reason': 'OOMKilled'}}
            after = await reader.snapshot()
            self.assertEqual('OOMKilled', after.pods[0].last_termination_reason)
            with self.assertRaises(KubernetesDataError):
                before.window_to(after)

    async def test_missing_applied_resources_are_explicit_and_not_spec(self) -> None:
        self.pod['status']['containerStatuses'][0].pop('resources')
        async with self.client() as client:
            snapshot = await RuntimeReader(client, self.ref).snapshot()
        self.assertIsNone(snapshot.pods[0].applied_resources)
        self.assertEqual(500, snapshot.pods[0].desired_resources.cpu_request_m)

    async def test_pagination_preserves_snapshot_and_detects_bad_tokens(self) -> None:
        async with self.client() as client:
            pages = await client.list('/api/v1/pages', 'app=target')
            self.assertEqual(({'page': 1}, {'page': 2}), pages)
            for mode in ('changed_page', 'repeated_page'):
                self.mode = mode
                with self.assertRaises(KubernetesDataError):
                    await client.list('/api/v1/pages', 'app=target')
        async with self.client(max_pages=1) as client:
            with self.assertRaisesRegex(KubernetesDataError, 'page budget'):
                await client.list('/api/v1/pages', '')

    async def test_transient_retries_and_permanent_status_no_retry(self) -> None:
        self.mode = 'transient'
        async with self.client(backoff_s=0) as client:
            await client.get('/api/v1/health')
            self.assertEqual(2, len(self.calls))
            for mode, code in (('forbidden', 403), ('redirect', 302)):
                self.calls.clear()
                self.mode = mode
                with self.assertRaises(KubernetesStatusError) as caught:
                    await client.get('/api/v1/health')
                self.assertEqual(code, caught.exception.status)
                self.assertNotIn('private-server-body', str(caught.exception))
                self.assertEqual(1, len(self.calls))

    async def test_deadline_body_size_json_and_retry_limits(self) -> None:
        for mode in ('large', 'invalid'):
            self.mode = mode
            async with self.client(max_response_bytes=100) as client:
                with self.assertRaises(KubernetesDataError):
                    await client.get('/api/v1/health')
        self.calls.clear()
        self.mode = 'unavailable'
        async with self.client(attempts=2, backoff_s=0) as client:
            with self.assertRaises(KubernetesError):
                await client.get('/api/v1/health')
        self.assertEqual(2, len(self.calls))
        self.mode = 'slow'
        started = time.perf_counter()
        async with self.client(total_timeout_s=0.05) as client:
            with self.assertRaises(KubernetesError):
                await client.get('/api/v1/health')
        self.assertLess(time.perf_counter() - started, 0.18)

    def test_quantities_and_unsafe_origins(self) -> None:
        for raw, cpu, expected in [('0.5', True, 500), ('500m', True, 500), ('1', True, 1000),
                ('1Gi', False, 1073741824), ('1.5Gi', False, 1610612736), ('512Mi', False, 536870912),
                ('1e3', False, 1000), ('1M', False, 1000000), ('1000000n', True, 1)]:
            self.assertEqual(expected, quantity(raw, cpu=cpu))
        for raw in ('-1', '0', '500m', 'NaN', '1e999', '2.4foo', ''):
            with self.assertRaises(KubernetesDataError):
                quantity(raw, cpu=False)
        for url in ('http://example.com', 'http://localhost:8001', 'https://user:secret@host', 'https://host/prefix'):
            with self.assertRaises(ValueError):
                KubernetesClient(url, allow_loopback_http=True)
        with self.assertRaises(ValueError):
            KubernetesClient(self.url, token_file=Path('token'), allow_loopback_http=True)

    async def test_lifecycle_and_path_validation(self) -> None:
        client = self.client()
        with self.assertRaises(RuntimeError):
            await client.get('/api/v1/pods')
        async with client:
            with self.assertRaises(RuntimeError):
                await client.__aenter__()
            for path in ('https://other', '/api/../secret', '/api/v1/pods?x=1'):
                with self.assertRaises(ValueError):
                    await client.get(path)


if __name__ == '__main__':
    unittest.main()
