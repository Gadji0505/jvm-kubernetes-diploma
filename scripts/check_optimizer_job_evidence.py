"""Verify saved real runner/check Pod, CRI mapping and runtime fingerprints."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / 'docs/evidence'


def read(name: str) -> object:
    return json.loads((EVIDENCE / name).read_text(encoding='utf-8-sig'))


def main() -> None:
    pod = read('phase-6-runner-job-alias-pod.json')['items'][0]
    volume = read('phase-6-runner-pvc-bound.json')
    original_volume = read('phase-6-runner-pvc.json')
    imports = read('phase-6-runner-import-addressable-provenance.json')
    docker = read('phase-6-runner-image-offline-check.txt')
    actual = read('phase-6-runner-job-alias-check.txt')
    spec, status = pod['spec'], pod['status']
    container, running = spec['containers'][0], status['containerStatuses'][0]
    assert imports['status'] == 'PASS'
    assert len(imports['nodes']) == 3
    assert status['phase'] == 'Succeeded' and running['state']['terminated']['exitCode'] == 0
    assert running['restartCount'] == 0
    assert container['image'] == imports['cluster_reference']
    assert running['imageID'] in imports['nodes'][spec['nodeName']]['repo_digests']
    assert running['user']['linux']['uid'] == running['user']['linux']['gid'] == 10001
    assert spec['securityContext']['seccompProfile']['type'] == 'RuntimeDefault'
    assert container['securityContext']['readOnlyRootFilesystem'] is True
    assert container['securityContext']['allowPrivilegeEscalation'] is False
    assert container['securityContext']['capabilities']['drop'] == ['ALL']
    assert spec['serviceAccountName'] == 'jvm-optimizer' and spec['automountServiceAccountToken'] is True
    projected = [source for v in spec['volumes'] if 'projected' in v for source in v['projected']['sources']]
    assert any('serviceAccountToken' in source for source in projected)
    assert any('configMap' in source and source['configMap']['name'] == 'kube-root-ca.crt' for source in projected)
    assert volume['status']['phase'] == 'Bound'
    assert volume['metadata']['uid'] == original_volume['metadata']['uid']
    assert actual == docker and actual['status'] == 'configuration_valid'
    assert actual['scope'] == 'offline_no_network_no_state'
    assert actual['runtime']['system'] == 'Linux' and actual['runtime']['blas_num_threads'] == '1'
    provenance_hash = hashlib.sha256((ROOT / 'infra/optimizer/build-provenance.json').read_bytes()).hexdigest()
    assert actual['runtime']['build_provenance_sha256'] == provenance_hash
    report = {'status': 'PASS', 'pod_uid': pod['metadata']['uid'], 'pod': pod['metadata']['name'],
              'node': spec['nodeName'], 'pvc_uid': volume['metadata']['uid'],
              'requested_digest': container['image'], 'reported_image_id': running['imageID'],
              'runtime': actual['runtime'],
              'scope': 'Real Linux packaging/config/security/mount proof only; offline check does not exercise API/TLS, HTTP load, telemetry, journal durability or online learning'}
    (EVIDENCE / 'phase-6-runner-job-acceptance.json').write_text(
        json.dumps(report, indent=2, sort_keys=True) + '\n', encoding='utf-8', newline='\n')
    print('PASS actual runner Job identity, UID10001, readonly rootfs, projected credentials, same bound PVC, Docker/runtime equality')


if __name__ == '__main__':
    main()
