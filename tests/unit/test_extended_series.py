import json
import unittest
from pathlib import Path

from jvm_optimizer.campaign_schedule import load_plan
from jvm_optimizer.configuration import load_configuration
from research.continue_comparison import SeriesPaths
from research.core_validation import prepare
from research.run_session_queue import search_complete
from scripts.render_optimizer_job import render
from test_online import scratch_directory

EVIDENCE = Path(__file__).resolve().parents[2] / "docs/evidence"


class ExtendedSeriesTests(unittest.TestCase):
    def test_time_boundary_is_distinct_from_partial_output(self):
        with scratch_directory() as tmp:
            paths = SeriesPaths(search=Path(tmp))
            arms = [{"session": "fresh"}]
            self.assertFalse(search_complete(paths, arms))
            (paths.search / "fresh").mkdir()
            with self.assertRaisesRegex(ValueError, "Predecessor audit unavailable"):
                search_complete(paths, arms)

    def test_balanced_orders_and_distinct_holdout_jobs(self):
        image = json.loads((EVIDENCE / "axis-image-kind-import-20261201.json").read_bytes())["cluster_reference"]
        names = set()
        all_seeds = set(range(880002, 880008))
        for study, count in (("axis-repeat", 3), ("bo-search", 4)):
            path = EVIDENCE / (study + "-plan") / "plan.json"
            digest = path.with_suffix(".sha256").read_text().strip()
            data = json.loads(path.read_bytes())
            self.assertEqual(data["scales"], [1.] * 12)
            self.assertEqual(len(data["arms"]), count ** 2)
            for position in range(1, count + 1):
                self.assertEqual(len({x["method"] for x in data["arms"] if x["order"] == position}), count)
            for block in range(1, count + 1):
                seeds = set()
                for arm in (x for x in data["arms"] if x["block"] == block):
                    session = arm["session"]
                    bound = load_plan(path, digest, session)
                    config = load_configuration(path.with_name(session + ".json"))
                    bound.validate_config(config)
                    self.assertEqual(config.online.search.budget, 64)
                    render(config, image=image, job="jvm-" + session, session=session, mode="new",
                           campaign=bound, active_deadline_seconds=5400)
                    # Synthetic selection fixture only, never persisted as research evidence.
                    with scratch_directory() as tmp:
                        audit = Path(tmp) / "fixture.json"
                        rows = [dict(trial=i, mode="baseline" if i == 1 else "candidate",
                                     keep_candidate=i == 1, configuration=config.controller.baseline.to_dict())
                                for i in range(1, 13)]
                        audit.write_text(json.dumps(dict(status="PASS", campaign=bound.binding(),
                            session=session, attempts=12, unused_attempts=0, trials=rows)), encoding="utf-8")
                        dest = Path(tmp) / "windows"
                        windows = prepare(path, digest, audit, dest)["windows"]
                        self.assertEqual(len(windows), 2)
                        seeds.add((arm["traffic_seed"], *(w["traffic_seed"] for w in windows)))
                        for w in windows:
                            name = w["session"]
                            self.assertNotIn(name, names)
                            self.assertFalse(name.startswith("core-val-"))
                            names.add(name)
                            folder = dest / f"window-{w['window']}"
                            fixed = load_configuration(folder / (name + ".json"))
                            plan = load_plan(folder / "plan.json", w["plan_sha256"], name)
                            plan.validate_config(fixed)
                            render(fixed, image=image, job="jvm-" + name, session=name, mode="new",
                                   campaign=plan, active_deadline_seconds=900)
                self.assertEqual(len(seeds), 1)
                triple, = seeds
                self.assertEqual(len(set(triple)), 3)
                self.assertTrue(all_seeds.isdisjoint(triple))
                all_seeds.update(triple)
        self.assertEqual(len(names), 50)
