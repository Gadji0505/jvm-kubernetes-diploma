from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for directory in ('src/optimizer-engine', 'src/load-generator'):
    sys.path.insert(0, str(ROOT / directory))
from jvm_optimizer.configuration import MAX_CONFIG_BYTES, load_configuration, parse_configuration
from jvm_optimizer.runtime import EngineRuntime
from test_online import scratch_directory


class ConfigurationTests(unittest.TestCase):
    def setUp(self):
        self.raw = json.loads((ROOT / 'infra/optimizer/example.json').read_text(encoding='utf-8'))

    def parse(self, raw):
        return parse_configuration(json.dumps(raw).encode('utf-8'))

    def test_example_fills_typed_defaults_and_roundtrips_canonically(self):
        config = load_configuration(ROOT / 'infra/optimizer/example.json')
        self.assertEqual((128, 512), config.controller.baseline.values()[:2])
        self.assertEqual(6, len(config.space.axes))
        self.assertEqual('hybrid', config.online.search.method)
        self.assertEqual(128, config.space.native_reserve_mib)
        self.assertEqual(config, parse_configuration(config.canonical_bytes))
        self.assertEqual(config.canonical_bytes, parse_configuration(config.canonical_bytes).canonical_bytes)

    def test_unknown_duplicate_and_missing_fields_are_rejected(self):
        with self.assertRaises(ValueError):
            self.parse({**self.raw, '__class__': 'arbitrary.module'})
        with self.assertRaises(ValueError):
            parse_configuration(b'{"schema":1,"schema":1}')
        bad = copy.deepcopy(self.raw)
        bad['controller']['unknown_policy'] = 1
        with self.assertRaises(ValueError):
            self.parse(bad)
        bad = copy.deepcopy(self.raw)
        bad['controller']['baseline'].pop('xmx_mib')
        with self.assertRaises(ValueError):
            self.parse(bad)

    def test_no_bool_string_float_or_enum_coercion(self):
        for path, value in ((('schema',), True), (('online', 'seed'), '17'),
            (('controller', 'baseline', 'xms_mib'), 128.0), (('traffic', 'warmup_s'), True),
            (('online', 'search', 'method'), 'eval_python'), (('service', 'allow_loopback_proxy'), 1)):
            with self.subTest(path=path, value=value):
                bad = copy.deepcopy(self.raw)
                target = bad
                for field in path[:-1]:
                    target = target[field]
                target[path[-1]] = value
                with self.assertRaises(ValueError):
                    self.parse(bad)

    def test_nonfinite_oversized_and_nonarray_tuple_inputs_are_rejected(self):
        for content in (b'{"schema":NaN}', b'{"schema":Infinity}', b' ' * (MAX_CONFIG_BYTES + 1), b'[' * 2000 + b']' * 2000):
            with self.assertRaises(ValueError):
                parse_configuration(content)
        bad = copy.deepcopy(self.raw)
        bad['traffic']['warmup_s'] = float('inf')
        with self.assertRaises(ValueError):
            self.parse(bad)
        bad = copy.deepcopy(self.raw)
        bad['space']['axes'] = {'low': 1, 'high': 2, 'step': 1}
        with self.assertRaises(ValueError):
            self.parse(bad)
        bad = copy.deepcopy(self.raw)
        bad['controller']['cooldown_s'] = 10 ** 400
        with self.assertRaises(ValueError):
            self.parse(bad)

    def test_cross_component_protocol_validation_happens_without_a_cluster(self):
        for fault in ('namespace', 'warmup', 'duration', 'baseline', 'credentials', 'https', 'foreign_origin', 'warning_bypass'):
            bad = copy.deepcopy(self.raw)
            if fault == 'namespace':
                bad['service']['namespace'] = 'different'
            elif fault == 'warmup':
                bad['traffic']['warmup_s'] = 1
            elif fault == 'duration':
                bad['traffic']['stages'][0]['duration_s'] = 1
            elif fault == 'baseline':
                bad['controller']['baseline']['cpu_request_m'] = 501
            elif fault == 'credentials':
                bad['prometheus_url'] = 'http://user:password@example.invalid'
            elif fault == 'https':
                bad['service_url'] = bad['service_url'].replace('http:', 'https:')
            elif fault == 'foreign_origin':
                bad['service_url'] = 'http://foreign.invalid:8080'
            else:
                bad['prometheus_options'] = {'reject_warnings': False}
            with self.subTest(fault=fault), self.assertRaises(ValueError):
                self.parse(bad)


class RuntimeIdentityTests(unittest.TestCase):
    def test_startup_identity_is_immutable_and_uses_actual_versions(self):
        import aiohttp
        import numpy
        identity = EngineRuntime.discover()
        self.assertIs(identity, EngineRuntime.discover())
        self.assertEqual(numpy.__version__, identity.numpy)
        self.assertEqual(aiohttp.__version__, identity.aiohttp)
        self.assertRegex(identity.source_sha256, r'^[a-f0-9]{64}$')
        self.assertRegex(identity.dependencies_sha256, r'^[a-f0-9]{64}$')

    def test_installed_distribution_content_is_attested_and_missing_bytes_fail(self):
        from importlib.metadata import Distribution, distribution
        from jvm_optimizer.runtime import distribution_digest
        original = distribution('idna')
        with scratch_directory() as directory:
            root = Path(directory)
            for relative in original.files:
                if relative.is_absolute() or '..' in relative.parts or relative.suffix == '.pyc':
                    continue
                target = root / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(Path(original.locate_file(relative)).read_bytes())
            metadata = next(root.glob('*.dist-info'))
            copied = Distribution.at(metadata)
            before = distribution_digest([copied])
            self.assertEqual(distribution_digest([original]), before)
            payload = root / 'idna/idnadata.py'
            payload.write_bytes(payload.read_bytes() + b'\n# Changed dependency bytes.\n')
            self.assertNotEqual(before, distribution_digest([copied]))
            payload.unlink()
            with self.assertRaises(FileNotFoundError):
                distribution_digest([copied])

    def test_relocated_source_has_same_digest_and_changed_source_does_not(self):
        with scratch_directory() as directory:
            packages = Path(directory) / 'packages'
            for name, source in (('jvm_optimizer', ROOT / 'src/optimizer-engine/jvm_optimizer'),
                                 ('jvm_load', ROOT / 'src/load-generator/jvm_load')):
                shutil.copytree(source, packages / name, ignore=shutil.ignore_patterns('__pycache__'))
            env = dict(os.environ)
            env['PYTHONPATH'] = str(packages) + os.pathsep + str(ROOT / '.tools/python')
            command = [sys.executable, '-c', 'from jvm_optimizer.runtime import EngineRuntime; print(EngineRuntime.discover().source_sha256)']
            first = subprocess.run(command, env=env, cwd=packages, capture_output=True, text=True, encoding='utf-8', check=True).stdout.strip()
            self.assertEqual(EngineRuntime.discover().source_sha256, first)
            source = packages / 'jvm_load/schedule.py'
            source.write_bytes(source.read_bytes() + b'\n# Independent source fingerprint probe.\n')
            second = subprocess.run(command, env=env, cwd=packages, capture_output=True, text=True, encoding='utf-8', check=True).stdout.strip()
            self.assertNotEqual(first, second)
