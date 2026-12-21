"""Synthetic journals only in temporary test directories."""
import io
import json
import tarfile
import unittest
from dataclasses import asdict, replace
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from jvm_optimizer.campaign_schedule import load_plan
from jvm_optimizer.configuration import RunConfiguration, load_configuration, make_optimizer
from research.summarize_drift import PLAN, compare, read, replay, summarize
from test_domain import MEASUREMENT


def fixture(root: Path, row: dict, count: int = 12) -> tuple[bytes, RunConfiguration, dict]:
    name = row["session"]
    plan = PLAN / row["study"]
    bound = load_plan(plan / "plan.json", row["plan_sha256"], name)
    config = load_configuration(plan / (name + ".json"))
    assert isinstance(config, RunConfiguration)
    path = root / (name + ".jsonl")
    trials = []
    with make_optimizer(path, config) as engine:
        for i, scale in enumerate(bound.scales[:count], 1):
            context = config.traffic.context(scale)
            p = engine.ask(context, baseline=config.controller.baseline)
            trial = dict(trial=i, mode=p.mode, configuration=p.configuration.to_dict(), failure=None)
            if i in (6, 7):
                reason = "invalid_measurement:stale_telemetry" if i == 6 else "route unavailable"
                engine.fail(i, reason)
                trial["failure"] = reason
            else:
                n = int(context.arrival_rps * 120)
                m = replace(MEASUREMENT, started_at=120*i, ended_at=120*i+120, scheduled=n, started=n,
                            succeeded=n, latency_p95_ms=250 if i == 5 and row["mode"] == "keep" else 100,
                            latency_p99_ms=300)
                engine.tell(i, m)
                trial.update(measurement=asdict(m), traffic={"measure": dict(
                    scheduled=n, started=n, succeeded=n, failed=0, dropped=0, p95_ms=m.latency_p95_ms)})
            trials.append(trial)
        audit = dict(status="PASS", campaign=bound.binding(), session=name, trials=trials, attempts=count,
                     planned_attempts=12, unused_attempts=12-count, observations=len(engine.observations),
                     failed_trials=len(engine.failed_trials))
    return path.read_bytes(), config, audit


class DriftSummaryTests(unittest.TestCase):
    def test_partial_coverage_and_no_intersection(self) -> None:
        row = read(PLAN / "pairs.json")["campaigns"][0]
        bound = load_plan(PLAN / row["study"] / "plan.json", row["plan_sha256"], row["session"])
        with TemporaryDirectory() as tmp:
            data, config, audit = fixture(Path(tmp), row, 4)
            rows = replay(data, config, bound, audit)
            after = compare(rows, rows)["after"]
            self.assertEqual(after["shift"], {"unused": 8})
            self.assertIsNone(after["mean_resource"]["keep"])
            audit["trials"][1]["traffic"]["measure"]["scheduled"] += 1
            with self.assertRaisesRegex(ValueError, "Traffic"):
                replay(data, config, bound, audit)

    def test_four_pairs_from_independent_archives(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for i, row in enumerate(read(PLAN / "pairs.json")["campaigns"]):
                name = row["session"]
                folder = root / name
                folder.mkdir()
                data, _, audit = fixture(root, row)
                manifest = dict(status="PASS", session=name, raw_bytes=len(data), files=[
                    dict(path="model.jsonl", sha256=sha256(data).hexdigest(), bytes=len(data))])
                path = folder / "session.tar.gz"
                with tarfile.open(path, "w:gz") as tar:
                    for key, blob in (("model.jsonl", data), ("__export_receipt__.json", json.dumps(manifest).encode())):
                        info = tarfile.TarInfo(key)
                        info.size = len(blob)
                        tar.addfile(info, io.BytesIO(blob))
                manifest.update(archive_bytes=path.stat().st_size, archive_sha256=sha256(path.read_bytes()).hexdigest())
                job = dict(metadata=dict(uid=name, name="jvm-" + name, creationTimestamp=f"2026-12-01T{i:02}:00:00Z"),
                           status=dict(conditions=[dict(type="Complete", status="True",
                                                        lastTransitionTime=f"2026-12-01T{i:02}:59:00Z")]))
                for key, value in (("job-created", job), ("job-terminal", job), ("verification", audit),
                                   ("export-manifest", manifest)):
                    (folder / (key + ".json")).write_text(json.dumps(value), encoding="utf-8")
            report = summarize(root, root)
            self.assertEqual(report["median_delta"], 1)
            for pair in report["pairs"]:
                self.assertEqual([r["step"] for r in pair["histories"]["shift"]["steps"] if r["context_shift"]],
                                 [5, 9])
                self.assertFalse(any(r["context_shift"] for r in pair["histories"]["keep"]["steps"]))
                after = pair["comparison"]["after"]
                self.assertEqual(after["keep"], dict(violation=1, technical=1, invalid=1, **{"pass": 5}))
                self.assertEqual(after["matched_steps"], [8, 9, 10, 11, 12])
                self.assertAlmostEqual(after["mean_resource"]["shift"], 0.4)
            path.write_bytes(b"damaged")
            with self.assertRaises(FileNotFoundError):
                summarize(root, root)
