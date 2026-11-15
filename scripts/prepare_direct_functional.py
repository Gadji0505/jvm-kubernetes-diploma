"""Capture actual owned target baseline for a NEW direct functional campaign."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for directory in ('.tools/python', 'src/optimizer-engine', 'src/load-generator'):
    sys.path.insert(0, str(ROOT / directory))

from smoke_kubernetes_writes import kubectl
from jvm_optimizer.configuration import parse_configuration
from jvm_optimizer.domain import Configuration
from jvm_optimizer.kubernetes import ContainerResources
from jvm_optimizer.memory_events import MemoryEvents
from jvm_optimizer.actuation import INTENT_ANNOTATION, ROLLOUT_ANNOTATION, ResourceIntent
from jvm_optimizer.rollout import RolloutIntent, spec_hash
from jvm_optimizer.journal import mapping

SELECTOR = 'app.kubernetes.io/instance=jvm-platform,app.kubernetes.io/name=jvm-target'


def verify_completed_intents(deployment: dict[str, object]) -> None:
    metadata = mapping(deployment['metadata'], 'deployment metadata')
    annotations = mapping(metadata.get('annotations', {}), 'deployment annotations')
    spec = mapping(deployment['spec'], 'deployment spec')
    if ROLLOUT_ANNOTATION in annotations:
        rollout = RolloutIntent.decode(annotations[ROLLOUT_ANNOTATION])
        if rollout.state not in ('accepted', 'rolled_back'):
            raise ValueError('Pending rollout intent requires recovery before a new campaign')
        expected = rollout.candidate_spec if rollout.state == 'accepted' else rollout.rollback_spec
        if rollout.deployment_uid != metadata['uid'] or spec_hash(expected) != spec_hash(spec):
            raise ValueError('Completed rollout intent differs from live spec; explicit maintenance is required')
    if INTENT_ANNOTATION in annotations:
        resource = ResourceIntent.decode(annotations[INTENT_ANNOTATION])
        if resource.state not in ('accepted', 'rolled_back'):
            raise ValueError('Pending resource intent requires recovery before a new campaign')
        if resource.deployment_uid != metadata['uid'] or resource.spec_fingerprint != spec_hash(spec):
            raise ValueError('Completed resource intent differs from live spec')


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--method', required=True, choices=('static', 'random', 'pso', 'bfo', 'hybrid'))
    parser.add_argument('--config', type=Path, required=True)
    parser.add_argument('--report', type=Path, required=True)
    parser.add_argument('--template', type=Path, help='Use the traffic and strategy of a direct campaign template')
    args = parser.parse_args()
    if args.config.exists() or args.report.exists():
        raise ValueError('New functional campaign files must not overwrite existing evidence')
    nodes = json.loads(kubectl('get', 'nodes', '-o', 'json'))['items']
    assert {node['metadata']['name'] for node in nodes} == {'jvm-opt-control-plane', 'jvm-opt-worker', 'jvm-opt-worker2'}
    assert all(any(c['type'] == 'Ready' and c['status'] == 'True' for c in node['status']['conditions']) for node in nodes)
    jobs = json.loads(kubectl('-n', 'jvm-opt', 'get', 'jobs', '-l', 'app.kubernetes.io/name=jvm-optimizer', '-o', 'json'))['items']
    assert all(any(c['type'] in ('Complete', 'Failed') and c['status'] == 'True'
        for c in job.get('status', {}).get('conditions', [])) for job in jobs), 'Nonterminal optimizer Job exists'
    writers = json.loads(kubectl('-n', 'jvm-opt', 'get', 'pods', '-l', 'app.kubernetes.io/name=jvm-optimizer', '-o', 'json'))['items']
    assert all(pod['status']['phase'] in ('Succeeded', 'Failed') for pod in writers), 'Nonterminal optimizer Pod exists'
    vpas = json.loads(kubectl('-n', 'jvm-opt', 'get', 'vpa', '-o', 'json'))['items']
    assert all(vpa['spec'].get('updatePolicy', {}).get('updateMode') == 'Off' for vpa in vpas)
    deployment = json.loads(kubectl('-n', 'jvm-opt', 'get', 'deployment', 'jvm-platform-target', '-o', 'json'))
    verify_completed_intents(deployment)
    assert deployment['metadata']['labels']['app.kubernetes.io/instance'] == 'jvm-platform'
    assert deployment['spec']['replicas'] == deployment['status']['readyReplicas'] == 2
    replica_sets = json.loads(kubectl('-n', 'jvm-opt', 'get', 'replicasets', '-l', SELECTOR, '-o', 'json'))['items']
    owned_rs = {rs['metadata']['uid'] for rs in replica_sets if any(o.get('controller') is True
        and o['uid'] == deployment['metadata']['uid'] for o in rs['metadata']['ownerReferences'])}
    pods = json.loads(kubectl('-n', 'jvm-opt', 'get', 'pods', '-l', SELECTOR, '-o', 'json'))['items']
    assert len(pods) == 2
    target_import = json.loads((ROOT / 'docs/evidence/phase-6-oom-target-import.json').read_bytes())
    jar_sha = hashlib.sha256((ROOT / 'src/target-service/target/target-service-0.1.0.jar').read_bytes()).hexdigest()
    observations: list[dict[str, object]] = []
    configurations: list[Configuration] = []
    for pod in pods:
        assert any(o.get('controller') is True and o['uid'] in owned_rs for o in pod['metadata']['ownerReferences'])
        name, node = pod['metadata']['name'], pod['spec']['nodeName']
        container = next(c for c in pod['spec']['containers'] if c['name'] == 'target')
        status = next(c for c in pod['status']['containerStatuses'] if c['name'] == 'target')
        assert status['ready'] is True and status['restartCount'] == 0
        assert status['imageID'] in target_import['nodes'][node]['repo_digests']
        desired, applied = ContainerResources.parse(container['resources']), ContainerResources.parse(status['resources'])
        assert desired == applied
        assert applied.memory_request_bytes % (1024**2) == applied.memory_limit_bytes % (1024**2) == 0
        jvm = json.loads(kubectl('get', '--raw', f'/api/v1/namespaces/jvm-opt/pods/{name}:8080/proxy/configuration'))
        memory_events = MemoryEvents.from_target(jvm['memoryEvents'])
        assert memory_events is not None
        assert jvm['initialHeapBytes'] % (1024**2) == jvm['maximumHeapBytes'] % (1024**2) == 0
        actual = Configuration(jvm['initialHeapBytes'] // 1024**2, jvm['maximumHeapBytes'] // 1024**2,
            applied.cpu_request_m, applied.cpu_limit_m, applied.memory_request_bytes // 1024**2,
            applied.memory_limit_bytes // 1024**2)
        assert kubectl('-n', 'jvm-opt', 'exec', name, '-c', 'target', '--', 'sha256sum', '/app/app.jar').split()[0] == jar_sha
        memory_max = int(kubectl('-n', 'jvm-opt', 'exec', name, '-c', 'target', '--', 'cat', '/sys/fs/cgroup/memory.max'))
        quota, period = map(int, kubectl('-n', 'jvm-opt', 'exec', name, '-c', 'target', '--', 'cat', '/sys/fs/cgroup/cpu.max').split())
        raw = kubectl('-n', 'jvm-opt', 'exec', name, '-c', 'target', '--', 'cat', memory_events.events_file)
        counters = dict(line.split() for line in raw.splitlines())
        assert int(counters['oom_kill']) == jvm['memoryEvents']['oomKills'] == 0
        assert int(counters['oom']) == jvm['memoryEvents']['oomEvents']
        assert memory_max == applied.memory_limit_bytes and quota * 1000 == actual.cpu_limit_m * period
        configurations.append(actual)
        observations.append({'pod': name, 'uid': pod['metadata']['uid'], 'container_id': status['containerID'],
            'configuration': jvm, 'resources': asdict(applied), 'cpu_quota': quota, 'cpu_period': period,
            'memory_max': memory_max, 'kernel_memory_events': raw, 'jar_sha256': jar_sha})
    after = json.loads(kubectl('-n', 'jvm-opt', 'get', 'pods', '-l', SELECTOR, '-o', 'json'))['items']
    assert {(p['metadata']['uid'], p['status']['containerStatuses'][0]['containerID']) for p in after} == {
        (p['uid'], p['container_id']) for p in observations}
    assert configurations[0] == configurations[1]
    service = json.loads(kubectl('-n', 'jvm-opt', 'get', 'service', 'jvm-platform-target', '-o', 'json'))
    prometheus = json.loads(kubectl('-n', 'monitoring', 'get', 'service', 'jvm-monitoring-prometheus', '-o', 'json'))
    endpoints = json.loads(kubectl('-n', 'monitoring', 'get', 'endpointslice', '-l', 'kubernetes.io/service-name=jvm-monitoring-prometheus', '-o', 'json'))
    assert any(endpoint.get('conditions', {}).get('ready', True) for item in endpoints['items'] for endpoint in item['endpoints'])
    if args.template is None:
        execution = json.loads((ROOT / 'infra/optimizer/functional.json').read_bytes())
        strategy = {'method': args.method, 'total_trials': 6, 'population': 2, 'seed': 17}
    else:
        template = json.loads(args.template.read_bytes())
        if template['schema'] != 2 or template['strategy']['method'] != args.method:
            raise ValueError('Template must be a direct campaign with the requested method')
        execution, strategy = template['execution'], template['strategy']
    execution['controller']['baseline'] = configurations[0].to_dict()
    document = parse_configuration(json.dumps({'schema': 2, 'execution': execution, 'strategy': strategy}).encode('utf-8'))
    report = {'status': 'PASS', 'at': time.time(), 'method': args.method, 'physical_budget': strategy['total_trials'],
        'baseline': configurations[0].to_dict(), 'pods': observations, 'deployment_uid': deployment['metadata']['uid'],
        'service_uid': service['metadata']['uid'], 'prometheus_service_uid': prometheus['metadata']['uid'],
        'config_sha256': hashlib.sha256(document.canonical_bytes).hexdigest(),
        'scope': 'Read-only owned target/JVM/kernel/API preflight and new full-window functional config; not a comparison or API authentication/traffic proof'}
    with args.config.open('xb') as output:
        output.write(document.canonical_bytes + b'\n')
    with args.report.open('x', encoding='utf-8', newline='\n') as output:
        json.dump(report, output, indent=2)
        output.write('\n')
    print('PASS actual baseline', configurations[0].to_dict(), '; new', args.method,
          'budget', strategy['total_trials'])


if __name__ == '__main__':
    main()
