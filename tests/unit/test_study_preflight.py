"""Real archived Pod/JVM/kernel fields within synthetic unit API envelopes.

These mutations are audit test vectors, never live CPU-limit evidence.
"""
import copy
import json
import unittest

from analysis.prepare_cpu_followup import configuration, schedule
from analysis.study_preflight import audit, NODE_NAMES
from analysis.warmup_statistics import ROOT, sha
from jvm_optimizer.configuration import load_configuration
from jvm_optimizer.rollout import configured_spec
from test_study_initialization import BASE, SOURCE, snapshot_configuration


def vector(cpu_limit=1000, restarts=0):
    policy = configuration(load_configuration(ROOT / 'infra/optimizer/pilot-allocation-1.json'),
                           next(r for r in schedule() if r.cpu_limit_m == cpu_limit))
    expected = policy.execution.controller.baseline
    before = json.loads((SOURCE / 'operator-128-report.json').read_bytes())['after']
    snapshot_configuration(before, expected)
    for pod in before['pods']:
        pod['restarts'] = restarts
        pod['raw_pod']['status']['containerStatuses'][0]['restartCount'] = restarts
    after = copy.deepcopy(before)
    after['started_at'] = before['completed_at'] + 1
    after['completed_at'] = after['started_at'] + 1
    final = json.loads((SOURCE / 'after-128-report.json').read_bytes())
    kernels = {p['uid']: dict(cpu_max=f'{cpu_limit * p["cpu_period"] // 1000} {p["cpu_period"]}',
        memory_max=str(p['memory_max']), memory_events=p['kernel_memory_events'], jar_sha256=p['jar_sha256'])
        for p in final['pods']}
    raw = after['pods'][0]['raw_pod']
    rs_uid = raw['metadata']['ownerReferences'][0]['uid']
    deployment = dict(metadata=dict(uid=after['deployment_uid'], generation=after['deployment_generation'],
        labels={'app.kubernetes.io/instance': 'jvm-platform'}),
        spec=configured_spec(dict(replicas=2, template=dict(spec=raw['spec'])), 'target', expected),
        status=dict(observedGeneration=after['deployment_generation'], replicas=2, readyReplicas=2,
                    updatedReplicas=2, availableReplicas=2))
    endpoints = dict(items=[dict(endpoints=[dict(targetRef=dict(kind='Pod', uid=p['identity']['uid']),
        conditions=dict(ready=True)) for p in after['pods']])])
    inventory = dict(nodes=dict(items=[dict(metadata=dict(name=name), status=dict(conditions=[dict(type='Ready', status='True')]))
        for name in NODE_NAMES]), jobs=dict(items=[]), writers=dict(items=[]), vpas=dict(items=[]), deployment=deployment,
        replicasets=dict(items=[dict(metadata=dict(uid=rs_uid, ownerReferences=[dict(controller=True,
            kind='Deployment', uid=after['deployment_uid'])]))]),
        service=dict(metadata=dict(name='jvm-platform-target', namespace='jvm-opt', uid='unit-service'),
            spec=dict(selector={'app.kubernetes.io/instance': 'jvm-platform', 'app.kubernetes.io/name': 'jvm-target'})),
        prometheus=dict(metadata=dict(uid='unit-prometheus')), target_endpoints=endpoints,
        prometheus_endpoints=dict(items=[dict(endpoints=[dict(conditions=dict(ready=True))])]))
    evidence = dict(before=before, after=after, kernel=kernels,
        inventory_before=inventory, inventory_after=copy.deepcopy(inventory))
    return evidence, policy, expected


