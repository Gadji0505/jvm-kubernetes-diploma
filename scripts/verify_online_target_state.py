"""Read-only check that the final durable trial configuration is actually running."""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from smoke_kubernetes_writes import kubectl
from jvm_optimizer.domain import Configuration
from jvm_optimizer.journal import Journal
from jvm_optimizer.kubernetes import ContainerResources


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    args = parser.parse_args()
    with Journal(args.directory / 'operations.jsonl') as journal:
        final = [event for event in journal.events if event.get('kind') == 'controller_trial_finalized'][-1]
    expected = Configuration.from_dict(final['actual'])
    selected = ('-n', 'jvm-opt', 'get', 'pods', '-l',
                'app.kubernetes.io/instance=jvm-platform,app.kubernetes.io/name=jvm-target', '-o', 'json')
    pods = json.loads(kubectl(*selected))['items']
    assert len(pods) == len(final['after']['pods'])
    observed: list[dict[str, object]] = []
    for pod in pods:
        name = pod['metadata']['name']
        status = pod['status']['containerStatuses'][0]
        assert status['ready'] is True
        desired = ContainerResources.parse(pod['spec']['containers'][0]['resources'])
        applied = ContainerResources.parse(status['resources'])
        assert desired == applied
        assert (applied.cpu_request_m, applied.cpu_limit_m, applied.memory_request_bytes, applied.memory_limit_bytes) == (
            expected.cpu_request_m, expected.cpu_limit_m, expected.memory_request_mib * 1024**2, expected.memory_limit_mib * 1024**2)
        config = json.loads(kubectl('get', '--raw', f'/api/v1/namespaces/jvm-opt/pods/{name}:8080/proxy/configuration'))
        assert (config['initialHeapBytes'], config['maximumHeapBytes']) == (expected.xms_mib * 1024**2, expected.xmx_mib * 1024**2)
        assert config['memoryEvents']['available'] is True
        memory_max = int(kubectl('-n', 'jvm-opt', 'exec', name, '-c', 'target', '--', 'cat', '/sys/fs/cgroup/memory.max'))
        quota, period = map(int, kubectl('-n', 'jvm-opt', 'exec', name, '-c', 'target', '--', 'cat', '/sys/fs/cgroup/cpu.max').split())
        assert memory_max == applied.memory_limit_bytes and quota * 1000 == expected.cpu_limit_m * period
        observed.append({'pod': name, 'uid': pod['metadata']['uid'], 'container_id': status['containerID'],
            'restarts': status['restartCount'], 'configuration': config, 'memory_max': memory_max,
            'cpu_quota': quota, 'cpu_period': period})
    after = json.loads(kubectl(*selected))['items']
    assert {(p['metadata']['uid'], p['status']['containerStatuses'][0]['containerID']) for p in after} == {
        (p['uid'], p['container_id']) for p in observed}
    report = {'status': 'PASS', 'at': time.time(), 'expected': expected.to_dict(), 'pods': observed,
              'scope': 'Actual Pod spec/status, JVM heap, kernel CPU/memory limit match final durable trial; bracketed read-only proof'}
    (args.directory / 'actual-target.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8', newline='\n')
    print('PASS final durable configuration equals both actual Pod resources/JVM heap/kernel limits')


if __name__ == '__main__':
    main()
