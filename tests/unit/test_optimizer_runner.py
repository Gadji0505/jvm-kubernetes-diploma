"""Packaging policy and executable Job contract, independent of a live cluster."""
from __future__ import annotations

import hashlib
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))

from render_optimizer_job import render
from jvm_optimizer.configuration import load_configuration
from jvm_optimizer.runtime import DEPENDENCIES


class OptimizerRunnerTests(unittest.TestCase):
    def test_closed_dependency_lock_matches_actual_provenance(self):
        directory = ROOT / 'infra/optimizer'
        provenance = json.loads((directory / 'build-provenance.json').read_bytes())
        lock = (directory / 'requirements-linux-amd64.txt').read_bytes()
        self.assertEqual(provenance['requirements_sha256'], hashlib.sha256(lock).hexdigest())
        lines = lock.decode().splitlines()
        self.assertEqual(len(DEPENDENCIES), len(lines))
        self.assertEqual(set(DEPENDENCIES), {r['name'].replace('-', '_') for r in provenance['wheels']})
        for wheel in provenance['wheels']:
            self.assertIn(f"{wheel['name']}=={wheel['version']} --hash=sha256:{wheel['sha256']}", lines)
        dockerfile = (directory / 'Dockerfile').read_text()
        self.assertIn('FROM ' + provenance['base_image'], dockerfile)
        self.assertIn('--require-hashes', dockerfile)
        self.assertIn('--only-binary=:all:', dockerfile)

    def test_resume_preserves_volume_and_credentials_are_projected_not_embedded(self):
        config = load_configuration(ROOT / 'infra/optimizer/example.json')
        manifest = render(config, image='jvm-opt-optimizer@sha256:' + 'a' * 64,
            job='optimizer-resume-1', session='trial-series-1', mode='resume', trials=3, create_claim=True)
        claim, configmap, job = manifest['items']
        self.assertEqual('PersistentVolumeClaim', claim['kind'])
        self.assertTrue(configmap['immutable'])
        self.assertEqual(json.loads(config.canonical_bytes), json.loads(configmap['data']['run.json']))
        spec = job['spec']['template']['spec']
        self.assertEqual('jvm-optimizer', spec['serviceAccountName'])
        self.assertTrue(spec['automountServiceAccountToken'])
        self.assertEqual('Never', spec['restartPolicy'])
        self.assertEqual(0, job['spec']['backoffLimit'])
        self.assertEqual(['resume', '/config/run.json', '--state-dir', '/data/trial-series-1', '--trials', '3'],
                         spec['containers'][0]['args'])
        self.assertTrue(spec['containers'][0]['securityContext']['readOnlyRootFilesystem'])
        self.assertEqual('jvm-optimizer-state', spec['volumes'][0]['persistentVolumeClaim']['claimName'])

    def test_bad_image_names_and_recovery_traffic_are_rejected_before_rendering(self):
        config = load_configuration(ROOT / 'infra/optimizer/example.json')
        base = dict(image='runner@sha256:' + 'a' * 64, job='optimizer-1', session='series-1', mode='recover')
        for mutation in ({'image': 'runner:latest'}, {'job': '../foreign'}, {'session': 'UPPER'},
                         {'trials': 2}, {'scales': (1.0,)}):
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                render(config, **(base | mutation))
