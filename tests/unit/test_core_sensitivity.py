import json
import unittest

from research.core_sensitivity import SUMMARY, score, sensitivity


class SensitivityTests(unittest.TestCase):
    def test_equal_weights_recover_paired_medians(self):
        raw = SUMMARY.read_bytes()
        result = sensitivity(raw)
        published = json.loads(raw)["paired_comparisons"]
        for pair in result["comparisons"]:
            if pair["cpu_share"] == .5:
                self.assertAlmostEqual(pair["median_pct"], published[pair["control"]]["median_reduction_pct"], places=5)
        counts = result["passing_windows_out_of_six_by_p95_ms"]
        self.assertEqual(list(counts["200"].values()), [6, 6, 6])
        self.assertEqual(list(counts["5.3"].values()), [2, 3, 1])

    def test_incomplete_block_and_duplicate_receipt_rejected(self):
        data = json.loads(SUMMARY.read_bytes())
        windows = data["campaigns"][0]["windows"]
        windows[1] = windows[0]
        with self.assertRaisesRegex(ValueError, "holdout"):
            sensitivity(json.dumps(data).encode())
        data["campaigns"].pop()
        with self.assertRaisesRegex(ValueError, "blocks"):
            sensitivity(json.dumps(data).encode())

    def test_extreme_weights_and_invalid_weight(self):
        row = {"requests": {"cpu_request_m": 500, "memory_request_mib": 256}}
        self.assertEqual(score(row, 0), .2)
        self.assertEqual(score(row, 1), .4)
        with self.assertRaises(ValueError):
            score(row, 1.1)
