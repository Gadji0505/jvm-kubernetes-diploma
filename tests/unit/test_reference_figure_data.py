"""Verify exported curves retain independent audit endpoints and source values."""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from analysis.plot_reference_diagnostics import figure_data


class ReferenceFigureDataTests(unittest.TestCase):
    def test_all_ten_curves_and_independently_audited_endpoints(self):
        data = figure_data()
        audit = json.loads((ROOT / 'outputs/historical-telemetry-audit/audit.json').read_bytes())
        expected = {r['ordinal']: r for r in audit['runs']}
        self.assertEqual(10, len(data['runs']))
        for run in data['runs']:
            self.assertEqual(6, len(run['http_p95_ms']))
            self.assertEqual([5, 15, 25, 35, 45, 55], run['http_x'])
            self.assertEqual(13, len(run['throttle_fraction']))
            self.assertTrue(all(0 <= p <= 1 for p in run['throttle_fraction']))
            self.assertTrue(all(0 < t <= 60 for t in run['compilation_x']))
            self.assertAlmostEqual(expected[run['ordinal']]['counter_summaries']['jvm_compilation_time_ms_total']['measure']['observed_delta_sum'],
                                   run['compilation_delta_ms'][-1])


if __name__ == '__main__':
    unittest.main()
