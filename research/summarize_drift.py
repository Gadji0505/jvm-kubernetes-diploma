"""Replay archived BO journals and compare paired workload transitions."""
from __future__ import annotations

import argparse
import json
import math
import tarfile
from collections import Counter
from pathlib import Path
from statistics import mean, median
from tempfile import TemporaryDirectory

from analysis.warmup_statistics import ROOT, require, sha
from jvm_optimizer.campaign_schedule import BoundCampaign, load_plan
from jvm_optimizer.configuration import RunConfiguration, load_configuration, make_optimizer
from jvm_optimizer.journal import Journal
from jvm_optimizer.online import Proposal
from research.summarize_core_comparison import read
from research.verify_defense_archives import verify

PLAN = ROOT / "docs/evidence/drift-plan"
PIN = "cebbb276692aee8b3dcd03848dd0e813482519f271bf111f39610ec8db8e0baf"


def replay(data: bytes, config: RunConfiguration, bound: BoundCampaign, audit: dict) -> list[dict]:
    bound.validate_config(config)
    n = audit["attempts"]
    require(audit["status"] == "PASS" and audit["campaign"] == bound.binding()
            and audit["session"] == bound.arm.session and n == len(audit["trials"])
            and 0 < n <= audit["planned_attempts"] == len(bound.scales)
            and audit["unused_attempts"] == len(bound.scales) - n, "Invalid campaign audit")
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "model.jsonl"
        path.write_bytes(data)
        with make_optimizer(path, config) as model:
            require(model.pending is None and len(model.observations) == audit["observations"]
                    and len(model.failed_trials) == audit["failed_trials"], "Incomplete model")
            scores = {o.proposal.trial_id: o.assessment for o in model.observations}
        with Journal(path) as journal:
            events = journal.events[1:]
        require(path.read_bytes() == data and len(events) == 2 * n, "Unexpected journal length")
    proposals = [Proposal.from_dict(e["proposal"]) for e in events[::2]]
    bound.verify_prefix(config, proposals)
    rows = []
    epoch = 0
    for i, (p, event, trial) in enumerate(zip(proposals, events[1::2], audit["trials"], strict=True)):
        changed = i > 0 and math.dist(proposals[i-1].context.features(), p.context.features()) > (
            config.online.context_shift_threshold)
        epoch += int(changed)
        require(p.epoch == epoch and p.trial_id == trial["trial"] and p.mode == trial["mode"]
                and p.configuration.to_dict() == trial["configuration"], "Proposal or context epoch differs")
        drift = event.get("drift", False)
        epoch += int(drift)
        resource = None
        if event["kind"] == "failure":
            require(trial["failure"] == event["reason"], "Failure differs from journal")
            outcome = "invalid" if event["reason"].startswith("invalid_measurement:") else "technical"
        else:
            require(trial["failure"] is None and event["measurement"] == trial["measurement"],
                    "Measurement differs from journal")
            m = trial["measurement"]
            traffic = trial["traffic"]["measure"]
            require(m["scheduled"] == sum(s.expected_arrivals for s in config.traffic.scaled(bound.scales[i]))
                    and all(m[k] == traffic[k] for k in ("scheduled", "started", "succeeded", "failed", "dropped"))
                    and m["latency_p95_ms"] == traffic["p95_ms"], "Traffic differs")
            score = scores[p.trial_id]
            outcome = "pass" if score.feasible else ("violation" if score.data_valid else "invalid")
            if score.feasible:
                resource = (config.objective.cpu_weight * score.resource_cpu
                            + config.objective.memory_weight * score.resource_memory)
        rows.append(dict(step=i+1, rps=p.context.arrival_rps, epoch=p.epoch, context_shift=changed,
                         residual_after=drift, mode=p.mode, failure=trial["failure"], outcome=outcome,
                         reasons=list(scores[p.trial_id].reasons) if p.trial_id in scores else [event["reason"]],
                         resource=resource))
    for j in range(n, len(bound.scales)):
        rows.append(dict(step=j+1, outcome="unused", resource=None))
    return rows


