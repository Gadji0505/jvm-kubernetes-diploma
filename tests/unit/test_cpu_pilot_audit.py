"""CPU pilot and confirmed zero-GC checks on recorded data, not synthetic JVM output."""
from __future__ import annotations

import copy
import json
import shutil
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
from audit_prometheus_window import verify as verify_prometheus
from verify_pressure_pilot import verify
from test_online import scratch_directory

TRACE = ROOT / 'docs/evidence/phase-7-cpu-pilot'
SNAPSHOT = ROOT / 'docs/evidence/phase-7-cpu-plan-snapshot.zip'


class CpuPilotAuditTests(unittest.TestCase):
    def test_real_cpu_sweep_uses_frozen_workload_and_counts(self):
        result = verify(TRACE, SNAPSHOT, 'cpu')
        self.assertEqual('cpu', result['workload_kind'])
        self.assertEqual([25, 50, 100, 200, 400], [row['arrival_rps'] for row in result['trials']])
        self.assertEqual(77500, result['total_arrivals'])
        self.assertEqual(22850109, result['request_log_bytes'])
        self.assertTrue(result['fixed_cohort'])

    def test_confirmed_zero_gc_is_not_a_missing_counter_default(self):
        event = next(json.loads(line)['event'] for line in (TRACE / 'operations.jsonl').read_bytes().splitlines()
            if json.loads(line)['event']['kind'] == 'controller_measurement')
        report = event['report']
        results = dict(report['results'])
        self.assertNotIn('gc_buckets', results)
        self.assertEqual(2, len(results['gc_count']['series']))
        self.assertTrue(all(s['samples'][0]['value'] == 0 for s in results['gc_count']['series']))
        self.assertEqual(0, verify_prometheus(report, 5, .002, 15)['gc_pause_p99_ms'])
        missing = copy.deepcopy(report)
        missing['results'] = [pair for pair in missing['results'] if pair[0] != 'gc_count']
        with self.assertRaises(KeyError):
            verify_prometheus(missing, 5, .002, 15)

    def test_changed_raw_workload_header_cannot_match_frozen_cpu_policy(self):
        with scratch_directory() as directory:
            cloned = Path(directory) / 'damaged-cpu-header'
            shutil.copytree(TRACE, cloned)
            path = next((cloned / 'requests').glob('trial-1-*.requests.jsonl'))
            header, rest = path.read_bytes().split(b'\n', 1)
            changed = json.loads(header)
            changed['stages'][0]['cpu_iterations'] -= 1
            path.write_bytes(json.dumps(changed).encode('utf-8') + b'\n' + rest)
            with self.assertRaisesRegex(AssertionError, 'Raw workload header differs'):
                verify(cloned, SNAPSHOT, 'cpu')

    def test_previous_mixed_plan_cannot_explain_cpu_campaign(self):
        with self.assertRaisesRegex(AssertionError, 'Frozen policy differs'):
            verify(TRACE, ROOT / 'docs/evidence/phase-7-pressure-plan-snapshot.zip', 'mixed')


if __name__ == '__main__':
    unittest.main()
