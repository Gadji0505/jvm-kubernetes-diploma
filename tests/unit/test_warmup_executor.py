"""Local seal metadata checks; no API writes and no fabricated warmup outcomes."""
import copy
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
from execute_warmup import seal_document, validate_seal, digest
from warmup_execution_ledger import ExecutionLedger
from jvm_optimizer.journal import Journal
from test_online import scratch_directory

BUNDLE = ROOT / 'docs/evidence/phase-7-warmup-prepared-v2.zip'


class WarmupExecutorTests(unittest.TestCase):
    def test_actual_first_sealed_run_has_durable_audited_receipts(self):
        directory = ROOT / 'docs/evidence/phase-7-warmup-v2'
        seal_path = ROOT / 'docs/evidence/phase-7-warmup-execution-seal.json'
        seal = json.loads(seal_path.read_bytes())
        binding = {'archive_sha256': seal['archive_sha256'],
            'protocol_sha256': seal['files_sha256']['docs/warmup-repeat-protocol.md'],
            'controller_sha256': seal['files_sha256']['scripts/execute_warmup.py'],
            'runtime_sha256': seal['files_sha256']['docs/evidence/phase-7-direct-runner-image-check.json'],
            'execution_seal_sha256': digest(seal_path)}
        from warmup_schedule import build
        with Journal(directory / 'execution.jsonl') as journal:
            ledger = ExecutionLedger(journal, binding, tuple(r.session for r in build()))
            first = ledger.states[0]
            self.assertEqual('slot_audited', first.phase)
            self.assertTrue(first.safe_to_continue)
            self.assertIsNone(first.fault)
        proof = json.loads((directory / '01/audit.json').read_bytes())
        self.assertEqual(12000, proof['window']['metrics']['succeeded'])
        self.assertGreaterEqual(proof['actual_initialization_lag_s'], 0)
        self.assertLessEqual(proof['actual_initialization_lag_s'], 60)
        terminal = json.loads((directory / '01/job-terminal.json').read_bytes())
        self.assertEqual(first.job_uid, terminal['metadata']['uid'])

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
