import json
import shutil
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from jvm_optimizer.actuation import INTENT_ANNOTATION
from jvm_optimizer.domain import Configuration
from research.continue_comparison import SeriesPaths
from research.promote_resource_baseline import audited_boundary, verify_resource_change

ROOT = Path(__file__).resolve().parents[2] / "docs/evidence"
PILOT = ROOT / "axis-pilot-runtime"


class PromotionTests(unittest.TestCase):
    def setUp(self):
        log = ROOT / "axis-pilot-baseline-promotion-20261207/operations.jsonl"
        intent = json.loads(log.read_bytes().splitlines()[0])["event"]["intent"]
        self.desired = Configuration.from_dict(intent["previous"])
        self.raw = intent["archived_resource_intent"]
        self.deployment = dict(spec=intent["baseline_spec"], metadata=dict(
            uid=intent["deployment_uid"], annotations={INTENT_ANNOTATION: self.raw}))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.paths = SeriesPaths(plan=ROOT / "axis-pilot-plan-20261201/plan.json",
                                 validation=base / "validation", exports=base / "exports",
                                 search=base / "search")
        self.sessions = [a["session"] for a in json.loads(self.paths.plan.read_bytes())["arms"]]

    def test_recorded_in_place_change(self):
        self.assertEqual(verify_resource_change(self.deployment, self.desired), json.loads(self.raw)["operation_id"])
        _, actual, _ = audited_boundary(replace(self.paths, search=PILOT), None)
        self.assertEqual(actual, self.desired)

    def test_foreign_uid_and_changed_spec(self):
        with self.assertRaisesRegex(ValueError, "differs from audit"):
            verify_resource_change(self.deployment, replace(self.desired, cpu_request_m=500))
        metadata = self.deployment["metadata"]
        original_uid = metadata["uid"]
        metadata["uid"] = "foreign"
        with self.assertRaisesRegex(ValueError, "foreign"):
            verify_resource_change(self.deployment, self.desired)
        metadata["uid"] = original_uid
        self.deployment["spec"]["replicas"] = 3
        with self.assertRaisesRegex(ValueError, "foreign"):
            verify_resource_change(self.deployment, self.desired)

    def test_missing_annotation(self):
        self.deployment["metadata"]["annotations"].clear()
        with self.assertRaisesRegex(ValueError, "Missing"):
            verify_resource_change(self.deployment, self.desired)

    def test_only_latest_contiguous_audit(self):
        first, second, _ = self.sessions
        shutil.copytree(PILOT / first, self.paths.search / first)
        self.assertEqual(audited_boundary(self.paths, first)[0], first)
        with self.assertRaisesRegex(ValueError, "Unknown"):
            audited_boundary(self.paths, "other")
        (self.paths.search / second).mkdir()
        with self.assertRaisesRegex(ValueError, "Later"):
            audited_boundary(self.paths, first)
        with self.assertRaisesRegex(ValueError, "unavailable"):
            audited_boundary(self.paths, second)

    def test_started_validation_blocks_promotion(self):
        (self.paths.validation / self.sessions[0] / "window-1/execution").mkdir(parents=True)
        with self.assertRaisesRegex(ValueError, "Validation"):
            audited_boundary(replace(self.paths, search=PILOT), None)
