from __future__ import annotations

import asyncio
import copy
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for directory in (".tools/python", "src/optimizer-engine", "src/load-generator"):
    sys.path.insert(0, str(ROOT / directory))

import test_actuation_http as protocol
from jvm_optimizer.kubernetes import KubernetesStatusError, RuntimeReader
from jvm_optimizer.service_route import ServiceRef, ServiceRouteError, ServiceRouteReader, ServiceRouteTransition


class ServiceRouteHttpTests(protocol.ActuationFixture):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.route_ref = ServiceRef('jvm-opt', 'target')
        self.route = ServiceRouteReader(self.client, self.ref, self.route_ref, 'http://target.jvm-opt.svc:8080')
        self.runtime = await RuntimeReader(self.client, self.ref).snapshot()
        self.pinned = await self.route.identity()

    async def test_exact_owned_ready_cohort_has_raw_slice_versions_and_no_writes(self):
        proof = await self.route.prove(self.runtime, self.pinned)
        self.assertEqual({'target-a', 'target-b'}, {e.pod_name for e in proof.endpoints})
        self.assertFalse(proof.loopback_proxy)
        self.assertTrue(proof.slices)
        proof.verify_bracket(await self.route.prove(self.runtime, self.pinned))
        self.assertEqual([], self.target_writes())

    async def test_direct_cluster_ip_and_canonical_dns_origins(self):
        for origin in ('http://10.96.0.10:8080', 'http://target.jvm-opt.svc.cluster.local:8080', 'http://target.jvm-opt.svc.:8080'):
            with self.subTest(origin=origin):
                reader = ServiceRouteReader(self.client, self.ref, self.route_ref, origin)
                self.assertFalse((await reader.prove(self.runtime, self.pinned)).loopback_proxy)

    async def test_list_item_typemeta_may_be_omitted_but_not_contradict_the_api_resource(self):
        self.endpoint_slices_override = self.render_endpoint_slices()
        self.assertNotIn('kind', self.endpoint_slices_override[0])
        self.assertEqual(2, len((await self.route.prove(self.runtime, self.pinned)).endpoints))
        for fields in ({'kind': 'Service'}, {'apiVersion': 'v1'}):
            self.endpoint_slices_override = self.render_endpoint_slices()
            self.endpoint_slices_override[0].update(fields)
            with self.subTest(fields=fields), self.assertRaises(ServiceRouteError):
                await self.route.prove(self.runtime, self.pinned)

    async def test_loopback_requires_explicit_proxy_mode_and_never_allows_a_foreign_origin(self):
        proxy_ref = ServiceRef('jvm-opt', 'target', allow_loopback_proxy=True)
        reader = ServiceRouteReader(self.client, self.ref, proxy_ref, self.url)
        self.assertTrue((await reader.prove(self.runtime, self.pinned)).loopback_proxy)
        for ref, origin in ((self.route_ref, self.url), (proxy_ref, 'http://foreign.invalid:8080'),
                            (proxy_ref, 'http://user:secret@127.0.0.1:8080'), (proxy_ref, 'http://127.0.0.1:0')):
            with self.subTest(origin=origin), self.assertRaises(ServiceRouteError):
                await ServiceRouteReader(self.client, self.ref, ref, origin).identity()

    async def test_service_recreation_or_spec_change_cannot_reuse_the_pinned_identity(self):
        original = copy.deepcopy(self.service_api)
        for change in ('uid', 'ip'):
            self.service_api = copy.deepcopy(original)
            if change == 'uid':
                self.service_api['metadata']['uid'] = '00000000-0000-0000-0000-000000000097'
            else:
                self.service_api['spec'].update({'clusterIP': '10.96.0.11', 'clusterIPs': ['10.96.0.11']})
            with self.subTest(change=change), self.assertRaises(ServiceRouteError):
                await self.route.prove(self.runtime, self.pinned)

    async def test_unsafe_service_policies_and_wrong_target_container_port_are_rejected(self):
        original = copy.deepcopy(self.service_api)
        mutations = ({'publishNotReadyAddresses': True}, {'type': 'ExternalName'}, {'internalTrafficPolicy': 'Local'},
                     {'sessionAffinity': 'ClientIP'}, {'trafficDistribution': 'PreferSameNode'}, {'selector': {}},
                     {'clusterIPs': ['None'], 'clusterIP': 'None'})
        for fields in mutations:
            self.service_api = copy.deepcopy(original)
            self.service_api['spec'].update(fields)
            with self.subTest(fields=fields), self.assertRaises(ServiceRouteError):
                await self.route.identity()
        self.service_api = original
        self.pods['target-a']['spec']['containers'][0]['ports'][0]['containerPort'] = 9999
        runtime = await RuntimeReader(self.client, self.ref).snapshot()
        with self.assertRaises(ServiceRouteError):
            await self.route.prove(runtime, self.pinned)

    async def test_foreign_slice_owner_manager_ip_and_backend_port_fail_closed(self):
        original = self.render_endpoint_slices()
        for fault in ('owner', 'manager', 'ip', 'port', 'family', 'label'):
            value = copy.deepcopy(original)
            if fault == 'owner':
                value[0]['metadata']['ownerReferences'][0]['uid'] = 'foreign-service'
            elif fault == 'manager':
                value[0]['metadata']['labels']['endpointslice.kubernetes.io/managed-by'] = 'foreign-controller'
            elif fault == 'ip':
                value[0]['endpoints'][0]['addresses'] = ['10.244.99.99']
            elif fault == 'port':
                value[0]['ports'][0]['port'] = 9999
            elif fault == 'family':
                value[0]['addressType'] = 'IPv6'
            else:
                value[0]['metadata']['labels']['kubernetes.io/service-name'] = 'foreign'
            self.endpoint_slices_override = value
            with self.subTest(fault=fault), self.assertRaises(ServiceRouteError):
                await self.route.prove(self.runtime, self.pinned)

    async def test_unready_terminating_or_stale_pod_endpoints_cannot_be_measured(self):
        original = self.render_endpoint_slices()
        for fault in ('ready', 'serving', 'terminating', 'uid', 'missing'):
            value = copy.deepcopy(original)
            endpoint = value[0]['endpoints'][0]
            if fault == 'uid':
                endpoint['targetRef']['uid'] = 'previous-process-pod'
            elif fault == 'missing':
                value[0]['endpoints'].pop()
            else:
                endpoint['conditions'][fault] = fault == 'terminating'
            self.endpoint_slices_override = value
            with self.subTest(fault=fault), self.assertRaises(ServiceRouteTransition):
                await self.route.prove(self.runtime, self.pinned)

    async def test_nullable_conditions_follow_api_defaults_without_truthy_coercion(self):
        original = self.render_endpoint_slices()
        for conditions in (None, {}, {'ready': None, 'serving': None, 'terminating': None}):
            value = copy.deepcopy(original)
            value[0]['endpoints'][0]['conditions'] = conditions
            self.endpoint_slices_override = value
            self.assertEqual(2, len((await self.route.prove(self.runtime, self.pinned)).endpoints))
        for conditions in ({'ready': 1}, {'serving': 'true'}, {'terminating': 0}):
            value = copy.deepcopy(original)
            value[0]['endpoints'][0]['conditions'] = conditions
            self.endpoint_slices_override = value
            with self.subTest(conditions=conditions), self.assertRaises(ServiceRouteError):
                await self.route.prove(self.runtime, self.pinned)

    async def test_multi_address_endpoint_cannot_be_reported_as_multiple_routed_backends(self):
        self.endpoint_slices_override = self.render_endpoint_slices()
        self.endpoint_slices_override[0]['endpoints'][0]['addresses'].append('10.244.0.2')
        with self.assertRaises(ServiceRouteError):
            await self.route.prove(self.runtime, self.pinned)

    async def test_bounded_wait_allows_endpoint_controller_convergence(self):
        self.endpoint_slices_override = []
        async def converge():
            await asyncio.sleep(0.03)
            self.endpoint_slices_override = None
        change = asyncio.create_task(converge())
        proof = await self.route.wait_ready(self.runtime, self.pinned, timeout_s=1, poll_s=0.01)
        await change
        self.assertEqual(2, len(proof.endpoints))
        self.endpoint_slices_override = []
        with self.assertRaises(ServiceRouteError):
            await self.route.wait_ready(self.runtime, self.pinned, timeout_s=0.05, poll_s=0.01)

    async def test_all_slices_are_joined_identical_duplicates_are_deduplicated(self):
        first = self.render_endpoint_slices()[0]
        second = copy.deepcopy(first)
        second['metadata'].update({'uid': '00000000-0000-0000-0000-000000000096', 'name': 'target-slice-2'})
        first['endpoints'] = first['endpoints'][:1]
        self.endpoint_slices_override = [first, second]
        proof = await self.route.prove(self.runtime, self.pinned)
        self.assertEqual(2, len(proof.endpoints))
        self.assertEqual(2, len(proof.slices))

    async def test_dual_stack_requires_each_actual_pod_ip_family(self):
        self.service_api['spec'].update({'clusterIPs': ['10.96.0.10', 'fd00::10']})
        for i, pod in enumerate(self.pods.values(), 1):
            pod['status']['podIPs'].append({'ip': 'fd01::' + str(i)})
        runtime = await RuntimeReader(self.client, self.ref).snapshot()
        pinned = await self.route.identity()
        with self.assertRaises(ServiceRouteTransition):
            await self.route.prove(runtime, pinned)
        v4 = self.render_endpoint_slices()[0]
        v6 = copy.deepcopy(v4)
        v6['addressType'] = 'IPv6'
        v6['metadata'].update({'uid': '00000000-0000-0000-0000-000000000095', 'name': 'target-ipv6'})
        for endpoint in v6['endpoints']:
            endpoint['addresses'] = [self.pods[endpoint['targetRef']['name']]['status']['podIPs'][1]['ip']]
        self.endpoint_slices_override = [v4, v6]
        self.assertEqual(4, len((await self.route.prove(runtime, pinned)).endpoints))

    async def test_slice_version_change_invalidates_the_window_even_when_addresses_match(self):
        before = await self.route.prove(self.runtime, self.pinned)
        self.endpoint_slices_override = self.render_endpoint_slices()
        self.endpoint_slices_override[0]['metadata']['resourceVersion'] = 'changed'
        after = await self.route.prove(self.runtime, self.pinned)
        with self.assertRaises(ServiceRouteError):
            before.verify_bracket(after)

    async def test_missing_service_is_an_api_failure_not_an_empty_success(self):
        self.service_api = None
        with self.assertRaises(KubernetesStatusError):
            await self.route.prove(self.runtime, self.pinned)
