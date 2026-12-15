import json
from datetime import datetime
from pathlib import Path
import unittest

from research.check_live_targets import verify


class LiveTargetsTests(unittest.TestCase):
    def setUp(self):
        path = Path(__file__).resolve().parents[2] / "docs/evidence/2026-12-15-live-targets.json"
        self.data = json.loads(path.read_bytes())
        self.now = datetime.fromisoformat(self.data["at"]).timestamp()
        self.samples = self.data["samples"]
        self.pods = self.data["targets"]

    def test_real_post_restart_series(self):
        self.assertEqual(len(self.pods), 2)
        self.assertEqual(verify(self.pods, self.samples, self.now), self.data["max_age_seconds"])

    def test_old_jvm_or_replaced_pod(self):
        for key in ("pod_uid", "jvm_run_id"):
            labels = self.samples[0]["metric"]
            original = labels[key]
            labels[key] = "foreign"
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "Foreign"):
                verify(self.pods, self.samples, self.now)
            labels[key] = original

    def test_partial_coverage(self):
        one = next(iter(self.pods))
        with self.assertRaisesRegex(ValueError, "Missing"):
            verify(self.pods, [s for s in self.samples if s["metric"]["pod"] == one], self.now)

    def test_age_check_applies_to_every_sample(self):
        for value in (self.now - 31, self.now + 1, "NaN", "Inf"):
            self.samples[-1]["value"][1] = str(value)
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "Stale"):
                verify(self.pods, self.samples, self.now)
