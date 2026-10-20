"""Export a terminal optimizer session through an owned, tokenless readonly Pod."""
from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import re
import subprocess
import tarfile
import time
import uuid
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
KUBE = ['kubectl', '--request-timeout=15s', '--kubeconfig', str(ROOT / 'artifacts/runtime/kubeconfig-kind.yaml'),
        '--context', 'kind-jvm-opt', '-n', 'jvm-opt']

EXPORT = r'''
import base64,fcntl,gzip,hashlib,io,json,os,tarfile
from contextlib import ExitStack
from pathlib import Path
root=Path('/data')/os.environ['SESSION']
if root.is_symlink() or not root.is_dir(): raise ValueError('Missing real session directory')
buffer=io.BytesIO(); files=[]; total=0
with ExitStack() as locks:
 for name in ('operations.jsonl.lock','model.jsonl.lock','trials.jsonl.lock'):
  path=root/name
  if path.exists():
   handle=locks.enter_context(path.open('rb'))
   fcntl.flock(handle.fileno(),fcntl.LOCK_SH|fcntl.LOCK_NB)
 with gzip.GzipFile(fileobj=buffer,mode='wb',mtime=0) as compressed:
  with tarfile.open(fileobj=compressed,mode='w') as archive:
   for path in sorted(root.rglob('*')):
    if path.is_symlink(): raise ValueError('Symlink in durable session')
    if path.is_dir(): continue
    content=path.read_bytes(); total+=len(content)
    if total>64*1024**2: raise ValueError('Session exceeds 64MiB export budget')
    name=path.relative_to(root).as_posix()
    item=tarfile.TarInfo(name); item.size=len(content); item.mode=0o640
    archive.addfile(item,io.BytesIO(content))
    files.append({'path':name,'bytes':len(content),'sha256':hashlib.sha256(content).hexdigest()})
content=buffer.getvalue()
if len(content)>6*1024**2: raise ValueError('Compressed export exceeds log transport budget')
print(json.dumps({'schema':1,'session':os.environ['SESSION'],'sha256':hashlib.sha256(content).hexdigest(),
 'files':files,'archive_b64':base64.b64encode(content).decode('ascii')}),flush=True)
'''


