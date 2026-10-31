"""Read-only extraction recipe and byte preservation; no causal/data-quality claim."""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from analysis.capture_historical_telemetry import METRICS, selector
from analysis.warmup_statistics import sha


class HistoricalCaptureTests(unittest.TestCase):
    def test_selector_attributes_both_original_jvms(self):
        query = selector('jvm_compilation_time_ms_total', ['pod-a', 'pod-b'], ['run-a', 'run-b'])
        self.assertIn('pod=~"pod-a|pod-b"', query)
        self.assertIn('jvm_run_id=~"run-a|run-b"', query)
        self.assertIn('namespace="jvm-opt",job="target"', query)
        with self.assertRaises(ValueError):
            selector('jvm_compilation_time_ms_total', ['pod-a'], ['run-a'])

    def test_actual_sixty_archived_responses_keep_source_bytes(self):
        root = ROOT / 'docs/evidence/phase-7-historical-telemetry'
        receipt = json.loads((root / 'receipt.json').read_bytes())
        self.assertEqual('CAPTURED_NOT_YET_AUDITED', receipt['status'])
        self.assertEqual(sha(ROOT / 'analysis/capture_historical_telemetry.py'), receipt['source_sha256'])
        self.assertEqual({(b, w) for b in range(1, 6) for w in ('CPU', 'ALLOCATION')},
                         {(r['block'], r['workload']) for r in receipt['references']})
        total = 0
        for reference in receipt['references']:
            original = ROOT / 'docs/evidence/phase-7-warmup-v2' / f"{reference['ordinal']:02}"
            self.assertEqual(sha(original / 'audit.json'), reference['audit_sha256'])
            self.assertEqual(sha(original / 'session/operations.jsonl'), reference['operations_sha256'])
            self.assertEqual({'values', *(name + '-age' for name in METRICS)}, {q['name'] for q in reference['queries']})
            for query in reference['queries']:
                total += 1
                path = root / query['file']
                self.assertEqual(query['sha256'], sha(path))
                raw = json.loads(path.read_bytes())
                self.assertEqual(0, query['exit_code'])
                self.assertEqual('success', raw['status'])
                self.assertEqual('matrix', raw['data']['resultType'])
                self.assertEqual(query['series'], len(raw['data']['result']))
                self.assertEqual(query['samples'], sum(len(s['values']) for s in raw['data']['result']))
        self.assertEqual(60, total)


if __name__ == '__main__':
    unittest.main()
