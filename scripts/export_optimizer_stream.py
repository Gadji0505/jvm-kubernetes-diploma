"""Export a terminal session through binary exec stdout, preserving legacy format."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import time
import uuid
from pathlib import Path
from typing import cast

from export_optimizer_session import KUBE, ROOT, kubectl
from session_archive_stream import receive


def terminal_writers(session: str) -> None:
    selector = 'app.kubernetes.io/name=jvm-optimizer,jvm-opt/session=' + session
    for kind in ('pods', 'jobs'):
        items = json.loads(kubectl('get', kind, '-l', selector, '-o', 'json'))['items']
        for item in items:
            terminal = item['status']['phase'] in ('Succeeded', 'Failed') if kind == 'pods' else any(
                c['type'] in ('Complete', 'Failed') and c['status'] == 'True' for c in item.get('status', {}).get('conditions', []))
            if not terminal:
                raise ValueError('Refusing active writer ' + kind)


def remove_owned(name: str, uid: str) -> None:
    kubectl('delete', '--raw', '/api/v1/namespaces/jvm-opt/pods/' + name, '-f', '-', body={
        'apiVersion': 'v1', 'kind': 'DeleteOptions', 'gracePeriodSeconds': 0, 'preconditions': {'uid': uid}})
    deadline = time.monotonic() + 30
    while True:
        raw = kubectl('get', 'pod', name, '--ignore-not-found', '-o', 'json')
        if not raw.strip():
            return
        if json.loads(raw)['metadata']['uid'] != uid:
            raise RuntimeError('Different exporter UID appeared; refusing further cleanup')
        if time.monotonic() >= deadline:
            raise TimeoutError('Exporter deletion not observed; staging is retained')
        time.sleep(.25)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--session', required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--provenance', type=Path, required=True)
    parser.add_argument('--max-bytes', type=int, default=4 * 1024**3)
    parser.add_argument('--max-files', type=int, default=10000)
    parser.add_argument('--timeout', type=int, default=300)
    args = parser.parse_args()
    if re.fullmatch('[a-z0-9](?:[-a-z0-9]{0,61}[a-z0-9])?', args.session) is None:
        raise ValueError('DNS-label session required')
    if args.max_bytes < 1 or not 4 <= args.max_files <= 10000 or not 30 <= args.timeout <= 3600:
        raise ValueError('Invalid transport limits')
    output = args.output.resolve()
    if output.exists() or not output.is_relative_to(ROOT):
        raise ValueError('Destination must be new and inside workspace')
    imported = json.loads(args.provenance.read_bytes())
    image = imported['cluster_reference']
    if imported['status'] != 'PASS' or re.fullmatch('docker.io/library/jvm-opt-optimizer@sha256:[a-f0-9]{64}', image) is None:
        raise ValueError('Attested pinned optimizer image required')
    terminal_writers(args.session)
    pvc = json.loads(kubectl('get', 'pvc', 'jvm-optimizer-state', '-o', 'json'))
    if pvc['status']['phase'] != 'Bound':
        raise ValueError('State PVC is not Bound')
    token = uuid.uuid4().hex[:12]
    name = 'jvm-optimizer-stream-' + token
    spool = ROOT / 'artifacts/runtime/exports' / token
    spool.mkdir(parents=True)
    archive_path = spool / 'session.tar.gz'
    staging = output.with_name(output.name + '.partial-' + token)
    source = (ROOT / 'scripts/session_archive_stream.py').read_bytes()
    manifest = {'apiVersion': 'v1', 'kind': 'Pod', 'metadata': {'name': name, 'namespace': 'jvm-opt',
        'labels': {'app.kubernetes.io/name': 'jvm-optimizer-export', 'jvm-opt/session': args.session}},
        'spec': {'restartPolicy': 'Never', 'activeDeadlineSeconds': args.timeout + 180,
            'terminationGracePeriodSeconds': 0, 'automountServiceAccountToken': False,
            'nodeSelector': {'kubernetes.io/arch': 'amd64'},
            'securityContext': {'runAsNonRoot': True, 'runAsUser': 10001, 'runAsGroup': 10001,
                'seccompProfile': {'type': 'RuntimeDefault'}},
            'containers': [{'name': 'export', 'image': image, 'imagePullPolicy': 'Never',
                'command': ['python', '-c', 'import time; time.sleep(' + str(args.timeout + 120) + ')'],
                'securityContext': {'readOnlyRootFilesystem': True, 'allowPrivilegeEscalation': False,
                    'capabilities': {'drop': ['ALL']}},
                'resources': {'requests': {'cpu': '100m', 'memory': '128Mi'}, 'limits': {'cpu': '1', 'memory': '256Mi'}},
                'volumeMounts': [{'name': 'state', 'mountPath': '/data', 'readOnly': True}]}],
            'volumes': [{'name': 'state', 'persistentVolumeClaim': {'claimName': 'jvm-optimizer-state', 'readOnly': True}}]}}
    (spool / 'helper-request.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')
    created = json.loads(kubectl('create', '-f', '-', '-o', 'json', body=manifest))
    uid = created['metadata']['uid']
    (spool / 'helper-created.json').write_text(json.dumps(created, indent=2), encoding='utf-8')
    try:
        deadline = time.monotonic() + 60
        while True:
            pod = json.loads(kubectl('get', 'pod', name, '-o', 'json'))
            if pod['metadata']['uid'] != uid:
                raise RuntimeError('Exporter identity changed')
            if pod['status']['phase'] == 'Running' and all(c.get('ready') for c in pod['status'].get('containerStatuses', [])):
                break
            if pod['status']['phase'] in ('Succeeded', 'Failed') or time.monotonic() >= deadline:
                raise RuntimeError('Exporter not Running before deadline; inspect saved helper request')
            time.sleep(.25)
        terminal_writers(args.session)
        command = [*KUBE, '--request-timeout=' + str(args.timeout) + 's', 'exec', '-i', name, '-c', 'export', '--',
            'python', '-c', "import sys;exec(compile(sys.stdin.buffer.read(),'<stream-export>','exec'))",
            '--session', args.session, '--max-bytes', str(args.max_bytes), '--max-files', str(args.max_files)]
        with archive_path.open('xb') as stdout, (spool / 'exec-stderr.txt').open('xb') as stderr:
            result = subprocess.run(command, input=source, stdout=stdout, stderr=stderr, timeout=args.timeout + 5)
        if result.returncode:
            raise RuntimeError('Streaming exec failed; partial archive/stderr retained at ' + str(spool))
        report = receive(archive_path, staging, args.session, args.max_bytes, args.max_files)
        current_pvc = json.loads(kubectl('get', 'pvc', 'jvm-optimizer-state', '-o', 'json'))
        if current_pvc['metadata']['uid'] != pvc['metadata']['uid']:
            raise RuntimeError('PVC identity changed')
        report.update({'exporter_pod_uid': uid, 'pvc_uid': pvc['metadata']['uid'], 'image': image,
            'sender_sha256': hashlib.sha256(source).hexdigest(), 'writer_jobs_terminal': True,
            'journal_lock_mode': 'shared_nonblocking_readonly',
            'scope': 'Byte-exact terminal session export; not verification of measurements or journal semantics'})
    finally:
        remove_owned(name, uid)
    report['exporter_removed'] = True
    with (staging / 'export-manifest.json').open('x', encoding='utf-8') as file:
        json.dump(report, file, indent=2)
        file.write('\n')
    # A failed transport/integrity/cleanup never publishes the destination.
    if output.exists():
        raise FileExistsError('Destination appeared while exporting; staging retained')
    staging.rename(output)
    print('PASS streamed', len(cast(list[object], report['files'])), 'files/', report['raw_bytes'], 'raw bytes;',
        report['archive_bytes'], 'archive bytes; UID-precondition cleanup confirmed; PVC retained')


if __name__ == '__main__':
    main()
