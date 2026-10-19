"""Bootstrap CA-signed kubelet TLS on the owned kind nodes; approve only bound CSRs."""
from __future__ import annotations

import base64
import ipaddress
import json
import time

from cryptography import x509
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.x509.oid import NameOID

from vpa_environment import NODES, ROOT, command, kubectl, owned_cluster, yaml


def validate_csr(obj: dict, nodes: dict[str, dict]) -> str:
    spec = obj['spec']
    node = spec['username'].removeprefix('system:node:')
    if node not in nodes or spec['username'] != 'system:node:' + node:
        raise ValueError('CSR requester is outside owned nodes')
    if spec['signerName'] != 'kubernetes.io/kubelet-serving':
        raise ValueError('Unexpected CSR signer')
    if set(spec['groups']) != {'system:nodes', 'system:authenticated'}:
        raise ValueError('Unexpected CSR groups')
    csr = x509.load_pem_x509_csr(base64.b64decode(spec['request'], validate=True))
    key = csr.public_key()
    if not isinstance(key, (rsa.RSAPublicKey, ec.EllipticCurvePublicKey)):
        raise ValueError('Unsupported kubelet serving key algorithm')
    expected_usages = {'digital signature', 'server auth'}
    if isinstance(key, rsa.RSAPublicKey):
        expected_usages.add('key encipherment')
    if set(spec['usages']) != expected_usages:
        raise ValueError('Unexpected CSR usages for its key algorithm')
    expected = x509.Name([x509.NameAttribute(NameOID.ORGANIZATION_NAME, 'system:nodes'),
                          x509.NameAttribute(NameOID.COMMON_NAME, 'system:node:' + node)])
    if not csr.is_signature_valid or csr.subject != expected:
        raise ValueError('CSR subject/signature differs from node identity')
    if len(csr.extensions) != 1:
        raise ValueError('Unexpected CSR extensions')
    san = csr.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    dns = set(san.get_values_for_type(x509.DNSName))
    ips = {str(v) for v in san.get_values_for_type(x509.IPAddress)}
    addresses = nodes[node]['status']['addresses']
    allowed_dns = {node} | {a['address'] for a in addresses if a['type'] in ('Hostname', 'InternalDNS', 'ExternalDNS')}
    allowed_ips = {str(ipaddress.ip_address(a['address'])) for a in addresses if a['type'] in ('InternalIP', 'ExternalIP')}
    if not dns or not ips or not dns <= allowed_dns or not ips <= allowed_ips or len(san) != len(dns) + len(ips):
        raise ValueError('CSR SANs differ from actual own-node addresses')
    return node


def main() -> None:
    owned_cluster()
    report = {'approved': [], 'nodes': list(NODES)}
    configmap = json.loads(kubectl('get', 'configmap', 'kubelet-config', '-n', 'kube-system', '-o', 'json'))
    config = yaml.safe_load(configmap['data']['kubelet'])
    config['serverTLSBootstrap'] = True
    replacement = yaml.safe_dump(config)
    if replacement != configmap['data']['kubelet']:
        patch = [{'op': 'test', 'path': '/metadata/resourceVersion', 'value': configmap['metadata']['resourceVersion']},
                 {'op': 'replace', 'path': '/data/kubelet', 'value': replacement}]
        kubectl('patch', 'configmap', 'kubelet-config', '-n', 'kube-system', '--type=json', '-p', json.dumps(patch))
    for node in NODES:
        raw = command(['docker', 'exec', node, 'cat', '/var/lib/kubelet/config.yaml'])
        actual = yaml.safe_load(raw)
        if actual.get('serverTLSBootstrap') is not True:
            actual['serverTLSBootstrap'] = True
            command(['docker', 'exec', '-i', node, 'sh', '-c', 'cat > /var/lib/kubelet/config.yaml'], yaml.safe_dump(actual))
            command(['docker', 'exec', node, 'systemctl', 'restart', 'kubelet'])
        print(f'{node}: serverTLSBootstrap=true', flush=True)
    deadline = time.monotonic() + 90
    while True:
        nodes = {n['metadata']['name']: n for n in json.loads(kubectl('get', 'nodes', '-o', 'json'))['items']}
        for obj in json.loads(kubectl('get', 'csr', '-o', 'json'))['items']:
            if obj['spec'].get('signerName') != 'kubernetes.io/kubelet-serving' or obj.get('status', {}).get('conditions'):
                continue
            node = validate_csr(obj, nodes)
            # Approve the exact inspected UID/RV via the approval subresource.
            approved = json.loads(json.dumps(obj))
            approved['status'] = {'conditions': [{'type': 'Approved', 'status': 'True', 'reason': 'OwnedKindNode',
                'message': 'Verified node ownership, requester, signed CSR and SANs against current Node addresses'}]}
            kubectl('replace', '--raw', '/apis/certificates.k8s.io/v1/certificatesigningrequests/' + obj['metadata']['name'] + '/approval',
                    '-f', '-', stdin=json.dumps(approved))
            report['approved'].append({'name': obj['metadata']['name'], 'uid': obj['metadata']['uid'], 'node': node})
            print('Approved verified serving CSR for ' + node, flush=True)
        ready = []
        for node in NODES:
            result = command(['docker', 'exec', node, 'sh', '-c',
                'if test -L /var/lib/kubelet/pki/kubelet-server-current.pem; then readlink /var/lib/kubelet/pki/kubelet-server-current.pem; fi'])
            if result.strip():
                ready.append(node)
        if set(ready) == set(NODES):
            break
        if time.monotonic() >= deadline:
            raise TimeoutError('Not all owned nodes installed their signed serving certificate')
        time.sleep(1)
    kubectl('wait', '--for=condition=Ready', 'nodes', '--all', '--timeout=60s', timeout=80)
    (ROOT / f'docs/evidence/phase-5-vpa-kubelet-tls-{time.time_ns()}.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    print('PASS all owned kubelets installed serving certificates; Metrics Server must still prove TLS scraping', flush=True)


if __name__ == '__main__':
    main()