class StudyPreflightTests(unittest.TestCase):
    def verify(self, evidence, policy, expected, maintenance=False):
        return audit(evidence, policy, expected, maintenance=maintenance,
            jar_sha=sha(ROOT / 'src/target-service/target/target-service-0.1.0.jar'),
            image_import=json.loads((ROOT / 'docs/evidence/phase-6-oom-target-import.json').read_bytes()))

    def test_explicit_policy_supports_both_limits_without_functional_domain(self):
        for cpu in (1000, 2000):
            evidence, policy, expected = vector(cpu)
            proof = self.verify(evidence, policy, expected)
            self.assertEqual('PASS', proof['status'])
            self.assertTrue(proof['measurement_eligible'])
            self.assertEqual(cpu, proof['baseline']['cpu_limit_m'])
            self.assertEqual([cpu // 1000] * 2, [p['configuration']['availableProcessors'] for p in proof['pods']])

    def test_archived_live_restarted_cohort_replays_maintenance_and_rejection(self):
        policy = load_configuration(ROOT / 'infra/optimizer/pilot-allocation-1.json')
        for name, maintenance, status in [('phase-7-study-maintenance-preflight-v2.json', True, 'PASS_MAINTENANCE_ONLY'),
                ('phase-7-study-measurement-rejected-restarts.json', False, 'FAIL')]:
            report = json.loads((ROOT / 'docs/evidence' / name).read_bytes())
            self.assertEqual(status, report['status'])
            self.assertEqual(sha(ROOT / 'infra/optimizer/pilot-allocation-1.json'), report['policy_sha256'])
            if maintenance:
                proof = self.verify(report['evidence'], policy, BASE, maintenance=True)
                self.assertFalse(proof['measurement_eligible'])
                self.assertEqual([1, 1], [p['restarts'] for p in proof['pods']])
            else:
                with self.assertRaisesRegex(ValueError, 'Fresh cohort restart/OOM failure'):
                    self.verify(report['evidence'], policy, BASE)

    def test_restarted_cohort_is_maintenance_only_not_measurement_pass(self):
        evidence, policy, expected = vector(restarts=1)
        with self.assertRaises(ValueError):
            self.verify(evidence, policy, expected)
        proof = self.verify(evidence, policy, expected, maintenance=True)
        self.assertEqual('PASS_MAINTENANCE_ONLY', proof['status'])
        self.assertFalse(proof['measurement_eligible'])

    def test_mode_and_baseline_are_explicit(self):
        evidence, policy, expected = vector()
        with self.assertRaises(ValueError):
            self.verify(evidence, policy, BASE, maintenance=1)
        _, other, _ = vector(2000)
        with self.assertRaises(ValueError):
            self.verify(evidence, other, expected)
        self.assertEqual('PASS_MAINTENANCE_ONLY', self.verify(evidence, other, expected, True)['status'])

    def test_sensor_timestamp_advances_but_counter_source_must_stay_fixed(self):
        original, policy, expected = vector()
        pod = original['after']['pods'][0]
        pod['memory_events']['observed_at_epoch_millis'] += 1000
        pod['raw_configuration']['memoryEvents']['observedAtEpochMillis'] += 1000
        self.assertEqual('PASS', self.verify(original, policy, expected)['status'])
        for change in ('clock', 'source', 'max'):
            evidence = copy.deepcopy(original)
            pod = evidence['after']['pods'][0]
            if change == 'clock':
                pod['memory_events']['observed_at_epoch_millis'] -= 2000
                pod['raw_configuration']['memoryEvents']['observedAtEpochMillis'] -= 2000
            elif change == 'source':
                pod['memory_events']['cgroup_path'] = '/different'
                pod['raw_configuration']['memoryEvents']['cgroupPath'] = '/different'
            else:
                pod['memory_events']['max_events'] += 1
                pod['raw_configuration']['memoryEvents']['maxEvents'] += 1
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.verify(evidence, policy, expected)

    def test_kernel_identity_jar_and_oom_corruption_fail_in_both_modes(self):
        original, policy, expected = vector()
        uid = original['after']['pods'][0]['identity']['uid']
        mutations = [lambda e: e['kernel'][uid].update(cpu_max='max 100000'),
            lambda e: e['kernel'][uid].update(cpu_max='100000 0'),
            lambda e: e['kernel'][uid].update(cpu_max='200000 100000'),
            lambda e: e['kernel'][uid].update(memory_max='max'),
            lambda e: e['kernel'][uid].update(jar_sha256='0' * 64),
            lambda e: e['kernel'][uid].update(memory_events='oom 1\noom_kill 0\n'),
            lambda e: e['kernel'].pop(uid),
            lambda e: e['after']['pods'][0]['identity'].update(container_id='unit-replaced'),
            lambda e: e['after']['pods'][0]['raw_pod']['status']['containerStatuses'][0].update(imageID='unit-image'),
            lambda e: e['after'].update(deployment_generation=0)]
        for index, mutate in enumerate(mutations):
            for maintenance in (False, True):
                with self.subTest(index=index, maintenance=maintenance):
                    evidence = copy.deepcopy(original)
                    mutate(evidence)
                    with self.assertRaises(ValueError):
                        self.verify(evidence, policy, expected, maintenance)

    def test_isolation_route_and_owner_changes_fail(self):
        original, policy, expected = vector()
        mutations = [lambda i: i['jobs']['items'].append(dict(status=dict(active=1, conditions=[]))),
            lambda i: i['writers']['items'].append(dict(status=dict(phase='Running'))),
            lambda i: i['vpas']['items'].append(dict(spec=dict(updatePolicy=dict(updateMode='Auto')))),
            lambda i: i['nodes']['items'][0]['status']['conditions'][0].update(status='False'),
            lambda i: i['service']['spec']['selector'].update(unrelated='true'),
            lambda i: i['target_endpoints']['items'][0]['endpoints'].pop(),
            lambda i: i['replicasets']['items'][0]['metadata']['ownerReferences'][0].update(uid='unit-foreign'),
            lambda i: i['deployment']['status'].update(updatedReplicas=1),
            lambda i: i['prometheus']['metadata'].update(uid='unit-replaced')]
        for index, mutate in enumerate(mutations):
            for key in ('inventory_before', 'inventory_after'):
                with self.subTest(index=index, key=key):
                    evidence = copy.deepcopy(original)
                    mutate(evidence[key])
                    with self.assertRaises(ValueError):
                        self.verify(evidence, policy, expected)


if __name__ == '__main__':
    unittest.main()
