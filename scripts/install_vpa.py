"""Install pinned official VPA and Metrics Server only on the owned research cluster."""
from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone
import json
import time

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from vpa_environment import NAMESPACE, NODES, ROOT, command, kubectl, owned_cluster, render, wait_deployment


def certificate_secret(name: str = 'vpa-tls-certs', service: str = 'vpa-webhook') -> dict:
    """Private keys live in memory and the cluster Secret, never in evidence/log files."""
    existing = kubectl('get', 'secret', name, '-n', NAMESPACE, '--ignore-not-found', '-o', 'json')
    hostname = service + '.' + NAMESPACE + '.svc'
    if existing.strip():
        obj = json.loads(existing)
        ca = x509.load_pem_x509_certificate(base64.b64decode(obj['data']['caCert.pem']))
        cert = x509.load_pem_x509_certificate(base64.b64decode(obj['data']['serverCert.pem']))
        cert.verify_directly_issued_by(ca)
        private = serialization.load_pem_private_key(base64.b64decode(obj['data']['serverKey.pem']), password=None)
        if private.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo) != cert.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo):
            raise ValueError('Serving certificate and private key do not match')
        if cert.not_valid_after_utc < datetime.now(timezone.utc) + timedelta(days=7):
            raise ValueError('Existing VPA TLS certificate needs explicit rotation')
        if hostname not in cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value.get_values_for_type(x509.DNSName):
            raise ValueError('Existing VPA TLS SAN differs')
        return obj
    now = datetime.now(timezone.utc)
    ca_key, server_key = (rsa.generate_private_key(public_exponent=65537, key_size=2048) for _ in range(2))
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'jvm-opt-vpa-ca')])
    ca = (x509.CertificateBuilder().subject_name(ca_name).issuer_name(ca_name).public_key(ca_key.public_key())
          .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(minutes=5))
          .not_valid_after(now + timedelta(days=365)).add_extension(x509.BasicConstraints(ca=True, path_length=0), True)
          .sign(ca_key, hashes.SHA256()))
    cert = (x509.CertificateBuilder().subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, hostname)]))
            .issuer_name(ca.subject).public_key(server_key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=5)).not_valid_after(now + timedelta(days=90))
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), True)
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(hostname), x509.DNSName(hostname + '.cluster.local')]), False)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), False).sign(ca_key, hashes.SHA256()))
    data = {'caCert.pem': ca.public_bytes(serialization.Encoding.PEM),
            'serverCert.pem': cert.public_bytes(serialization.Encoding.PEM),
            'serverKey.pem': server_key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                      serialization.NoEncryption())}
    return {'apiVersion': 'v1', 'kind': 'Secret', 'metadata': {'name': name, 'namespace': NAMESPACE},
            'type': 'Opaque', 'data': {name: base64.b64encode(raw).decode('ascii') for name, raw in data.items()}}


def main() -> None:
    owned_cluster()
    manifest = render()
    # Require signed kubelet serving certificates before installing the scraper.
    for name in NODES:
        command(['docker', 'exec', name, 'test', '-L', '/var/lib/kubelet/pki/kubelet-server-current.pem'])
    namespace = manifest['items'][0]
    kubectl('apply', '--server-side', '--field-manager=jvm-vpa-installer', '-f', '-', stdin=json.dumps(namespace))
    secret = certificate_secret()
    if not secret['metadata'].get('uid'):
        kubectl('create', '-f', '-', stdin=json.dumps(secret))
    metrics_secret = certificate_secret('metrics-server-tls', 'metrics-server')
    if not metrics_secret['metadata'].get('uid'):
        kubectl('create', '-f', '-', stdin=json.dumps(metrics_secret))
    for obj in manifest['items']:
        if obj['kind'] == 'APIService':
            obj['spec']['caBundle'] = metrics_secret['data']['caCert.pem']
    print('VPA webhook TLS Secret prepared; no private key written locally', flush=True)
    kubectl('apply', '--server-side', '--field-manager=jvm-vpa-installer', '-f', '-', stdin=json.dumps(manifest), timeout=120)
    for crd in ('verticalpodautoscalers.autoscaling.k8s.io', 'verticalpodautoscalercheckpoints.autoscaling.k8s.io'):
        kubectl('wait', '--for=condition=Established', 'crd/' + crd, '--timeout=60s', timeout=80)
    for component in ('metrics-server', 'vpa-recommender', 'vpa-updater', 'vpa-admission-controller'):
        print('Waiting for ' + component, flush=True)
        wait_deployment(component)
    kubectl('wait', '--for=condition=Available', 'apiservice/v1beta1.metrics.k8s.io', '--timeout=60s', timeout=80)
    nodes = json.loads(kubectl('get', 'nodes', '-o', 'json'))
    deadline = time.monotonic() + 60
    while True:
        metrics = json.loads(kubectl('get', '--raw', '/apis/metrics.k8s.io/v1beta1/nodes'))
        if {n['metadata']['name'] for n in metrics['items']} == {n['metadata']['name'] for n in nodes['items']}:
            break
        if time.monotonic() >= deadline:
            raise RuntimeError('Metrics Server did not scrape all owned kubelets using verified TLS')
        time.sleep(2)
    deployments = json.loads(kubectl('get', 'deployments', '-n', NAMESPACE, '-o', 'json'))
    report = {'status': 'PASS', 'scope': 'VPA infrastructure readiness; no workload recommendation/update efficacy claim',
              'namespace': NAMESPACE, 'node_metrics': metrics, 'deployments': deployments,
              'webhooks': json.loads(kubectl('get', 'mutatingwebhookconfigurations', '-o', 'json'))}
    (ROOT / f'docs/evidence/phase-5-vpa-install-{time.time_ns()}.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    print('PASS VPA components Ready; TLS-verified Metrics Server returns all node metrics', flush=True)


if __name__ == '__main__':
    main()
