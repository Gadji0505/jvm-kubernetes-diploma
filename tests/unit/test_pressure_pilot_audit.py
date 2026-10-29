"""Real pilot checks; corrupt in-memory answers and snapshot copies are negative cases."""
from __future__ import annotations

import copy
import json
import sys
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
from verify_pressure_pilot import verify
from audit_prometheus_window import verify as verify_prometheus
from test_online import scratch_directory

TRACE = ROOT / 'docs/evidence/phase-7-pressure-pilot'
SNAPSHOT = ROOT / 'docs/evidence/phase-7-pressure-plan-snapshot.zip'


def reports():
    return [json.loads(line)['event']['report'] for line in (TRACE / 'operations.jsonl').read_bytes().splitlines()
        if json.loads(line)['event']['kind'] == 'controller_measurement']


class PressurePilotAuditTests(unittest.TestCase):
    def test_actual_frozen_sweep_and_independent_prometheus_arithmetic(self):
        result = verify(TRACE, SNAPSHOT)
        self.assertEqual([50, 100, 200, 400, 800], [r['arrival_rps'] for r in result['trials']])
        self.assertEqual(155000, result['total_arrivals'])
        self.assertTrue(result['fixed_cohort'])
        self.assertTrue(result['independent_prometheus_reductions'])
        self.assertEqual(45247795, result['request_log_bytes'])

    def test_changed_cpu_memory_heap_throttle_answers_break_recorded_reductions(self):
        original = reports()[0]
        for name, increment in (('cpu', 1), ('memory', 1024**2), ('heap', 1024**2), ('throttle', .5)):
            with self.subTest(metric=name):
                report = copy.deepcopy(original)
                results = dict(report['results'])
                series = results[name]['series']
                # Peak reductions need a changed peak; changing a nonpeak
                # sample can legitimately leave the recorded maximum intact.
                index = max(range(len(series[0]['samples'])),
                    key=lambda i: sum(item['samples'][i]['value'] for item in series)) if name in ('memory', 'heap') else 0
                series[0]['samples'][index]['value'] += increment
                with self.assertRaisesRegex(AssertionError, 'Prometheus reduction mismatch'):
                    verify_prometheus(report, 5, .002, 15)

    def test_corrupted_gc_identity_and_missing_samples_are_rejected(self):
        original = reports()[0]
        for case in ('gc', 'identity', 'missing'):
            with self.subTest(case=case):
                report = copy.deepcopy(original)
                results = dict(report['results'])
                if case == 'gc':
                    results['gc_buckets']['series'][0]['samples'][0]['value'] += 1000000
                elif case == 'identity':
                    labels = results['identity']['series'][0]['labels']
                    next(pair for pair in labels if pair[0] == 'pod_uid')[1] = 'wrong-uid'
                else:
                    results['cpu']['series'][0]['samples'].pop()
                with self.assertRaises((ValueError, AssertionError)):
                    verify_prometheus(report, 5, .002, 15)

    def test_altered_frozen_configuration_cannot_explain_pilot(self):
        with scratch_directory() as directory:
            damaged = Path(directory) / 'damaged-plan.zip'
            with zipfile.ZipFile(SNAPSHOT) as source, zipfile.ZipFile(damaged, 'w') as target:
                for name in source.namelist():
                    data = source.read(name)
                    if name == 'pilot-pressure.json':
                        config = json.loads(data)
                        config['strategy']['seed'] += 1
                        data = json.dumps(config).encode('utf-8')
                    target.writestr(name, data)
            with self.assertRaisesRegex(AssertionError, 'Frozen config bytes changed'):
                verify(TRACE, damaged)


if __name__ == '__main__':
    unittest.main()
