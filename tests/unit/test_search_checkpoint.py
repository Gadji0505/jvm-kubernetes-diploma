import json
import unittest
from pathlib import Path

from analysis.warmup_statistics import sha
from research.summarize_extended import summarize

ROOT = Path(__file__).resolve().parents[2]


class SearchCheckpointTests(unittest.TestCase):
    def test_december_checkpoint(self):
        evidence = ROOT / "docs/evidence/axis-repeat-runtime"
        output = ROOT / "outputs/axis-repeat"
        saved = json.loads((output / "search-20261221.json").read_bytes())
        self.assertEqual(saved["status"], "INCOMPLETE")
        self.assertEqual(saved["comparisons"], [])
        self.assertEqual(len(saved["campaigns"]), 2)
        exports = json.loads((output / "exports-20261221.json").read_bytes())
        previous = None
        for c, report in zip(saved["campaigns"], exports, strict=True):
            session = c["session"]
            folder = evidence / session
            launch = json.loads((folder / "launch-intent.json").read_bytes())
            self.assertEqual(launch["manifest_sha256"], sha(evidence / (session + ".job.json")))
            self.assertEqual(launch["fresh_cohort_sha256"], sha(folder / "initialization-proof.json"))
            if previous is None:
                self.assertEqual(launch["initial_policy_sha256"], sha(evidence / "initial-policy.json"))
            else:
                self.assertEqual(launch["predecessor_audit_sha256"], previous)
            previous = sha(folder / "verification.json")
            self.assertEqual(c["search"]["audit_sha256"], previous)
            self.assertEqual(report["session"], session)
            self.assertEqual(report["archive_sha256"], c["search"]["archive_sha256"])
            self.assertEqual(report["measured"]["scheduled"], 360000)
            self.assertEqual(report["measured"]["succeeded"], 360000)
            self.assertEqual(report["unique_configurations"], 10)
            self.assertEqual(c["windows"], [])
            self.assertEqual(c["attempts"], 12)
            self.assertEqual(c["failures"], 0)
        current = summarize("axis-repeat", evidence, ROOT / "docs/evidence/axis-repeat-validation")
        for old, new in zip(saved["campaigns"], current["campaigns"]):
            self.assertEqual(old["search"], new["search"])
            self.assertEqual(old["configuration"], new["configuration"])