def kubectl(*args: str, body: object | None = None) -> str:
    result = subprocess.run([*KUBE, *args], input=json.dumps(body) if body is not None else None,
        capture_output=True, text=True, encoding='utf-8', timeout=30)
    if result.returncode:
        raise RuntimeError('Export Kubernetes command failed: ' + result.stderr[-1000:])
    return result.stdout


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--session', required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--provenance', type=Path, default=ROOT / 'docs/evidence/phase-6-oom-runner-import.json')
    args = parser.parse_args()
    if re.fullmatch('[a-z0-9](?:[-a-z0-9]{0,61}[a-z0-9])?', args.session) is None:
        raise ValueError('A DNS-label session name is required')
    output = args.output.resolve()
    if not output.is_relative_to(ROOT) or output.exists():
        raise ValueError('Export destination must be new and inside the workspace')
    imported = json.loads(args.provenance.read_bytes())
    image = imported['cluster_reference']
    if imported['status'] != 'PASS' or re.fullmatch('docker.io/library/jvm-opt-optimizer@sha256:[a-f0-9]{64}', image) is None:
        raise ValueError('An attested immutable optimizer image is required')
    writers = json.loads(kubectl('get', 'pods', '-l', 'app.kubernetes.io/name=jvm-optimizer,jvm-opt/session=' + args.session, '-o', 'json'))['items']
    if any(p['status']['phase'] not in ('Succeeded', 'Failed') for p in writers):
        raise ValueError('Refusing to export an active writer session')
    jobs = json.loads(kubectl('get', 'jobs', '-l', 'app.kubernetes.io/name=jvm-optimizer,jvm-opt/session=' + args.session, '-o', 'json'))['items']
    if any(not any(c.get('type') in ('Complete', 'Failed') and c.get('status') == 'True'
                   for c in job.get('status', {}).get('conditions', [])) for job in jobs):
        raise ValueError('Refusing to export a nonterminal writer Job')
    pvc = json.loads(kubectl('get', 'pvc', 'jvm-optimizer-state', '-o', 'json'))
    assert pvc['status']['phase'] == 'Bound'
    name = 'jvm-optimizer-export-' + uuid.uuid4().hex[:12]
    manifest = {'apiVersion': 'v1', 'kind': 'Pod', 'metadata': {'name': name, 'namespace': 'jvm-opt',
        'labels': {'app.kubernetes.io/name': 'jvm-optimizer-export', 'jvm-opt/session': args.session}},
        'spec': {'restartPolicy': 'Never', 'activeDeadlineSeconds': 90, 'terminationGracePeriodSeconds': 0,
            'automountServiceAccountToken': False, 'nodeSelector': {'kubernetes.io/arch': 'amd64'},
            'securityContext': {'runAsNonRoot': True, 'runAsUser': 10001, 'runAsGroup': 10001,
                                'seccompProfile': {'type': 'RuntimeDefault'}},
            'containers': [{'name': 'export', 'image': image, 'imagePullPolicy': 'Never',
                'command': ['python', '-c', EXPORT], 'env': [{'name': 'SESSION', 'value': args.session}],
                'securityContext': {'readOnlyRootFilesystem': True, 'allowPrivilegeEscalation': False,
                                    'capabilities': {'drop': ['ALL']}},
                'resources': {'requests': {'cpu': '100m', 'memory': '128Mi'}, 'limits': {'cpu': '500m', 'memory': '256Mi'}},
                'volumeMounts': [{'name': 'state', 'mountPath': '/data', 'readOnly': True}]}],
            'volumes': [{'name': 'state', 'persistentVolumeClaim': {'claimName': 'jvm-optimizer-state', 'readOnly': True}}]}}
    created = json.loads(kubectl('create', '-f', '-', '-o', 'json', body=manifest))
    uid = created['metadata']['uid']
    try:
        deadline = time.monotonic() + 60
        while True:
            pod = json.loads(kubectl('get', 'pod', name, '-o', 'json'))
            assert pod['metadata']['uid'] == uid
            if pod['status']['phase'] in ('Succeeded', 'Failed'):
                break
            if time.monotonic() >= deadline:
                raise TimeoutError('Readonly export Pod did not finish; inspect retained events')
            time.sleep(0.25)
        logs = kubectl('logs', name)
        if pod['status']['phase'] != 'Succeeded':
            raise RuntimeError('Readonly export failed: ' + logs[-1000:])
        payload = json.loads(logs)
        assert payload['schema'] == 1 and payload['session'] == args.session
        archive = base64.b64decode(payload['archive_b64'], validate=True)
        assert hashlib.sha256(archive).hexdigest() == payload['sha256']
        expected = {row['path']: row for row in payload['files']}
        assert len(expected) == len(payload['files'])
        output.mkdir(parents=True)
        seen: set[str] = set()
        total = 0
        with tarfile.open(fileobj=io.BytesIO(archive), mode='r:gz') as package:
            for item in package:
                relative = PurePosixPath(item.name)
                if (not item.isfile() or relative.is_absolute() or '..' in relative.parts
                        or str(relative) != item.name or item.name in seen or item.name not in expected):
                    raise ValueError('Invalid exported archive member')
                total += item.size
                if total > 64 * 1024**2:
                    raise ValueError('Archive exceeds byte budget')
                stream = package.extractfile(item)
                assert stream is not None
                data = stream.read()
                row = expected[item.name]
                assert len(data) == row['bytes'] and hashlib.sha256(data).hexdigest() == row['sha256']
                target = output / relative
                assert target.resolve().is_relative_to(output)
                target.parent.mkdir(parents=True, exist_ok=True)
                with target.open('xb') as file:
                    file.write(data)
                seen.add(item.name)
        assert seen == set(expected)
        report = {'status': 'PASS', 'session': args.session, 'files': payload['files'], 'raw_bytes': total,
            'archive_sha256': payload['sha256'], 'exporter_pod_uid': uid, 'pvc_uid': pvc['metadata']['uid'],
            'journal_lock_mode': 'shared_nonblocking_readonly', 'writer_jobs_terminal': True,
            'scope': 'Byte-exact terminal session export; does not validate optimizer measurements or hash-chain semantics'}
    finally:
        current = json.loads(kubectl('get', 'pod', name, '-o', 'json'))
        if current['metadata']['uid'] != uid:
            raise RuntimeError('Exporter ownership changed; refusing deletion')
        kubectl('delete', 'pod', name, '--wait=true', '--timeout=15s')
    report['exporter_removed'] = True
    (output / 'export-manifest.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8', newline='\n')
    print(f'PASS exported {len(seen)} files/{total} bytes; readonly helper Pod removed; PVC retained')


if __name__ == '__main__':
    main()
