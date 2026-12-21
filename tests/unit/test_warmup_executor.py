"""Local seal metadata checks; no API writes and no fabricated warmup outcomes."""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
from execute_warmup import seal_document, digest
from warmup_execution_ledger import ExecutionLedger
from jvm_optimizer.journal import Journal
from jvm_optimizer.runtime import EngineRuntime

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

    def test_current_engine_cannot_issue_historical_seal(self):
        image = ROOT / "docs/evidence/phase-7-direct-runner-image-check.json"
        expected = json.loads(image.read_bytes())["runtime"]["source_sha256"]
        self.assertNotEqual(EngineRuntime.discover().source_sha256, expected)
        with self.assertRaises(AssertionError):
            seal_document(BUNDLE)
