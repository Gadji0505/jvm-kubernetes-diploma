"""Actual API refusal fixtures: a sleeping Pod and a suspended Job, without PVC."""
from __future__ import annotations

import json
import subprocess
import sys
import time
import uuid

from export_optimizer_session import ROOT, kubectl
from export_optimizer_stream import remove_owned


def main() -> None:
    image = json.loads((ROOT / 'docs/evidence/phase-7-direct-runner-import.json').read_bytes())['cluster_reference']
    results: list[dict[str, object]] = []
    for kind in ('Pod', 'Job'):
        name = 'stream-guard-' + uuid.uuid4().hex[:12]
        labels = {'app.kubernetes.io/name': 'jvm-optimizer', 'jvm-opt/session': name,
            'research.jvm-opt/purpose': 'transport-guard-fixture'}
        spec = {'restartPolicy': 'Never', 'activeDeadlineSeconds': 120,
            'automountServiceAccountToken': False,
            'securityContext': {'runAsNonRoot': True, 'runAsUser': 10001, 'runAsGroup': 10001,
                'seccompProfile': {'type': 'RuntimeDefault'}},
            'containers': [{'name': 'fixture', 'image': image, 'imagePullPolicy': 'Never',
                'command': ['python', '-c', 'import time;time.sleep(100)'],
                'securityContext': {'readOnlyRootFilesystem': True, 'allowPrivilegeEscalation': False,
                    'capabilities': {'drop': ['ALL']}},
                'resources': {'requests': {'cpu': '10m', 'memory': '16Mi'}, 'limits': {'cpu': '100m', 'memory': '32Mi'}}}]}
        manifest = {'apiVersion': 'v1' if kind == 'Pod' else 'batch/v1', 'kind': kind,
            'metadata': {'name': name, 'namespace': 'jvm-opt', 'labels': labels},
            'spec': spec if kind == 'Pod' else {'suspend': True, 'template': {'metadata': {'labels': labels}, 'spec': spec}}}
        created = json.loads(kubectl('create', '-f', '-', '-o', 'json', body=manifest))
        uid = created['metadata']['uid']
        destination = ROOT / 'artifacts/runtime' / (name + '-must-not-exist')
        try:
            observed = json.loads(kubectl('get', kind.lower(), name, '-o', 'json'))
            assert observed['metadata']['uid'] == uid
            if kind == 'Pod':
                assert observed['status']['phase'] not in ('Succeeded', 'Failed')
            else:
                assert observed['spec']['suspend'] is True
            result = subprocess.run([sys.executable, str(ROOT / 'scripts/export_optimizer_stream.py'),
                '--session', name, '--output', str(destination), '--provenance',
                str(ROOT / 'docs/evidence/phase-7-direct-runner-import.json')], capture_output=True, text=True,
                encoding='utf-8', timeout=45)
            expected = 'Refusing active writer ' + ('pods' if kind == 'Pod' else 'jobs')
            assert result.returncode != 0 and expected in result.stderr and not destination.exists()
            helpers = json.loads(kubectl('get', 'pods', '-l',
                'app.kubernetes.io/name=jvm-optimizer-export,jvm-opt/session=' + name, '-o', 'json'))['items']
            assert not helpers
            results.append({'kind': kind, 'fixture_uid': uid, 'refusal': expected,
                'destination_absent': True, 'no_exporter_created': True, 'pvc_not_mounted': True})
        finally:
            if kind == 'Pod':
                remove_owned(name, uid)
            else:
                kubectl('delete', '--raw', '/apis/batch/v1/namespaces/jvm-opt/jobs/' + name, '-f', '-', body={
                    'apiVersion': 'v1', 'kind': 'DeleteOptions', 'gracePeriodSeconds': 0, 'preconditions': {'uid': uid}})
                deadline = time.monotonic() + 20
                while kubectl('get', 'job', name, '--ignore-not-found', '-o', 'json').strip():
                    if time.monotonic() >= deadline:
                        raise TimeoutError('Guard fixture Job cleanup not observed')
                    time.sleep(.25)
        results[-1]['fixture_removed'] = True
    report = {'status': 'PASS', 'cases': results,
        'scope': 'Actual API transport guards with nonwriter fixtures; no PVC access and no JVM performance data'}
    (ROOT / 'docs/evidence/phase-7-stream-writer-guards.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    print('PASS actual Pod and suspended Job export refusal; no exporter/destination; fixture cleanup confirmed')


if __name__ == '__main__':
    main()
