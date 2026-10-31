"""Time-bin boundaries, decomposition and actual reference-data checks."""
import copy
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from analysis.warmup_diagnostics import analyze, prometheus_points, request_bins
from test_online import scratch_directory


def measurement():
    path = ROOT / 'docs/evidence/phase-7-warmup-v2/02/session/operations.jsonl'
    events = [json.loads(line)['event'] for line in path.read_bytes().splitlines()]
    return next(e for e in events if e['kind'] == 'controller_measurement')


class WarmupDiagnosticTests(unittest.TestCase):
    def test_scheduled_boundary_error_and_drop_are_preserved(self):
        phases, rows = {}, []
        for phase, start in [('warmup', 100), ('measure', 120)]:
            phases[phase] = dict(started_at=start, offered_end_at=start + 20, scheduled=3, started=2,
                                 succeeded=1, failed=1, dropped=1, p95_ms=191.2)
            for offset, lag, elapsed, outcome in [(9.999, 200, 1, 'success'), (10, 1, 4, 'http_error')]:
                scheduled = start + offset
                rows.append(dict(kind='request', phase=phase, scheduled_at=scheduled,
                                 started_at=scheduled + lag / 1000,
                                 finished_at=scheduled + (lag + elapsed) / 1000,
                                 latency_ms=lag + elapsed, scheduler_lag_ms=lag, outcome=outcome))
            rows.append(dict(kind='request', phase=phase, scheduled_at=start + 19, started_at=None,
                             latency_ms=None, outcome='dropped_concurrency'))
        summary = dict(kind='summary', warmup=phases['warmup'], measured=phases['measure'])
        with scratch_directory() as directory:
            path = Path(directory) / 'raw.jsonl'
            path.write_text('\n'.join(json.dumps(r) for r in rows + [summary]), encoding='utf-8')
            result = request_bins(path, phases)
            self.assertEqual(4, len(result))
            self.assertEqual(201, result[0]['p95_ms'])
            self.assertEqual(1, result[0]['client_elapsed_p95_ms'])
            self.assertEqual(1, result[1]['failed'])
            self.assertEqual(1, result[1]['dropped_concurrency'])
            self.assertEqual(0, result[1]['succeeded'])
            rows[0]['latency_ms'] = 199  # below recorded scheduler lag
            path.write_text('\n'.join(json.dumps(r) for r in rows + [summary]), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'decomposition'):
                request_bins(path, phases)

    def test_missing_raw_summary_fails_closed(self):
        event = measurement()
        with scratch_directory() as directory:
            path = Path(directory) / 'empty.jsonl'
            path.write_text('', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'Missing raw summary'):
                request_bins(path, dict(warmup=event['warmup'], measure=event['load']))

    def test_metric_sum_then_mean_and_unit_conversion(self):
        report = measurement()['report']
        points = prometheus_points(report)
        self.assertEqual(13, len(points))
        self.assertAlmostEqual(report['measurement']['cpu_mean_cores'], sum(p['cpu_cores'] for p in points) / 13)
        self.assertAlmostEqual(report['measurement']['memory_peak_mib'], max(p['memory_mib'] for p in points))
        self.assertAlmostEqual(report['measurement']['heap_peak_mib'], max(p['heap_mib'] for p in points))
        self.assertAlmostEqual(report['measurement']['throttled_fraction'], max(p['max_pod_throttled_periods_fraction'] for p in points))

    def test_duplicate_missing_and_off_grid_metrics_are_rejected(self):
        report = measurement()['report']
        for damage in ('duplicate', 'missing', 'off_grid', 'throttle', 'window'):
            changed = copy.deepcopy(report)
            values = dict(changed['results'])
            if damage == 'duplicate':
                values['cpu']['series'][0]['samples'].append(copy.deepcopy(values['cpu']['series'][0]['samples'][0]))
            elif damage == 'missing':
                values['cpu']['series'].pop()
            elif damage == 'off_grid':
                values['cpu']['series'][0]['samples'][0]['timestamp'] += 1
            elif damage == 'throttle':
                values['throttle']['series'][0]['samples'][0]['value'] = 1.01
            else:
                changed['queries'] = [[name, query.replace('[30s]', '[60s]')] for name, query in changed['queries']]
            with self.subTest(damage=damage), self.assertRaises(ValueError):
                prometheus_points(changed)

    def test_actual_all_reference_runs_and_measurement_counts(self):
        result = analyze()
        self.assertEqual(10, len(result['runs']))
        self.assertEqual(220, sum(len(r['bins']) for r in result['runs']))
        for run in result['runs']:
            bins = [b for b in run['bins'] if b['phase'] == 'measure']
            self.assertEqual(6, len(bins))
            self.assertEqual(24000 if run['workload'] == 'CPU' else 12000, sum(b['succeeded'] for b in bins))
            self.assertEqual(0, sum(b['dropped'] + b['failed'] for b in bins))


if __name__ == '__main__':
    unittest.main()
