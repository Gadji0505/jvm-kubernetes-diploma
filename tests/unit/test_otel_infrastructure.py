from pathlib import Path
import json
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))
from install_otel import manifest, DIRECTORY
from vpa_environment import yaml


class OtelInfrastructureTests(unittest.TestCase):
    def test_single_gateway_pinned_image_and_no_api_credentials(self):
        objects = manifest()['items']
        deployment = next(o for o in objects if o['kind'] == 'Deployment')
        self.assertEqual(1, deployment['spec']['replicas'])
        self.assertEqual('Recreate', deployment['spec']['strategy']['type'])
        pod = deployment['spec']['template']['spec']
        self.assertIs(False, pod['automountServiceAccountToken'])
        self.assertEqual(json.loads((DIRECTORY / 'image.lock.json').read_text())['image'], pod['containers'][0]['image'])
        self.assertTrue(pod['containers'][0]['securityContext']['readOnlyRootFilesystem'])

    def test_scrape_jobs_are_separate_and_source_timestamps_retained(self):
        monitors = [o for o in manifest()['items'] if o['kind'] == 'ServiceMonitor']
        self.assertEqual({'target-otel', 'otel-collector'}, {o['spec']['endpoints'][0]['relabelings'][0]['replacement'] for o in monitors})
        for obj in monitors:
            self.assertTrue(obj['spec']['endpoints'][0]['honorTimestamps'])
            self.assertEqual('jvm-monitoring', obj['metadata']['labels']['release'])

    def test_pipeline_preserves_resource_identity_and_bounds_memory_and_payload(self):
        config = yaml.safe_load((DIRECTORY / 'collector.yaml').read_text(encoding='utf-8'))
        self.assertEqual(['memory_limiter', 'batch'], config['service']['pipelines']['metrics']['processors'])
        exporter = config['exporters']['prometheus']
        self.assertEqual('otel', exporter['namespace'])
        self.assertTrue(exporter['send_timestamps'])
        self.assertEqual('20s', exporter['metric_expiration'])
        self.assertIn('k8s.pod.uid', exporter['resource_constant_labels']['included'])
        # jvm_run_id already travels as a data-point attribute: adding a resource
        # constant with the same name would create duplicate Prometheus labels.
        self.assertNotIn('jvm.run.id', exporter['resource_constant_labels']['included'])
        self.assertEqual(4194304, config['receivers']['otlp']['protocols']['http']['max_request_body_size'])
