"""Verify actual direct runner check artifacts, without changing cluster or exports."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / 'docs/evidence'


def read(name: str):
    return json.loads((EVIDENCE / name).read_text(encoding='utf-8-sig'))


def main() -> None:
    imported = read('phase-7-direct-runner-import.json')
    image = read('phase-7-direct-runner-image-inspect.json')[0]
    old_image = read('phase-7-direct-old-image-preserved.json')[0]
    old_import = read('phase-6-oom-runner-import.json')
    offline = read('phase-7-direct-runner-image-check.json')
    actual = read('phase-7-direct-check-result.json')
    probe = read('phase-7-direct-runner-model-probe.json')
    pods = read('phase-7-direct-check-pods.json')['items']
    job = read('phase-7-direct-check-job.json')
    volume = read('phase-7-direct-check-pvc.json')
    old_volume = read('phase-6-runner-pvc.json')
    assert len(pods) == 1
    pod = pods[0]
    spec, status = pod['spec'], pod['status']
    container, running = spec['containers'][0], status['containerStatuses'][0]
    assert imported['status'] == 'PASS' and imported['local_image'] == 'jvm-opt-optimizer:0.1.0-direct'
    assert set(imported['nodes']) == {'jvm-opt-control-plane', 'jvm-opt-worker', 'jvm-opt-worker2'}
    assert imported['local_descriptor_id'] == image['Id']
    assert old_image['Id'] == old_import['local_descriptor_id'] and old_image['Id'] != image['Id']
    assert job['metadata']['namespace'] == pod['metadata']['namespace'] == 'jvm-opt'
    assert job['metadata']['name'] == 'jvm-optimizer-direct-check-7-0d'
    assert any(owner['uid'] == job['metadata']['uid'] and owner.get('controller') is True
        for owner in pod['metadata']['ownerReferences'])
    assert job['status']['succeeded'] == 1 and not job['status'].get('active', 0)
    assert status['phase'] == 'Succeeded' and running['state']['terminated']['exitCode'] == 0
    assert running['restartCount'] == 0
    assert container['image'] == imported['cluster_reference']
    assert running['imageID'] in imported['nodes'][spec['nodeName']]['repo_digests']
    assert running['user']['linux']['uid'] == running['user']['linux']['gid'] == 10001
    assert container['args'] == ['check', '/config/run.json']
    assert spec['securityContext']['seccompProfile']['type'] == 'RuntimeDefault'
    assert container['securityContext']['readOnlyRootFilesystem'] is True
    assert container['securityContext']['allowPrivilegeEscalation'] is False
    assert container['securityContext']['capabilities']['drop'] == ['ALL']
    assert spec['serviceAccountName'] == 'jvm-optimizer' and spec['automountServiceAccountToken'] is True
    projected = [source for value in spec['volumes'] if 'projected' in value for source in value['projected']['sources']]
    assert any('serviceAccountToken' in source for source in projected)
    assert any('configMap' in source and source['configMap']['name'] == 'kube-root-ca.crt' for source in projected)
    assert volume['status']['phase'] == 'Bound' and volume['metadata']['uid'] == old_volume['metadata']['uid']
    assert actual == offline and actual['status'] == 'configuration_valid'
    assert actual['scope'] == 'offline_no_network_no_state'
    assert probe['status'] == 'PASS' and probe['uid'] == 10001 and probe['root_read_only'] is True
    assert probe['runtime'] == actual['runtime']
    assert {row['method'] for row in probe['strategies']} == {'static', 'random', 'pso', 'bfo', 'hybrid'}
    assert all(row['pending_replay'] and row['explicit_failure_without_measurement'] for row in probe['strategies'])
    runtime = actual['runtime']
    assert runtime['system'] == 'Linux' and runtime['blas_num_threads'] == '1'
    assert runtime['source_sha256'] == read('phase-7-strategy-example-check.json')['runtime']['source_sha256']
    assert runtime['dependencies_sha256'] == read('phase-6-oom-runner-image-check.txt')['runtime']['dependencies_sha256']
    assert runtime['build_provenance_sha256'] == hashlib.sha256((ROOT / 'infra/optimizer/build-provenance.json').read_bytes()).hexdigest()
    report = {'status': 'PASS', 'pod': pod['metadata']['name'], 'pod_uid': pod['metadata']['uid'],
        'job_uid': job['metadata']['uid'], 'node': spec['nodeName'], 'pvc_uid': volume['metadata']['uid'],
        'cluster_reference': imported['cluster_reference'], 'old_image_preserved': old_image['Id'],
        'runtime': runtime, 'methods': [row['method'] for row in probe['strategies']],
        'scope': 'Actual Linux build/3-node CRI/check Job/security/PVC identity and offline journal probe; no physical JVM trial, API/TLS optimization cycle or comparative performance claim'}
    (EVIDENCE / 'phase-7-direct-runner-acceptance.json').write_text(json.dumps(report, indent=2, sort_keys=True) + '\n', encoding='utf-8', newline='\n')
    print('PASS direct Linux image/CRI/check Job/UID10001/readonly/PVC/runtime identity, old image preserved; offline probe5methods')


if __name__ == '__main__':
    main()
