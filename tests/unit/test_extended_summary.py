import json
import shutil
import tempfile
import unittest
from pathlib import Path

from research.summarize_extended import EVIDENCE, contrast, summarize

SEARCH = EVIDENCE / "axis-pilot-runtime"
VALIDATION = EVIDENCE / "axis-pilot-validation-20261207"


class ExtendedSummaryTests(unittest.TestCase):
    def test_published_pilot(self):
        result = summarize("axis-pilot", SEARCH, VALIDATION)
        self.assertEqual("AUDITED", result["status"])
        self.assertEqual(0, result["comparisons"][0]["median_pct"])
        self.assertEqual(6, sum(len(c["windows"]) for c in result["campaigns"]))
        self.assertEqual(12, sum(c["attempts"] for c in result["campaigns"]))
        self.assertTrue(all(c["validation_pass"] for c in result["campaigns"]))

    def test_missing_windows_never_create_results(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = summarize("axis-pilot", SEARCH, Path(tmp))
            self.assertEqual("INCOMPLETE", result["status"])
            self.assertEqual([], result["comparisons"])
            self.assertEqual(3, len(result["missing"]))

    def test_wrong_selection_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            original = next(VALIDATION.glob("*/selection.json"))
            p = Path(tmp) / original.parent.name / original.name
            p.parent.mkdir()
            info = json.loads(original.read_bytes())
            info["selected_trial"] = 99
            p.write_text(json.dumps(info), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Invalid selection"):
                summarize("axis-pilot", SEARCH, Path(tmp))

    def test_reused_job_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp) / "search"
            shutil.copytree(SEARCH, copy)
            for path in [*copy.glob("*/job-created.json"), *copy.glob("*/job-terminal.json")]:
                item = json.loads(path.read_bytes())
                item["metadata"]["uid"] = "repeated"
                path.write_text(json.dumps(item), encoding="utf8")
            with self.assertRaisesRegex(ValueError, "Reused Job"):
                summarize("axis-pilot", copy, VALIDATION)

    def test_only_eligible_pairs_contribute(self):
        rows = [dict(block=i, method=m, resource=r, validation_pass=(i != 2 or m == "b"))
                for i, x in enumerate((.25, .1, .75), 1) for m, r in (("a", x), ("b", .5))]
        result = contrast(rows, "a", "b", 3)
        self.assertEqual(2, result["eligible_blocks"])
        self.assertEqual([-50, 50], result["range_pct"])
        self.assertEqual(0, result["median_pct"])
        self.assertIsNone(result["pairs"][1]["reduction_pct"])
        for r in rows:
            r["validation_pass"] = False
        self.assertIsNone(contrast(rows, "a", "b", 3)["median_pct"])
