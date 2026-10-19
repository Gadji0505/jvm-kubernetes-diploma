"""Verified offline rendering and own-kind commands for the VPA research baseline."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / '.tools/python'))
import yaml

VPA = ROOT / 'infra/k8s/vpa'
NAMESPACE = 'vpa-system'
NODES = ('jvm-opt-control-plane', 'jvm-opt-worker', 'jvm-opt-worker2')
KUBECTL = ['kubectl', '--request-timeout=20s', '--kubeconfig',
           str(ROOT / 'artifacts/runtime/kubeconfig-kind.yaml'), '--context', 'kind-jvm-opt']


def command(args: list[str], stdin: str | None = None, timeout: float = 60) -> str:
    result = subprocess.run(args, input=stdin, capture_output=True, text=True, encoding='utf-8',
                            timeout=timeout, creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0)
    if result.returncode:
        # Never echo stdin: it may contain TLS private keys.
        raise RuntimeError(f'{args[0]} {args[1:4]} failed ({result.returncode}): {result.stderr[:1500]}')
    return result.stdout


def kubectl(*args: str, stdin: str | None = None, timeout: float = 60) -> str:
    return command(KUBECTL + list(args), stdin, timeout)


def owned_cluster() -> None:
    for node in NODES:
        actual = command(['docker', 'inspect', '--format', '{{index .Config.Labels "io.x-k8s.kind.cluster"}}', node]).strip()
        if actual != 'jvm-opt':
            raise RuntimeError(f'Cannot prove own-kind ownership of {node}')
    observed = json.loads(kubectl('get', 'nodes', '-o', 'json'))
    if {n['metadata']['name'] for n in observed['items']} != set(NODES):
        raise RuntimeError('Unexpected node membership: inspect before cluster mutations')


def deployment_ready(obj: dict) -> bool:
    count = obj['spec']['replicas']
    status = obj.get('status', {})
    return (type(count) is int and count > 0 and status.get('observedGeneration', -1) >= obj['metadata']['generation']
            and all(status.get(k) == count for k in ('replicas', 'updatedReplicas', 'readyReplicas', 'availableReplicas'))
            and status.get('unavailableReplicas', 0) == 0)


def wait_deployment(name: str, timeout_s: float = 180, namespace: str = NAMESPACE) -> dict:
    deadline = time.monotonic() + timeout_s
    while True:
        obj = json.loads(kubectl('get', 'deployment', name, '-n', namespace, '-o', 'json'))
        if deployment_ready(obj):
            return obj
        if time.monotonic() >= deadline:
            raise TimeoutError(f'{name} is not fully available: {obj.get("status")}')
        # Old ProgressDeadlineExceeded conditions may survive a Docker outage;
        # verify actual counters instead of declaring a live recovery terminal.
        time.sleep(2)


def upstream() -> tuple[dict, dict[str, list[dict]]]:
    lock = json.loads((VPA / 'sources.lock.json').read_text(encoding='utf-8'))
    documents = {}
    for entry in lock['sources']:
        data = (VPA / 'upstream' / entry['file']).read_bytes()
        if hashlib.sha256(data).hexdigest() != entry['sha256']:
            raise ValueError(f'Upstream checksum mismatch: {entry["file"]}')
        documents[entry['file']] = [d for d in yaml.safe_load_all(data) if d is not None]
    return lock, documents


def render() -> dict:
    lock, files = upstream()
    objects = [{'apiVersion': 'v1', 'kind': 'Namespace', 'metadata': {'name': NAMESPACE,
                'labels': {'app.kubernetes.io/part-of': 'jvm-opt-research'}}}]
    for name, documents in files.items():
        for obj in documents:
            metadata = obj['metadata']
            if metadata.get('namespace') == 'kube-system':
                metadata['namespace'] = NAMESPACE
            # VPA roles are prefixed to avoid replacing an existing system role.
            if name == 'vpa-rbac.yaml':
                if obj['kind'] in ('Role', 'ClusterRole', 'RoleBinding', 'ClusterRoleBinding'):
                    metadata['name'] = 'jvm-opt-' + metadata['name'].removeprefix('system:')
                if 'roleRef' in obj:
                    obj['roleRef']['name'] = 'jvm-opt-' + obj['roleRef']['name'].removeprefix('system:')
                for subject in obj.get('subjects', []):
                    if subject.get('namespace') == 'kube-system':
                        subject['namespace'] = NAMESPACE
            if name == 'metrics-server.yaml':
                for subject in obj.get('subjects', []):
                    if subject.get('namespace') == 'kube-system':
                        subject['namespace'] = NAMESPACE
                if obj['kind'] == 'APIService':
                    obj['spec']['service']['namespace'] = NAMESPACE
                    obj['spec']['insecureSkipTLSVerify'] = False
                    # Filled from the serving Secret by the installer.
                    obj['spec']['caBundle'] = ''
                # The auth-reader RoleBinding must remain in kube-system: its
                # referenced ConfigMap and Role are owned by the API aggregator.
                if obj['kind'] == 'RoleBinding':
                    metadata['namespace'] = 'kube-system'
            if obj['kind'] == 'Deployment':
                component = metadata['name']
                pod = obj['spec']['template']['spec']
                container = pod['containers'][0]
                container['image'] = lock['images'][component]
                container['resources'] = {'requests': {'cpu': '25m', 'memory': '64Mi'},
                                          'limits': {'cpu': '300m', 'memory': '256Mi'}}
                if component == 'metrics-server':
                    # Kubelet serving certificates are bootstrapped and verified
                    # against the cluster CA, never --kubelet-insecure-tls.
                    container['args'].append('--kubelet-certificate-authority=/var/run/secrets/kubernetes.io/serviceaccount/ca.crt')
                    container['args'] += ['--tls-cert-file=/etc/metrics-tls/serverCert.pem',
                                          '--tls-private-key-file=/etc/metrics-tls/serverKey.pem']
                    container.setdefault('volumeMounts', []).append({'name': 'metrics-tls', 'mountPath': '/etc/metrics-tls', 'readOnly': True})
                    pod.setdefault('volumes', []).append({'name': 'metrics-tls', 'secret': {'secretName': 'metrics-server-tls'}})
                elif component == 'vpa-admission-controller':
                    # The namespace comes from the upstream NAMESPACE fieldRef.
                    container['args'] += ['--webhook-service=vpa-webhook', '--vpa-object-namespace=jvm-opt']
                else:
                    container.setdefault('args', []).append('--vpa-object-namespace=jvm-opt')
            objects.append(obj)
    return {'apiVersion': 'v1', 'kind': 'List', 'items': objects}


if __name__ == '__main__':
    out = ROOT / 'artifacts/runtime/vpa-rendered.json'
    out.write_text(json.dumps(render(), indent=2) + '\n', encoding='utf-8')
    print(f'Verified upstream SHA-256; rendered {out}')
