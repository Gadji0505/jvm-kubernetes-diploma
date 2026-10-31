"""Independent guards and hand-computed partial counter intervals."""
import copy
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from analysis.audit_historical_telemetry import analyze, audit_reference, matrix, observed_increment
from analysis.warmup_statistics import sha
from test_online import scratch_directory

ARCHIVE = ROOT / 'docs/evidence/phase-7-historical-telemetry'


def actual_reference():
    receipt = json.loads((ARCHIVE / 'receipt.json').read_bytes())
    reference = next(r for r in receipt['references'] if r['ordinal'] == 2)
    source = ROOT / 'docs/evidence/phase-7-warmup-v2/02/session/operations.jsonl'
    event = next(json.loads(line)['event'] for line in source.read_bytes().splitlines()
                 if json.loads(line)['event']['kind'] == 'controller_measurement')
    return reference, event


class HistoricalTelemetryAuditTests(unittest.TestCase):
    def test_partial_interval_no_boundary_extrapolation_or_missing_zero(self):
        points = [dict(scrape_at=1., value=10.), dict(scrape_at=6., value=14.), dict(scrape_at=11., value=20.)]
        self.assertEqual(4, observed_increment(points, 0, 10)['delta'])
        self.assertEqual(5, observed_increment(points, 0, 10)['observed_span_s'])
        self.assertIsNone(observed_increment(points, 2, 5)['delta'])
        self.assertIsNone(observed_increment(points, 5, 7)['delta'])
        self.assertEqual(0, observed_increment([dict(scrape_at=1., value=3.), dict(scrape_at=6., value=3.)], 0, 10)['delta'])
        with self.assertRaisesRegex(ValueError, 'Counter reset'):
            observed_increment([dict(scrape_at=1., value=3.), dict(scrape_at=3., value=2.), dict(scrape_at=6., value=4.)], 0, 10)

    def test_lookback_duplicate_scrapes_are_not_independent_points(self):
        points = [dict(scrape_at=1., value=10.), dict(scrape_at=1.0000002, value=10.)]
        self.assertIsNone(observed_increment(points, 0, 10)['delta'])
        points[1]['value'] = 11
        with self.assertRaisesRegex(ValueError, 'same scrape'):
            observed_increment(points, 0, 10)

    def test_matrix_rejects_nan_duplicate_and_off_grid(self):
        template = dict(status='success', data=dict(resultType='matrix', result=[dict(metric={'pod': 'a'}, values=[[100, '1'], [105, '2']])]))
        self.assertEqual(1, len(matrix(template, 100, 110)))
        for samples in ([[100, 'NaN']], [[100, '1'], [100, '1']], [[101, '1']]):
            changed = copy.deepcopy(template)
            changed['data']['result'][0]['values'] = samples
            with self.subTest(samples=samples), self.assertRaises(ValueError):
                matrix(changed, 100, 110)

    def test_actual_cpu_keeps_initial_missing_gc_samples(self):
        reference, event = actual_reference()
        result = audit_reference(reference, ARCHIVE, event)
        gc = [s for s in result['series'] if s['metric'] == 'jvm_gc_pause_seconds_count']
        self.assertTrue(all(s['missing_grid_points'] == 2 for s in gc))
        self.assertTrue(all(s['points'][0]['value'] == 1 for s in gc))
        self.assertEqual(820, result['counter_summaries']['jvm_compilation_time_ms_total']['measure']['observed_delta_sum'])
        self.assertLess(result['maximum_age_s'], 5)

    def test_semantic_corruptions_rejected_even_with_updated_transport_hash(self):
        reference, event = actual_reference()
        for damage in ('stale', 'foreign_uid', 'counter_reset', 'process_restart', 'zero_process', 'noninteger_count', 'missing_grid'):
            with self.subTest(damage=damage), scratch_directory() as directory:
                destination = Path(directory)
                changed_reference = copy.deepcopy(reference)
                for query in changed_reference['queries']:
                    path = destination / query['file']
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes((ARCHIVE / query['file']).read_bytes())
                name = 'jvm_compilation_time_ms_total-age' if damage == 'stale' else 'values'
                query = next(q for q in changed_reference['queries'] if q['name'] == name)
                path = destination / query['file']
                raw = json.loads(path.read_bytes())
                if damage == 'stale':
                    raw['data']['result'][0]['values'][0][1] = '31'
                elif damage == 'foreign_uid':
                    raw['data']['result'][0]['metric']['pod_uid'] = 'foreign-uid'
                elif damage == 'counter_reset':
                    series = next(s for s in raw['data']['result'] if s['metric']['__name__'] == 'jvm_compilation_time_ms_total')
                    series['values'][1][1] = str(float(series['values'][0][1]) - 1)
                elif damage == 'process_restart':
                    series = next(s for s in raw['data']['result'] if s['metric']['__name__'] == 'process_start_time_seconds')
                    series['values'][1][1] = str(float(series['values'][0][1]) + 1)
                elif damage == 'zero_process':
                    series = next(s for s in raw['data']['result'] if s['metric']['__name__'] == 'process_start_time_seconds')
                    series['values'] = [[t, '0'] for t, _ in series['values']]
                elif damage == 'noninteger_count':
                    series = next(s for s in raw['data']['result'] if s['metric']['__name__'] == 'jvm_gc_pause_seconds_count')
                    series['values'][0][1] = '1.5'
                else:
                    raw['data']['result'][0]['values'].pop()
                    query['samples'] -= 1
                path.write_text(json.dumps(raw), encoding='utf-8')
                query['sha256'] = sha(path)
                with self.assertRaises(ValueError):
                    audit_reference(changed_reference, destination, event)

    def test_undeclared_query_and_changed_time_binding_rejected(self):
        reference, event = actual_reference()
        changed = copy.deepcopy(reference)
        changed['queries'][0]['query'] += ' + 1'
        with self.assertRaisesRegex(ValueError, 'selector'):
            audit_reference(changed, ARCHIVE, event)
        changed = copy.deepcopy(reference)
        changed['measure_start'] += 5
        with self.assertRaisesRegex(ValueError, 'time binding'):
            audit_reference(changed, ARCHIVE, event)

    def test_all_ten_actual_runs_and_no_raw_byte_changes(self):
        receipt_before = sha(ARCHIVE / 'receipt.json')
        result = analyze()
        self.assertEqual('PASS', result['status'])
        self.assertEqual(10, len(result['runs']))
        self.assertEqual(receipt_before, sha(ARCHIVE / 'receipt.json'))
        for relative, digest in result['sources_sha256'].items():
            self.assertEqual(digest, sha(ROOT / relative))
        self.assertTrue(all(r['maximum_age_s'] < 5 for r in result['runs']))


if __name__ == '__main__':
    unittest.main()
