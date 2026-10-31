"""Numerical/negative checks for postcollection analysis, not simulated research results."""
import json
import math
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from analysis.warmup_statistics import analyze, halves, paired, percentile, summarize
from test_online import scratch_directory


def balanced_rows():
    return [dict(block=b, workload=w, warmup_s=t, p95_ms=10 * b,
                 outcome='accepted', half_abs_relative_difference=.01,
                 half_abs_relative_difference_first_denominator=.01)
            for b in range(1, 6) for w in ('CPU', 'ALLOCATION') for t in (40, 80, 160)]


class WarmupStatisticsTests(unittest.TestCase):
    def test_linear_quantile_includes_high_error_latency(self):
        self.assertAlmostEqual(95, percentile([0, 100]))
        for values in ([], [float('nan')], [-1]):
            with self.assertRaises(ValueError):
                percentile(values)

    def test_split_by_schedule_includes_started_error_and_drop_accounting(self):
        rows = [dict(kind='request', phase='measure', scheduled_at=t, started_at=start,
                     outcome=outcome, latency_ms=latency) for t, start, outcome, latency in
                [(100, 130, 'success', 10), (129.9, 130, 'http_error', 100),
                 (130, 130, 'success', 20), (159, None, 'dropped', None)]]
        metrics = dict(started_at=100, ended_at=160, scheduled=4, started=3,
                       succeeded=2, failed=1, dropped=1, latency_p95_ms=92)
        with scratch_directory() as directory:
            path = Path(directory) / 'raw.jsonl'
            path.write_text('\n'.join(json.dumps(r) for r in rows + [dict(kind='summary', measured=metrics)]), encoding='utf-8')
            split = halves(path, metrics)
            self.assertEqual(2, split[0]['started'])
            self.assertAlmostEqual(95.5, split[0]['p95_ms'])
            self.assertEqual(1, split[1]['dropped'])
            self.assertEqual(.5, split[1]['completion'])
            rows[0]['scheduled_at'] = 160
            path.write_text('\n'.join(json.dumps(r) for r in rows + [dict(kind='summary', measured=metrics)]), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'outside'):
                halves(path, metrics)

    def test_pairing_uses_block_and_retains_slo_rejection(self):
        rows = balanced_rows()
        for row in rows:
            if row['workload'] == 'CPU' and row['warmup_s'] == 40:
                row['p95_ms'] *= 2
                row['outcome'] = 'slo_rejected'
        result = paired(list(reversed(rows)), 'CPU', 40)
        self.assertEqual(5, result['n'])
        self.assertAlmostEqual(2, result['geometric_ratio'])
        self.assertAlmostEqual(2, result['ci95'][0])
        self.assertEqual('slo_rejected', result['pairs'][0]['candidate_outcome'])
        rows = [r for r in rows if not (r['block'] == 1 and r['workload'] == 'CPU' and r['warmup_s'] == 160)]
        self.assertIsNone(paired(rows, 'CPU', 40)['ci95'])

    def test_ci_matches_independent_hand_calculation(self):
        rows = balanced_rows()
        for row in rows:
            if row['workload'] == 'CPU' and row['warmup_s'] == 80:
                row['p95_ms'] *= math.exp(row['block'] - 3)
        ci = paired(rows, 'CPU', 80)['ci95']
        # log differences -2,-1,0,1,2: mean0, sample variance2.5.
        margin = 2.7764451051977987 * math.sqrt(.5)
        self.assertAlmostEqual(math.exp(-margin), ci[0])
        self.assertAlmostEqual(math.exp(margin), ci[1])

    def test_reference_failure_prevents_any_selection(self):
        rows = balanced_rows()
        self.assertEqual(40, summarize(rows)['selected_warmup_s'])
        rows[2]['half_abs_relative_difference'] = .3  # only one run: median remains .01
        self.assertEqual(40, summarize(rows)['selected_warmup_s'])
        for row in rows:
            if row['workload'] == 'CPU' and row['warmup_s'] == 160:
                row['half_abs_relative_difference'] = .051
        self.assertIsNone(summarize(rows)['selected_warmup_s'])

    def test_short_slo_failure_and_duplicate_or_missing_pair_rules(self):
        rows = balanced_rows()
        rows[0]['outcome'] = 'slo_rejected'
        self.assertEqual(80, summarize(rows)['selected_warmup_s'])
        rows[1]['outcome'] = 'slo_rejected'
        self.assertEqual(160, summarize(rows)['selected_warmup_s'])
        with self.assertRaisesRegex(ValueError, 'Duplicate'):
            summarize(rows + [rows[0]])
        rows = [r for r in rows if not (r['block'] == 1 and r['workload'] == 'CPU' and r['warmup_s'] == 160)]
        self.assertIsNone(summarize(rows)['selected_warmup_s'])

    def test_actual_frozen_thirty_runs_are_all_retained(self):
        result = analyze(ROOT)
        self.assertEqual(30, len(result['runs']))
        self.assertEqual(4, sum(r['outcome'] == 'slo_rejected' for r in result['runs']))
        self.assertTrue(all(g['n'] == 5 for g in result['groups']))
        self.assertTrue(all(p['n'] == 5 for p in result['comparisons']))
        self.assertFalse(result['reference_gate_passed'])
        self.assertFalse(result['reference_gate_passed_first_denominator'])
        self.assertTrue(result['denominator_sensitivity_same_reference_decision'])

    def test_denominator_sensitivity_is_not_assumed_identical(self):
        rows = balanced_rows()
        for row in rows:
            if row['warmup_s'] == 160:
                row['half_abs_relative_difference'] = .051
                row['half_abs_relative_difference_first_denominator'] = .049
        result = summarize(rows)
        self.assertFalse(result['denominator_sensitivity_same_reference_decision'])

    def test_changed_wal_is_rejected_before_any_statistics(self):
        integrity = json.loads((ROOT / 'docs/evidence/phase-7-warmup-collection-integrity.json').read_bytes())
        with scratch_directory() as directory:
            root = Path(directory)
            evidence = root / 'docs/evidence'
            (evidence / 'phase-7-warmup-v2').mkdir(parents=True)
            (evidence / 'phase-7-warmup-collection-integrity.json').write_text(json.dumps(integrity), encoding='utf-8')
            (evidence / 'phase-7-warmup-v2/execution.jsonl').write_bytes(b'corrupted\n')
            with self.assertRaisesRegex(ValueError, 'Changed collection source'):
                analyze(root)


if __name__ == '__main__':
    unittest.main()
