"""Read-only real kind target/JAR/kernel proof before the online functional run."""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

from smoke_kubernetes_writes import kubectl

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    imported = json.loads((ROOT / 'docs/evidence/phase-6-oom-target-import.json').read_bytes())
    pods = json.loads(kubectl('-n', 'jvm-opt', 'get', 'pods', '-l',
        'app.kubernetes.io/instance=jvm-platform,app.kubernetes.io/name=jvm-target', '-o', 'json'))['items']
    assert len(pods) == 2
    expected = hashlib.sha256((ROOT / 'src/target-service/target/target-service-0.1.0.jar').read_bytes()).hexdigest()
    reports: list[dict[str, object]] = []
    for pod in pods:
        name, node = pod['metadata']['name'], pod['spec']['nodeName']
        status = pod['status']['containerStatuses'][0]
        assert status['ready'] is True and status['restartCount'] == 0
        assert pod['spec']['containers'][0]['image'] == imported['cluster_reference'].removeprefix('docker.io/library/')
        assert status['imageID'] in imported['nodes'][node]['repo_digests']
        sha = kubectl('-n', 'jvm-opt', 'exec', name, '-c', 'target', '--', 'sha256sum', '/app/app.jar').split()[0]
        assert sha == expected
        config = json.loads(kubectl('get', '--raw', f'/api/v1/namespaces/jvm-opt/pods/{name}:8080/proxy/configuration'))
        assert config['initialHeapBytes'] == 128 * 1024**2 and config['maximumHeapBytes'] == 512 * 1024**2
        memory = config['memoryEvents']
        assert memory['available'] is True and memory['scope'] == 'cgroup_v2_local'
        assert memory['oomKills'] == 0
        raw = kubectl('-n', 'jvm-opt', 'exec', name, '-c', 'target', '--', 'cat', memory['eventsFile'])
        counters = dict(line.split() for line in raw.splitlines())
        assert int(counters['oom_kill']) == memory['oomKills'] and int(counters['oom']) == memory['oomEvents']
        reports.append({'pod': name, 'uid': pod['metadata']['uid'], 'node': node, 'image_id': status['imageID'],
            'configuration': config, 'kernel_memory_events': raw, 'jar_sha256': sha, 'restarts': status['restartCount']})
    assert len({r['node'] for r in reports}) == 2
    report = {'status': 'PASS', 'at': time.time(), 'jar_sha256': expected, 'pods': reports,
        'scope': 'Operator read-only target/JAR/kernel sensor baseline; online SA/TLS/traffic/learning verified separately'}
    (ROOT / 'docs/evidence/phase-6-oom-target-live-sensor.json').write_text(
        json.dumps(report, indent=2) + '\n', encoding='utf-8', newline='\n')
    print('PASS both actual target Pods/JAR SHA/kernel counters, new JVM identities and restart0')


if __name__ == '__main__':
    main()