def compare(shift: list[dict], keep: list[dict]) -> dict:
    require(all([r["step"] for r in series] == list(range(1, 13)) for series in (shift, keep)),
            "Expected two ordered twelve-step series")
    result = {}
    for label, section in (("after", slice(4, 12)), ("increase", slice(4, 8)), ("return", slice(8, 12))):
        a, b = shift[section], keep[section]
        ca, cb = (Counter(r["outcome"] for r in group) for group in (a, b))
        common = [i for i in range(len(a)) if a[i]["outcome"] == b[i]["outcome"] == "pass"]
        result[label] = dict(shift=dict(ca), keep=dict(cb), delta=ca["pass"] - cb["pass"],
                             matched_steps=[a[i]["step"] for i in common],
                             mean_resource={mode: mean(group[i]["resource"] for i in common) if common else None
                                            for mode, group in (("shift", a), ("keep", b))})
    return result


def archived_model(folder: Path, archives: Path, session: str) -> tuple[bytes, str]:
    manifest = read(folder / "export-manifest.json")
    require(manifest["session"] == session and manifest["status"] == "PASS", "Wrong export")
    digest = manifest["archive_sha256"]
    path = next((p for p in archives.rglob("*.tar.gz") if p.stat().st_size == manifest["archive_bytes"]
                 and sha(p) == digest), None)
    if path is None:
        raise FileNotFoundError(session)
    verify(path, manifest)
    with tarfile.open(path, "r|gz") as stream:
        for member in stream:
            if member.name == "model.jsonl":
                with stream.extractfile(member) as source:
                    return source.read(), digest
    raise ValueError("Missing BO journal")


def summarize(search: Path, archives: Path) -> dict:
    require(sha(PLAN / "pairs.json") == PIN, "Changed pair index")
    histories: dict[int, dict] = {}
    seen_jobs, seen_archives = set(), set()
    previous_end = None
    for row in read(PLAN / "pairs.json")["campaigns"]:
        name = row["session"]
        folder = search / name
        plan = PLAN / row["study"]
        bound = load_plan(plan / "plan.json", row["plan_sha256"], name)
        config = load_configuration(plan / (name + ".json"))
        if not isinstance(config, RunConfiguration):
            raise ValueError("Expected BO configuration")
        start, end = (read(folder / f"job-{part}.json") for part in ("created", "terminal"))
        uid = start["metadata"]["uid"]
        require(uid and uid not in seen_jobs and uid == end["metadata"]["uid"]
                and start["metadata"]["name"] == end["metadata"]["name"] == "jvm-" + name,
                "Invalid Job identity")
        terminal = [c for c in end["status"]["conditions"]
                    if c["status"] == "True" and c["type"] in ("Complete", "Failed")]
        require(len(terminal) == 1, "Expected one terminal state")
        created = start["metadata"]["creationTimestamp"]
        require(previous_end is None or previous_end <= created, "Overlapping or reordered Jobs")
        previous_end = terminal[0]["lastTransitionTime"]
        require(created <= previous_end, "Invalid Job timestamps")
        data, digest = archived_model(folder, archives, name)
        require(digest not in seen_archives, "Repeated archive")
        seen_jobs.add(uid)
        seen_archives.add(digest)
        rows = replay(data, config, bound, read(folder / "verification.json"))
        histories.setdefault(row["pair"], {})[row["mode"]] = dict(
            session=name, job_uid=uid, state=terminal[0]["type"], archive_sha256=digest, steps=rows)
    pairs = [dict(pair=k, histories=v, comparison=compare(v["shift"]["steps"], v["keep"]["steps"]))
             for k, v in histories.items()]
    return dict(plan_sha256=PIN, pairs=pairs,
                median_delta=median(p["comparison"]["after"]["delta"] for p in pairs))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("search", type=Path)
    parser.add_argument("--archives", type=Path, default=ROOT / "artifacts/runtime/exports")
    args = parser.parse_args()
    print(json.dumps(summarize(args.search, args.archives), indent=2, allow_nan=False))
