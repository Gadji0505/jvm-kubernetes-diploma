"""Local seal metadata checks; no API writes and no fabricated warmup outcomes."""
import copy
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
from execute_warmup import seal_document, validate_seal, digest
from test_online import scratch_directory

BUNDLE = ROOT / 'docs/evidence/phase-7-warmup-prepared-v2.zip'


class WarmupExecutorTests(unittest.TestCase):
    def test_real_bundle_code_runtime_seal_roundtrip(self):
        with scratch_directory() as directory:
            path = Path(directory) / 'unit-seal-metadata.json'
            document = seal_document(BUNDLE)
            path.write_text(json.dumps(document), encoding='utf-8')
            binding = validate_seal(BUNDLE, path)
            self.assertEqual(digest(BUNDLE), binding['archive_sha256'])
            self.assertIn('scripts/execute_warmup.py', document['files_sha256'])
            self.assertIn('scripts/warmup_initialization.py', document['files_sha256'])
            self.assertEqual('1', document['host_runtime']['blas_num_threads'])

    def test_dependency_hash_change_blocks_execution(self):
        with scratch_directory() as directory:
            path = Path(directory) / 'changed-seal.json'
            document = seal_document(BUNDLE)
            document['files_sha256']['scripts/execute_warmup.py'] = '0' * 64
            path.write_text(json.dumps(document), encoding='utf-8')
            with self.assertRaisesRegex(AssertionError, 'Sealed dependency changed'):
                validate_seal(BUNDLE, path)

    def test_missing_dependency_cannot_bypass_hash_checks(self):
        with scratch_directory() as directory:
            path = Path(directory) / 'missing-dependency.json'
            document = seal_document(BUNDLE)
            del document['files_sha256']['scripts/warmup_execution_ledger.py']
            path.write_text(json.dumps(document), encoding='utf-8')
            with self.assertRaisesRegex(AssertionError, 'omits required dependencies'):
                validate_seal(BUNDLE, path)

    def test_changed_host_runtime_is_not_silently_adopted(self):
        with scratch_directory() as directory:
            path = Path(directory) / 'changed-runtime.json'
            document = copy.deepcopy(seal_document(BUNDLE))
            document['host_runtime']['numpy'] = 'another-runtime'
            path.write_text(json.dumps(document), encoding='utf-8')
            with self.assertRaises(AssertionError):
                validate_seal(BUNDLE, path)
