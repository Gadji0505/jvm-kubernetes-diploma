"""Real CPU2M records and explicitly damaged copies; no fabricated performance."""
from __future__ import annotations

import json
import shutil
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
from verify_cpu2_prefix import verify
from test_online import scratch_directory

TRACE = ROOT / 'docs/evidence/phase-7-cpu2-pilot'
SNAPSHOT = ROOT / 'docs/evidence/phase-7-cpu2-plan-snapshot.zip'
TERMINAL = ROOT / 'docs/evidence/phase-7-cpu2-pilot-terminal.json'


class Cpu2PrefixAuditTests(unittest.TestCase):
    def test_real_prefix_matches_frozen_workload_and_outcomes(self):
        report = verify(TRACE, SNAPSHOT, TERMINAL)
        self.assertEqual('PASS', report['status'])
        rows = report['trials']
        self.assertEqual([200, 400, 800][:len(rows)], [r['arrival_rps'] for r in rows])
        self.assertTrue(all(r['category'] == 'accepted' for r in rows[:-1]))
        self.assertEqual(len(rows), report['actual_attempts'])
        self.assertTrue(report['independent_prometheus_reductions'])

    def test_changed_workload_header_is_rejected(self):
        with scratch_directory() as directory:
            copied = Path(directory) / 'changed-cpu2'
            shutil.copytree(TRACE, copied)
            path = next((copied / 'requests').glob('trial-1-*.requests.jsonl'))
            header, rest = path.read_bytes().split(b'\n', 1)
            changed = json.loads(header)
            changed['stages'][0]['cpu_iterations'] = 1000000
            path.write_bytes(json.dumps(changed).encode('utf-8') + b'\n' + rest)
            with self.assertRaisesRegex(AssertionError, 'Raw workload header differs'):
                verify(copied, SNAPSHOT, TERMINAL)

    def test_controller_acceptance_cannot_override_independent_slo_label(self):
        with scratch_directory() as directory:
            copied = Path(directory) / 'changed-decision'
            shutil.copytree(TRACE, copied)
            path = copied / 'verification.json'
            audit = json.loads(path.read_bytes())
            audit['trials'][0]['keep_candidate'] = not audit['trials'][0]['keep_candidate']
            path.write_text(json.dumps(audit), encoding='utf-8')
            with self.assertRaisesRegex(AssertionError, 'Independent calibration label disagrees'):
                verify(copied, SNAPSHOT, TERMINAL)

    def test_another_job_cannot_prove_this_campaign_terminal(self):
        with scratch_directory() as directory:
            path = Path(directory) / 'another-job.json'
            job = json.loads(TERMINAL.read_bytes())
            job['metadata']['name'] = 'another-job'
            path.write_text(json.dumps(job), encoding='utf-8')
            with self.assertRaises(AssertionError):
                verify(TRACE, SNAPSHOT, path)


if __name__ == '__main__':
    unittest.main()
