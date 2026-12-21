import json
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from scripts.render_optimizer_job import render
from jvm_optimizer.campaign_schedule import load_plan
from jvm_optimizer.configuration import RunConfiguration, parse_configuration
from jvm_optimizer.online import OnlineOptimizer
from research.prepare_drift import SCALES, TEMPLATE, build
from test_domain import MEASUREMENT


class DriftPlanTests(unittest.TestCase):
    def test_published_bytes(self) -> None:
        root = TEMPLATE.parents[1] / "drift-plan"
        for name, data in build().items():
            self.assertEqual(data, (root / name).read_bytes(), name)

    def test_render_each_job(self) -> None:
        evidence = TEMPLATE.parents[1]
        image = json.loads((evidence / "axis-image-kind-import-20261201.json").read_bytes())["cluster_reference"]
        root = evidence / "drift-plan"
        for row in json.loads((root / "pairs.json").read_bytes())["campaigns"]:
            path = root / row["study"]
            session = row["session"]
            bound = load_plan(path / "plan.json", row["plan_sha256"], session)
            config = parse_configuration((path / (session + ".json")).read_bytes())
            render(config, image=image, job="jvm-" + session, session=session, mode="new",
                   campaign=bound, active_deadline_seconds=5400)

    def test_matched_pairs(self) -> None:
        files = build()
        rows = json.loads(files["pairs.json"])["campaigns"]
        self.assertEqual(["shift", "keep", "keep", "shift"], [r["mode"] for r in rows[::2]])
        seeds: set[int] = set()
        for pair in range(1, 5):
            left, right = [row for row in rows if row["pair"] == pair]
            self.assertEqual([1, 2], [left["position"], right["position"]])
            self.assertEqual({"shift", "keep"}, {left["mode"], right["mode"]})
            a, b = [json.loads(files[f"{r['study']}/{r['session']}.json"]) for r in (left, right)]
            self.assertEqual({1, 2}, {c["online"].pop("context_shift_threshold") for c in (a, b)})
            self.assertEqual(a, b)
            seeds.update((a["online"]["seed"], a["traffic"]["runner"]["seed"]))
        self.assertEqual(8, len(seeds))

    def test_epoch_transitions_without_residuals(self) -> None:
        files = build()
        for row in json.loads(files["pairs.json"])["campaigns"][:2]:
            config = parse_configuration(files[f"{row['study']}/{row['session']}.json"])
            assert isinstance(config, RunConfiguration)
            with TemporaryDirectory() as tmp, OnlineOptimizer(
                Path(tmp) / "journal.jsonl", space=config.space, options=config.online
            ) as engine:
                initial = engine.epoch
                epochs = []
                for i, scale in enumerate(SCALES):
                    proposal = engine.ask(config.traffic.context(scale), baseline=config.controller.baseline)
                    epochs.append(proposal.epoch - initial)
                    engine.tell(proposal.trial_id, replace(MEASUREMENT, started_at=1000 + i * 120,
                                                          ended_at=1120 + i * 120))
                expected = [0] * 4 + [1] * 4 + [2] * 4 if row["mode"] == "shift" else [0] * 12
                self.assertEqual(expected, epochs)
