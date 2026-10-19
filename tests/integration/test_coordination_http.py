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
from jvm_optimizer.coordination import (KubernetesLease, LeasePolicy, LeaseBusy, LeaseLost,
    CompetingController, check_capabilities)
from jvm_optimizer.kubernetes import (KubernetesClient, KubernetesOptions, KubernetesStatusError,
    KubernetesWriteUncertain, KubernetesDataError, WorkloadRef)


class CoordinationHttpTests(unittest.IsolatedAsyncioTestCase):
    """Network/coordination protocol fixture with actual concurrent HTTP clients."""

    async def asyncSetUp(self) -> None:
        self.lease = None
        self.write_mode = 'normal'
        self.writes = []
        self.vpa_mode = 'absent'
        self.resize = True
        self.vpas = []
        self.target = {'metadata': {'uid': 'target-uid', 'resourceVersion': '1'}, 'spec': {'value': 1}}

        async def handler(request: web.Request) -> web.Response:
            if request.path == '/api/v1':
                return web.json_response({'resources': [{'name': 'pods/resize', 'namespaced': True,
                    'verbs': ['get', 'patch', 'update']}] if self.resize else []})
            if request.path == '/apis/autoscaling.k8s.io/v1':
                if self.vpa_mode == 'absent':
                    return web.Response(status=404)
                if self.vpa_mode == 'forbidden':
                    return web.Response(status=403)
                return web.json_response({'resources': [{'name': 'verticalpodautoscalers'}]})
            if request.path.endswith('/verticalpodautoscalers'):
                return web.json_response({'metadata': {'resourceVersion': '1'}, 'items': self.vpas})
            is_lease = '/leases' in request.path
            obj = self.lease if is_lease else self.target
            if request.method == 'GET':
                return web.json_response(obj) if obj is not None else web.Response(status=404)
            body = await request.json()
            self.writes.append((request.method, request.path, body, request.headers.get('Content-Type')))
            if request.method == 'POST':
                if self.lease is not None:
                    return web.Response(status=409)
                self.lease = copy.deepcopy(body)
                self.lease['metadata'].update({'uid': 'lease-uid', 'resourceVersion': '1'})
                obj = self.lease
            elif request.method == 'PATCH':
                if obj is None:
                    return web.Response(status=404)
                if body[:2] != [{'op': 'test', 'path': '/metadata/uid', 'value': obj['metadata']['uid']},
                                {'op': 'test', 'path': '/metadata/resourceVersion', 'value': obj['metadata']['resourceVersion']}]:
                    return web.Response(status=422, text='private conflict detail')
                for op in body[2:]:
                    if op['path'] == '/spec' and op['op'] == 'add':
                        obj['spec'] = copy.deepcopy(op['value'])
                    else:
                        return web.Response(status=400)
                obj['metadata']['resourceVersion'] = str(int(obj['metadata']['resourceVersion']) + 1)
            if self.write_mode == 'server_failure_after_commit':
                return web.Response(status=500, text='private server data')
            if self.write_mode == 'timeout_after_commit':
                await asyncio.sleep(0.2)
            if self.write_mode == 'invalid_after_commit':
                return web.Response(text='invalid')
            if self.write_mode == 'redirect':
                return web.Response(status=302, headers={'Location': '/api/v1/redirect'})
            return web.json_response(obj, status=201 if request.method == 'POST' else 200)

        app = web.Application()
        app.router.add_route('*', '/{path:.*}', handler)
        self.backend = web.AppRunner(app)
        await self.backend.setup()
        await web.TCPSite(self.backend, '127.0.0.1', 0).start()
        self.url = 'http://127.0.0.1:' + str(self.backend.addresses[0][1])
        self.ref = WorkloadRef('jvm-opt', 'target', 'target', 'app=target')
        self.policy = LeasePolicy(duration_s=1, renew_interval_s=0.05, safety_margin_s=0.05, poll_s=0.02)

    async def asyncTearDown(self) -> None:
        await self.backend.cleanup()

    def client(self, **options) -> KubernetesClient:
        return KubernetesClient(self.url, KubernetesOptions(request_timeout_s=0.1, total_timeout_s=0.3,
            backoff_s=0, **options), allow_loopback_http=True)

    async def test_conditional_patch_checks_uid_and_resource_version(self) -> None:
        async with self.client() as client:
            initial = await client.get('/apis/apps/v1/namespaces/jvm-opt/deployments/target')
            updated = await client.patch('/apis/apps/v1/namespaces/jvm-opt/deployments/target', initial,
                [{'op': 'add', 'path': '/spec', 'value': {'value': 2}}])
            self.assertEqual(2, updated['spec']['value'])
            self.assertEqual('application/json-patch+json', self.writes[0][3])
            with self.assertRaises(KubernetesStatusError) as caught:
                await client.patch('/apis/apps/v1/namespaces/jvm-opt/deployments/target', initial,
                    [{'op': 'add', 'path': '/spec', 'value': {'value': 3}}])
            self.assertEqual(422, caught.exception.status)
            self.assertNotIn('private', str(caught.exception))
            self.assertEqual(2, self.target['spec']['value'])

    async def test_unknown_write_outcome_is_not_retried_and_is_readable(self) -> None:
        async with self.client(attempts=4) as client:
            for mode in ('server_failure_after_commit', 'timeout_after_commit', 'invalid_after_commit'):
                self.write_mode = mode
                self.writes.clear()
                initial = copy.deepcopy(self.target)
                with self.assertRaises(KubernetesWriteUncertain):
                    await client.patch('/api/v1/target', initial,
                        [{'op': 'add', 'path': '/spec', 'value': {'value': 9}}])
                self.assertEqual(1, len(self.writes))
                actual = await client.get('/api/v1/target')
                self.assertEqual(9, actual['spec']['value'])

    async def test_invalid_patch_and_nonfinite_payload_fail_before_network(self) -> None:
        async with self.client() as client:
            for changes in ([], [{'op': 'replace', 'path': '/metadata', 'value': {}}],
                    [{'op': 'move', 'path': '/spec'}], [{'op': 'add', 'path': '/metadata/uid', 'value': 'other'}]):
                with self.assertRaises(ValueError):
                    await client.patch('/api/v1/target', self.target, changes)
            with self.assertRaises(ValueError):
                await client.create('/api/v1/target', {'value': float('nan')})
        self.assertEqual([], self.writes)

    async def test_lease_excludes_second_writer_and_releases(self) -> None:
        async with self.client() as client:
            a = KubernetesLease(client, 'jvm-opt', holder='writer-a', policy=self.policy)
            b = KubernetesLease(client, 'jvm-opt', holder='writer-b', policy=self.policy)
            async with a:
                await a.ensure_held()
                with self.assertRaises(LeaseBusy):
                    await b.acquire()
                renewed = self.lease['spec']['renewTime']
                deadline = time.monotonic() + 0.8
                while self.lease['spec']['renewTime'] == renewed:
                    self.assertLess(time.monotonic(), deadline, 'Background heartbeat did not renew the live lease')
                    await asyncio.sleep(0.01)
                self.assertEqual('writer-a', self.lease['spec']['holderIdentity'])
            await b.acquire()
            self.assertEqual('writer-b', self.lease['spec']['holderIdentity'])
            self.assertTrue(await b.release())
            self.assertEqual('', self.lease['spec']['holderIdentity'])

    async def test_concurrent_acquisition_has_exactly_one_winner(self) -> None:
        async with self.client() as client:
            contenders = [KubernetesLease(client, 'jvm-opt', holder=f'writer-{i}', policy=self.policy) for i in range(2)]
            results = await asyncio.gather(*(c.acquire() for c in contenders), return_exceptions=True)
            self.assertEqual(1, sum(r is None for r in results))
            self.assertEqual(1, sum(isinstance(r, LeaseBusy) for r in results))
            winner = contenders[results.index(None)]
            self.assertEqual(winner.holder, self.lease['spec']['holderIdentity'])
            await winner.release()

    async def test_old_remote_clock_does_not_allow_immediate_takeover(self) -> None:
        async with self.client() as client:
            a = KubernetesLease(client, 'jvm-opt', holder='writer-a', policy=self.policy)
            await a.acquire()
            self.lease['spec']['renewTime'] = '1990-01-01T00:00:00Z'
            b = KubernetesLease(client, 'jvm-opt', holder='writer-b', policy=self.policy)
            start = time.monotonic()
            with self.assertRaises(LeaseBusy):
                await b.acquire()
            await b.acquire(wait_timeout_s=2)
            self.assertGreaterEqual(time.monotonic() - start, 1.05)
            self.assertEqual('writer-b', self.lease['spec']['holderIdentity'])
            self.assertFalse(await a.release())
            await b.release()

    async def test_holder_change_and_heartbeat_failure_fail_closed(self) -> None:
        async with self.client() as client:
            a = KubernetesLease(client, 'jvm-opt', holder='writer-a', policy=self.policy)
            async with a:
                self.lease['spec']['holderIdentity'] = 'writer-b'
                with self.assertRaises(LeaseLost):
                    await a.ensure_held()
                self.assertFalse(await a.release())
            self.lease = None
            b = KubernetesLease(client, 'jvm-opt', holder='writer-b', policy=self.policy)
            async with b:
                self.write_mode = 'server_failure_after_commit'
                deadline = time.monotonic() + 0.8
                while True:
                    try:
                        b.check_local()
                    except LeaseLost:
                        break
                    self.assertLess(time.monotonic(), deadline, 'Failed heartbeat did not revoke ownership')
                    await asyncio.sleep(0.01)
                self.write_mode = 'normal'

    async def test_uncertain_lease_creation_reads_back_without_second_post(self) -> None:
        self.write_mode = 'timeout_after_commit'
        async with self.client() as client:
            lease = KubernetesLease(client, 'jvm-opt', holder='writer', policy=self.policy)
            await lease.acquire()
            self.assertEqual(1, sum(method == 'POST' for method, *_ in self.writes))
            lease.check_local()
            self.write_mode = 'normal'
            await lease.release()

    async def test_expired_local_lease_cannot_renew_as_live_owner(self) -> None:
        async with self.client() as client:
            lease = KubernetesLease(client, 'jvm-opt', policy=self.policy)
            await lease.acquire()
            await asyncio.sleep(1.01)
            with self.assertRaises(LeaseLost):
                await lease.renew()
            await lease.release()

    async def test_resize_discovery_and_absent_vpa_are_explicit(self) -> None:
        async with self.client() as client:
            cap = await check_capabilities(client, self.ref)
            self.assertTrue(cap.resize)
            self.assertFalse(cap.vpa_api)
            self.resize = False
            self.assertFalse((await check_capabilities(client, self.ref)).resize)

    async def test_vpa_unknown_or_active_blocks_but_off_is_allowed(self) -> None:
        async with self.client() as client:
            self.vpa_mode = 'forbidden'
            with self.assertRaises(KubernetesStatusError):
                await check_capabilities(client, self.ref)
            self.vpa_mode = 'present'
            for mode in (None, 'Auto', 'Initial', 'Recreate', 'InPlaceOrRecreate', 'Unexpected'):
                self.vpas = [{'spec': {'updatePolicy': {'updateMode': mode}}}] if mode is not None else [{'spec': {}}]
                with self.assertRaises(CompetingController):
                    await check_capabilities(client, self.ref)
            self.vpas = [{'spec': {'updatePolicy': {'updateMode': 'Off'}}}]
            self.assertTrue((await check_capabilities(client, self.ref)).vpa_api)


if __name__ == '__main__':
    unittest.main()
