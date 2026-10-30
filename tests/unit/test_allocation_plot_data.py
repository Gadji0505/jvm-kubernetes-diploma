"""Publication data binding on actual records and explicitly damaged copies."""
import csv
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
from allocation_plot_data import load
from test_online import scratch_directory

SUMMARY = ROOT / 'docs/evidence/phase-7-allocation-summary.json'
CSV = ROOT / 'outputs/allocation-analysis/allocation-calibration.csv'


class AllocationPlotDataTests(unittest.TestCase):
    def test_actual_three_records_bind_to_raw_and_csv(self):
        result = load(ROOT, SUMMARY, CSV)
        self.assertEqual([1, 4, 16], result['allocation_mib'])
        self.assertEqual(3, len(result['gc_events_increase']))
        self.assertGreater(result['gc_events_increase'][2], result['gc_events_increase'][0])

    def test_csv_numerical_change_cannot_appear_in_figure(self):
        with scratch_directory() as directory:
            path = Path(directory) / 'changed.csv'
            with CSV.open(encoding='utf-8', newline='') as file:
                rows = list(csv.reader(file))
            rows[1][8] = '0'
            with path.open('w', encoding='utf-8', newline='') as file:
                csv.writer(file).writerows(rows)
            with self.assertRaisesRegex(AssertionError, 'CSV numerical source differs'):
                load(ROOT, SUMMARY, path)

    def test_summary_cannot_override_raw_measurement(self):
        with scratch_directory() as directory:
            path = Path(directory) / 'changed.json'
            content = json.loads(SUMMARY.read_bytes())
            content['trials'][0]['metrics']['latency_p95_ms'] = 0
            path.write_text(json.dumps(content), encoding='utf-8')
            with self.assertRaises(AssertionError):
                load(ROOT, path, CSV)

    def test_hash_mismatch_blocks_publication(self):
        with scratch_directory() as directory:
            path = Path(directory) / 'changed-hash.json'
            content = json.loads(SUMMARY.read_bytes())
            key = next(iter(content['inputs_sha256']))
            content['inputs_sha256'][key] = '0' * 64
            path.write_text(json.dumps(content), encoding='utf-8')
            with self.assertRaisesRegex(AssertionError, 'Input source hash differs'):
                load(ROOT, path, CSV)
