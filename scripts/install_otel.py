"""Render/install the pinned single-gateway OTLP metrics pipeline on the owned cluster."""
from __future__ import annotations

import hashlib
import json
import re
import time

from vpa_environment import ROOT, kubectl, owned_cluster, wait_deployment, yaml

DIRECTORY = ROOT / 'infra/monitoring/otel'
NAME = 'jvm-otel-collector'


def manifest() -> dict:
    image = json.loads((DIRECTORY / 'image.lock.json').read_text(encoding='utf-8'))['image']
    if not re.fullmatch(r'otel/opentelemetry-collector-contrib:\d+\.\d+\.\d+@sha256:[0-9a-f]{64}', image):
        raise ValueError('Collector image must be pinned by digest')
    config = (DIRECTORY / 'collector.yaml').read_text(encoding='utf-8')
    yaml.safe_load(config)
    labels = {'app.kubernetes.io/name': NAME}
    def monitor(name, port, job):
        return {'apiVersion': 'monitoring.coreos.com/v1', 'kind': 'ServiceMonitor',
                'metadata': {'name': name, 'namespace': 'monitoring', 'labels': {'release': 'jvm-monitoring'}},
                'spec': {'selector': {'matchLabels': labels}, 'namespaceSelector': {'matchNames': ['monitoring']},
                         'endpoints': [{'port': port, 'interval': '5s', 'scrapeTimeout': '4s', 'honorTimestamps': True,
                                        'relabelings': [{'targetLabel': 'job', 'replacement': job}]}]}}
    items = [
        {'apiVersion': 'v1', 'kind': 'ConfigMap', 'metadata': {'name': NAME, 'namespace': 'monitoring'},
         'data': {'collector.yaml': config}},
        {'apiVersion': 'apps/v1', 'kind': 'Deployment', 'metadata': {'name': NAME, 'namespace': 'monitoring'},
         'spec': {'replicas': 1, 'strategy': {'type': 'Recreate'}, 'selector': {'matchLabels': labels},
                  'template': {'metadata': {'labels': labels, 'annotations': {'research.jvm-opt/config-sha256': hashlib.sha256(config.encode()).hexdigest()}},
                               'spec': {'automountServiceAccountToken': False,
                                        'securityContext': {'runAsNonRoot': True, 'runAsUser': 10001, 'seccompProfile': {'type': 'RuntimeDefault'}},
                                        'containers': [{'name': 'collector', 'image': image,
                                            'args': ['--config=/etc/otelcol-contrib/collector.yaml'],
                                            'env': [{'name': 'GOMEMLIMIT', 'value': '192MiB'}],
                                            'securityContext': {'allowPrivilegeEscalation': False, 'readOnlyRootFilesystem': True, 'capabilities': {'drop': ['ALL']}},
                                            'resources': {'requests': {'cpu': '50m', 'memory': '64Mi'}, 'limits': {'cpu': '500m', 'memory': '256Mi'}},
                                            'ports': [{'name': key, 'containerPort': port} for key, port in [('otlp-http', 4318), ('metrics', 8889), ('self-metrics', 8888), ('health', 13133)]],
                                            'readinessProbe': {'httpGet': {'path': '/', 'port': 'health'}, 'periodSeconds': 2},
                                            'livenessProbe': {'httpGet': {'path': '/', 'port': 'health'}, 'periodSeconds': 10},
                                            'volumeMounts': [{'name': 'config', 'mountPath': '/etc/otelcol-contrib', 'readOnly': True}]}],
                                        'volumes': [{'name': 'config', 'configMap': {'name': NAME}}]}}}},
        {'apiVersion': 'v1', 'kind': 'Service', 'metadata': {'name': NAME, 'namespace': 'monitoring', 'labels': labels},
         'spec': {'selector': labels, 'ports': [{'name': key, 'port': port, 'targetPort': key} for key, port in [('otlp-http', 4318), ('metrics', 8889), ('self-metrics', 8888)]]}},
        monitor('jvm-otel-data', 'metrics', 'target-otel'), monitor('jvm-otel-self', 'self-metrics', 'otel-collector')]
    return {'apiVersion': 'v1', 'kind': 'List', 'items': items}


def main() -> None:
    owned_cluster()
    objects = manifest()
    (ROOT / 'artifacts/runtime/otel-rendered.json').write_text(json.dumps(objects, indent=2) + '\n', encoding='utf-8')
    kubectl('apply', '--server-side', '--field-manager=jvm-otel-installer', '-f', '-', stdin=json.dumps(objects))
    deployment = wait_deployment(NAME, namespace='monitoring')
    report = {'status': 'PASS', 'scope': 'Collector infrastructure readiness, not evidence of application OTLP delivery',
              'deployment': deployment, 'manifest': objects}
    path = ROOT / f'docs/evidence/phase-5-otel-install-{time.time_ns()}.json'
    path.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    print('PASS pinned Collector Ready; app delivery must be verified separately', flush=True)


if __name__ == '__main__':
    main()
