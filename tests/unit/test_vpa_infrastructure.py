"""Exercise real upstream rendering and cryptographically signed CSR validation."""
from pathlib import Path
import base64
import copy
import sys
import unittest
from datetime import datetime, timedelta, timezone

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
from vpa_environment import NAMESPACE, deployment_ready, render, upstream
from configure_kubelet_serving_tls import validate_csr, verify_installed_certificate
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
import ipaddress


class VpaInfrastructureTests(unittest.TestCase):
    def serving_certificate(self, *, ip='172.18.0.2', node='jvm-opt-worker', expired=False,
                            ca_leaf=False, client_only=False, foreign_signer=False):
        ca_key = ec.generate_private_key(ec.SECP256R1())
        now = datetime.now(timezone.utc)
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'owned-kind-ca')])
        ca = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(ca_key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(days=1))
            .not_valid_after(now + timedelta(days=30)).add_extension(x509.BasicConstraints(ca=True, path_length=None), True)
            .sign(ca_key, hashes.SHA256()))
        server_key = ec.generate_private_key(ec.SECP256R1())
        signer = ec.generate_private_key(ec.SECP256R1()) if foreign_signer else ca_key
        subject = x509.Name([x509.NameAttribute(NameOID.ORGANIZATION_NAME, 'system:nodes'),
            x509.NameAttribute(NameOID.COMMON_NAME, 'system:node:' + node)])
        cert = (x509.CertificateBuilder().subject_name(subject).issuer_name(name).public_key(server_key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(days=2))
            .not_valid_after(now - timedelta(days=1) if expired else now + timedelta(days=2))
            .add_extension(x509.BasicConstraints(ca=ca_leaf, path_length=None), True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.CLIENT_AUTH if client_only else ExtendedKeyUsageOID.SERVER_AUTH]), False)
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(node), x509.IPAddress(ipaddress.ip_address(ip))]), False)
            .sign(signer, hashes.SHA256()))
        return cert.public_bytes(serialization.Encoding.PEM), ca.public_bytes(serialization.Encoding.PEM)

    def test_installed_certificate_proves_current_ip_and_ca_signature(self):
        cert, ca = self.serving_certificate()
        proof = verify_installed_certificate(cert, 'jvm-opt-worker', self.nodes['jvm-opt-worker']['status']['addresses'], ca)
        self.assertEqual(['172.18.0.2'], proof['ips'])
        self.assertEqual(64, len(proof['fingerprint_sha256']))

    def test_existing_but_stale_expired_foreign_or_client_certificate_is_rejected(self):
        for arguments in ({'ip': '172.18.0.3'}, {'node': 'jvm-opt-worker2'}, {'expired': True},
                          {'ca_leaf': True}, {'client_only': True}, {'foreign_signer': True}):
            with self.subTest(arguments=arguments):
                cert, ca = self.serving_certificate(**arguments)
                with self.assertRaises(ValueError):
                    verify_installed_certificate(cert, 'jvm-opt-worker', self.nodes['jvm-opt-worker']['status']['addresses'], ca)

    def test_ready_requires_observed_generation_and_all_actual_counters(self):
        obj = {'spec': {'replicas': 1}, 'metadata': {'generation': 3}, 'status': {
            'observedGeneration': 3, 'replicas': 1, 'updatedReplicas': 1, 'readyReplicas': 1, 'availableReplicas': 1,
            'conditions': [{'type': 'Progressing', 'status': 'False', 'reason': 'ProgressDeadlineExceeded'}]}}
        self.assertTrue(deployment_ready(obj))
        for field in ('replicas', 'updatedReplicas', 'readyReplicas', 'availableReplicas'):
            missing = copy.deepcopy(obj)
            del missing['status'][field]
            self.assertFalse(deployment_ready(missing))
        obj['status']['observedGeneration'] = 2
        self.assertFalse(deployment_ready(obj))

    def test_upstream_pins_and_verified_render(self):
        lock, _ = upstream()
        deployments = {o['metadata']['name']: o for o in render()['items'] if o['kind'] == 'Deployment'}
        self.assertEqual(set(lock['images']), set(deployments))
        for name, dep in deployments.items():
            self.assertEqual(NAMESPACE, dep['metadata']['namespace'])
            container = dep['spec']['template']['spec']['containers'][0]
            self.assertEqual(lock['images'][name], container['image'])
            self.assertIn('@sha256:', container['image'])
            self.assertEqual('256Mi', container['resources']['limits']['memory'])
        metrics_args = deployments['metrics-server']['spec']['template']['spec']['containers'][0]['args']
        self.assertFalse(any(a.startswith('--kubelet-insecure-tls') for a in metrics_args))
        self.assertIn('--kubelet-certificate-authority=/var/run/secrets/kubernetes.io/serviceaccount/ca.crt', metrics_args)

    def test_namespace_role_references_and_aggregation_binding(self):
        objects = render()['items']
        roles = {o['metadata']['name'] for o in objects if o['kind'] in ('Role', 'ClusterRole')}
        for obj in objects:
            if obj['kind'] in ('RoleBinding', 'ClusterRoleBinding'):
                for subject in obj.get('subjects', []):
                    if subject['kind'] == 'ServiceAccount':
                        self.assertEqual(NAMESPACE, subject['namespace'])
                if obj['metadata']['name'].startswith('jvm-opt-'):
                    self.assertIn(obj['roleRef']['name'], roles)
            if obj['kind'] == 'APIService':
                self.assertEqual(NAMESPACE, obj['spec']['service']['namespace'])
                self.assertIs(False, obj['spec']['insecureSkipTLSVerify'])
        auth_reader = next(o for o in objects if o['kind'] == 'RoleBinding' and o['roleRef']['name'] == 'extension-apiserver-authentication-reader')
        self.assertEqual('kube-system', auth_reader['metadata']['namespace'])

    def request(self, *, ip='172.18.0.2', dns='jvm-opt-worker', cn='system:node:jvm-opt-worker', ecdsa=False):
        key = ec.generate_private_key(ec.SECP256R1()) if ecdsa else rsa.generate_private_key(public_exponent=65537, key_size=2048)
        subject = x509.Name([x509.NameAttribute(NameOID.ORGANIZATION_NAME, 'system:nodes'),
                             x509.NameAttribute(NameOID.COMMON_NAME, cn)])
        request = (x509.CertificateSigningRequestBuilder().subject_name(subject)
                   .add_extension(x509.SubjectAlternativeName([x509.DNSName(dns), x509.IPAddress(ipaddress.ip_address(ip))]), False)
                   .sign(key, hashes.SHA256()))
        return {'spec': {'username': 'system:node:jvm-opt-worker', 'groups': ['system:nodes', 'system:authenticated'],
                         'signerName': 'kubernetes.io/kubelet-serving',
                         'usages': ['digital signature', 'server auth'] + ([] if ecdsa else ['key encipherment']),
                         'request': base64.b64encode(request.public_bytes(serialization.Encoding.PEM)).decode('ascii')}}

    @property
    def nodes(self):
        return {'jvm-opt-worker': {'status': {'addresses': [
            {'type': 'InternalIP', 'address': '172.18.0.2'}, {'type': 'Hostname', 'address': 'jvm-opt-worker'}]}}}

    def test_valid_signed_request_binds_actual_node_addresses(self):
        self.assertEqual('jvm-opt-worker', validate_csr(self.request(), self.nodes))
        self.assertEqual('jvm-opt-worker', validate_csr(self.request(ecdsa=True), self.nodes))

    def test_foreign_subject_or_sans_rejected(self):
        for arguments in ({'cn': 'system:node:foreign'}, {'ip': '10.0.0.1'}, {'dns': 'api.internal'}):
            with self.subTest(arguments=arguments), self.assertRaises(ValueError):
                validate_csr(self.request(**arguments), self.nodes)

    def test_wrong_requester_signer_groups_or_usages_rejected(self):
        original = self.request()
        for field, value in [('username', 'system:node:foreign'), ('signerName', 'kubernetes.io/kube-apiserver-client'),
                             ('groups', ['system:masters']), ('usages', ['client auth'])]:
            obj = copy.deepcopy(original)
            obj['spec'][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                validate_csr(obj, self.nodes)


if __name__ == '__main__':
    unittest.main()
