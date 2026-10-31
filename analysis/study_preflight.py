"""Read-only, explicit-policy readiness proof; maintenance is never measurement PASS.

The operator may use a restarted healthy cohort as an initial maintenance state.
It must replace that cohort and obtain a fresh measurement-mode proof before load.
No target mutation, traffic or optimizer Job is performed by this module.
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import json
import time
import uuid
from dataclasses import asdict
from pathlib import Path
from typing import Any

from analysis.study_initialization import cohort, resources, target_container, verify_container
from analysis.warmup_statistics import ROOT, require, sha
from jvm_optimizer.configuration import DirectRunConfiguration, load_configuration
from jvm_optimizer.domain import Configuration
from jvm_optimizer.kubernetes import KubernetesClient, RuntimeReader
from jvm_optimizer.memory_events import MemoryEvents
from scripts.prepare_direct_functional import verify_completed_intents
from scripts.smoke_kubernetes_writes import kubectl

SELECTOR = 'app.kubernetes.io/instance=jvm-platform,app.kubernetes.io/name=jvm-target'
NODE_NAMES = {'jvm-opt-control-plane', 'jvm-opt-worker', 'jvm-opt-worker2'}


def isolated(inventory: dict[str, Any]) -> None:
    nodes = inventory['nodes']['items']
    require({n['metadata']['name'] for n in nodes} == NODE_NAMES, 'Unexpected cluster nodes')
    require(all(any(c['type'] == 'Ready' and c['status'] == 'True' for c in n['status']['conditions'])
                and not n['metadata'].get('deletionTimestamp') for n in nodes), 'Cluster not Ready')
    require(all(any(c['type'] in ('Complete', 'Failed') and c['status'] == 'True'
                    for c in j.get('status', {}).get('conditions', []))
                and j.get('status', {}).get('active', 0) == 0 for j in inventory['jobs']['items']), 'Active optimizer Job')
    require(all(p['status']['phase'] in ('Succeeded', 'Failed') for p in inventory['writers']['items']), 'Active optimizer Pod')
    require(all(v['spec'].get('updatePolicy', {}).get('updateMode') == 'Off'
                for v in inventory['vpas']['items']), 'VPA not Off')


def audit(evidence: dict[str, Any], policy: DirectRunConfiguration, expected: Configuration,
          *, maintenance: bool, jar_sha: str, image_import: dict[str, Any]) -> dict[str, Any]:
    """Audit raw captures. A result proves this bounded snapshot, not future isolation."""
    policy.execution.space.validate(expected)
    require(type(maintenance) is bool, 'Explicit preflight mode required')
    if not maintenance:
        require(expected == policy.execution.controller.baseline, 'Measurement baseline differs from policy')
    require(policy.execution.workload.namespace == 'jvm-opt'
            and policy.execution.workload.deployment == 'jvm-platform-target'
            and policy.execution.workload.container == 'target'
            and policy.execution.workload.selector == SELECTOR
            and policy.execution.workload.port == 8080, 'Unexpected target reference')
    for inventory in (evidence['inventory_before'], evidence['inventory_after']):
        isolated(inventory)
    before, after = evidence['before'], evidence['after']
    identities = cohort(before, expected, clean=not maintenance)
    require(cohort(after, expected, clean=not maintenance) == identities, 'Cohort changed during kernel capture')
    require(before['completed_at'] <= after['started_at'], 'Reversed collection order')
    require(before['deployment_uid'] == after['deployment_uid']
            and before['deployment_generation'] == after['deployment_generation'], 'Deployment changed during capture')
    require(len(jar_sha) == 64 and all(c in '0123456789abcdef' for c in jar_sha), 'Invalid expected JAR hash')
    summaries: list[dict[str, Any]] = []
    require(set(evidence['kernel']) == {p['identity']['uid'] for p in before['pods']}, 'Kernel cohort differs')
    for old, new in zip(before['pods'], after['pods'], strict=True):
        require(old['identity'] == new['identity'] and old['restarts'] == new['restarts']
                and old['available_processors'] == new['available_processors'], 'Runtime changed during capture')
        old_memory = MemoryEvents.from_dict(old['memory_events'])
        new_memory = MemoryEvents.from_dict(new['memory_events'])
        require(old_memory.delta(new_memory) == 0
                and old_memory.oom_events == new_memory.oom_events
                and old_memory.max_events == new_memory.max_events, 'Memory counters changed during capture')
        raw, jvm = new['raw_pod'], new['raw_configuration']
        require(raw['metadata'].get('namespace') == 'jvm-opt'
                and raw['metadata']['labels'].get('research.jvm-opt/owner') == 'diploma'
                and not raw['metadata'].get('deletionTimestamp'), 'Unowned or terminating Pod')
        require(raw['status']['phase'] == 'Running'
                and any(c['type'] == 'Ready' and c['status'] == 'True' for c in raw['status']['conditions']), 'Pod not Ready')
        require(raw['status']['containerStatuses'][0]['imageID'] in image_import['nodes'][new['node']]['repo_digests'], 'Unpinned image')
        require(jvm['javaVersion'].startswith('21.'), 'Unexpected Java version')
        kernel = evidence['kernel'][new['identity']['uid']]
        require(kernel['jar_sha256'] == jar_sha, 'Running JAR differs')
        cpu = kernel['cpu_max'].split()
        require(len(cpu) == 2 and all(v.isdecimal() for v in cpu), 'Unbounded/invalid CPU quota')
        quota, period = map(int, cpu)
        require(quota > 0 and period > 0 and quota * 1000 == expected.cpu_limit_m * period, 'Kernel CPU quota differs')
        require(kernel['memory_max'].strip().isdecimal()
                and int(kernel['memory_max']) == expected.memory_limit_mib * 1024**2, 'Kernel memory limit differs')
        counters = dict(line.split() for line in kernel['memory_events'].splitlines())
        require(int(counters['oom']) == new['memory_events']['oom_events'] == 0
                and int(counters['oom_kill']) == new['memory_events']['oom_kills'] == 0, 'OOM evidence prevents readiness')
        summaries.append(dict(pod=new['identity']['name'], uid=new['identity']['uid'],
            container_id=new['identity']['container_id'], configuration=jvm, resources=resources(expected),
            cpu_quota=quota, cpu_period=period, memory_max=int(kernel['memory_max']),
            kernel_memory_events=kernel['memory_events'], jar_sha256=jar_sha, restarts=new['restarts']))
    for key in ('inventory_before', 'inventory_after'):
        inventory = evidence[key]
        deployment = inventory['deployment']
        verify_completed_intents(deployment)
        require(deployment['metadata']['uid'] == after['deployment_uid']
                and deployment['metadata']['generation'] == after['deployment_generation']
                and deployment['metadata']['labels']['app.kubernetes.io/instance'] == 'jvm-platform', 'Deployment binding differs')
        spec, status = deployment['spec'], deployment['status']
        require(spec['replicas'] == 2 and status['observedGeneration'] >= after['deployment_generation']
                and all(status.get(k) == 2 for k in ('replicas', 'readyReplicas', 'updatedReplicas', 'availableReplicas')), 'Deployment not converged')
        verify_container(target_container(spec['template']['spec']), expected)
        owned_rs = {rs['metadata']['uid'] for rs in inventory['replicasets']['items']
                    if any(o.get('controller') is True and o.get('kind') == 'Deployment'
                           and o.get('uid') == after['deployment_uid'] for o in rs['metadata']['ownerReferences'])}
        require(bool(owned_rs), 'No owned ReplicaSet')
        for pod in after['pods']:
            owners = [o for o in pod['raw_pod']['metadata']['ownerReferences'] if o.get('controller') is True]
            require(len(owners) == 1 and owners[0].get('kind') == 'ReplicaSet'
                    and owners[0].get('uid') in owned_rs, 'Pod ownership differs')
        service = inventory['service']
        require(service['metadata']['name'] == policy.execution.service.name
                and service['metadata']['namespace'] == 'jvm-opt'
                and service['spec']['selector'] == {key: value for key, value in
                    (part.split('=', 1) for part in SELECTOR.split(','))}, 'Service selection differs')
        ready = {e['targetRef']['uid'] for item in inventory['target_endpoints']['items'] for e in item.get('endpoints', [])
                 if e.get('conditions', {}).get('ready') is True and e.get('targetRef', {}).get('kind') == 'Pod'}
        require(ready == {p['uid'] for p in summaries}, 'Service ready endpoints differ from target cohort')
        require(any(e.get('conditions', {}).get('ready') is True for item in inventory['prometheus_endpoints']['items']
                    for e in item.get('endpoints', [])), 'No Ready Prometheus endpoint')
    require(evidence['inventory_before']['service']['metadata']['uid'] == evidence['inventory_after']['service']['metadata']['uid']
            and evidence['inventory_before']['prometheus']['metadata']['uid'] == evidence['inventory_after']['prometheus']['metadata']['uid'], 'Service replaced during capture')
    return dict(status='PASS_MAINTENANCE_ONLY' if maintenance else 'PASS', measurement_eligible=not maintenance,
        at=after['completed_at'], baseline=expected.to_dict(), deployment_uid=after['deployment_uid'], pods=summaries,
        service_uid=evidence['inventory_after']['service']['metadata']['uid'],
        prometheus_service_uid=evidence['inventory_after']['prometheus']['metadata']['uid'],
        scope='Read-only snapshot consistency; no traffic, mutation, execution seal or future exclusivity proof')


def inventory() -> dict[str, Any]:
    queries = dict(nodes=('get', 'nodes'), jobs=('-n', 'jvm-opt', 'get', 'jobs', '-l', 'app.kubernetes.io/name=jvm-optimizer'),
        writers=('-n', 'jvm-opt', 'get', 'pods', '-l', 'app.kubernetes.io/name=jvm-optimizer'),
        vpas=('-n', 'jvm-opt', 'get', 'vpa'), deployment=('-n', 'jvm-opt', 'get', 'deployment', 'jvm-platform-target'),
        replicasets=('-n', 'jvm-opt', 'get', 'replicasets', '-l', SELECTOR),
        service=('-n', 'jvm-opt', 'get', 'service', 'jvm-platform-target'),
        prometheus=('-n', 'monitoring', 'get', 'service', 'jvm-monitoring-prometheus'),
        target_endpoints=('-n', 'jvm-opt', 'get', 'endpointslice', '-l', 'kubernetes.io/service-name=jvm-platform-target'),
        prometheus_endpoints=('-n', 'monitoring', 'get', 'endpointslice', '-l', 'kubernetes.io/service-name=jvm-monitoring-prometheus'))
    return {key: json.loads(kubectl(*query, '-o', 'json')) for key, query in queries.items()}


async def capture(policy: DirectRunConfiguration, server: str, ca: Path, token: Path) -> dict[str, Any]:
    first_inventory = inventory()
    isolated(first_inventory)
    async with KubernetesClient(server, policy.execution.kubernetes_options, ca_file=ca, token_file=token) as client:
        reader = RuntimeReader(client, policy.execution.workload)
        before = await reader.snapshot()
        kernels: dict[str, Any] = {}
        for pod in before.pods:
            args = ('-n', 'jvm-opt', 'exec', pod.identity.name, '-c', 'target', '--')
            require(pod.memory_events is not None, 'Missing cgroup evidence')
            if pod.memory_events is None:
                raise ValueError('Missing cgroup evidence')
            kernels[pod.identity.uid] = dict(
                cpu_max=kubectl(*args, 'cat', '/sys/fs/cgroup/cpu.max'),
                memory_max=kubectl(*args, 'cat', '/sys/fs/cgroup/memory.max'),
                memory_events=kubectl(*args, 'cat', pod.memory_events.events_file),
                jar_sha256=kubectl(*args, 'sha256sum', '/app/app.jar').split()[0])
        after = await reader.snapshot()
    return dict(inventory_before=first_inventory, before=asdict(before), kernel=kernels,
                after=asdict(after), inventory_after=inventory())


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--policy', required=True, type=Path)
    parser.add_argument('--expected-policy', type=Path, help='Explicit initial baseline policy for maintenance')
    parser.add_argument('--maintenance', action='store_true')
    parser.add_argument('--report', required=True, type=Path)
    args = parser.parse_args()
    require(not args.report.exists() and args.report.resolve().is_relative_to(ROOT), 'New workspace report required')
    require(args.expected_policy is None or args.maintenance, 'Different expected policy only allowed for maintenance')
    policy = load_configuration(args.policy)
    expected_policy = load_configuration(args.expected_policy or args.policy)
    if not isinstance(policy, DirectRunConfiguration) or not isinstance(expected_policy, DirectRunConfiguration):
        raise ValueError('Direct policies required')
    runtime = ROOT / 'artifacts/runtime'
    identity = uuid.uuid4().hex
    ca, token = runtime / (identity + '.crt'), runtime / (identity + '.token')
    report: dict[str, Any] = dict(status='FAIL', started_at=time.time(), maintenance=args.maintenance,
        policy_sha256=sha(args.policy), expected_policy_sha256=sha(args.expected_policy or args.policy))
    try:
        cluster = json.loads(kubectl('config', 'view', '--raw', '--minify', '-o', 'json'))['clusters'][0]['cluster']
        ca.write_bytes(base64.b64decode(cluster['certificate-authority-data'], validate=True))
        token.write_text(kubectl('-n', 'jvm-opt', 'create', 'token', 'jvm-optimizer', '--duration=10m').strip(), encoding='utf-8')
        report['evidence'] = asyncio.run(capture(policy, cluster['server'], ca, token))
        report.update(audit(report['evidence'], policy, expected_policy.execution.controller.baseline,
            maintenance=args.maintenance, jar_sha=sha(ROOT / 'src/target-service/target/target-service-0.1.0.jar'),
            image_import=json.loads((ROOT / 'docs/evidence/phase-6-oom-target-import.json').read_bytes())))
    except BaseException as error:
        report.update(error_type=type(error).__name__, error=str(error))
        raise
    finally:
        ca.unlink(missing_ok=True)
        token.unlink(missing_ok=True)
        report['finished_at'] = time.time()
        with args.report.open('x', encoding='utf-8', newline='\n') as output:
            json.dump(report, output, indent=2, allow_nan=False)
            output.write('\n')
    print(report['status'], 'measurement_eligible=', report['measurement_eligible'])


if __name__ == '__main__':
    main()
