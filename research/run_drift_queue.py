"""Resume the sealed RQ3 pairs in order. Default mode is read-only and offline."""
from __future__ import annotations

import argparse
import json
import time
from dataclasses import dataclass, replace
from pathlib import Path
from tempfile import TemporaryDirectory

from analysis.study_files import exact_file
from analysis.study_initialization import verify_initialization
from analysis.warmup_statistics import ROOT, require, sha
from jvm_optimizer.campaign_schedule import load_plan
from jvm_optimizer.configuration import DirectRunConfiguration, RunConfiguration, load_configuration
from jvm_optimizer.direct import DirectOptions
from jvm_optimizer.domain import Configuration
from jvm_optimizer.journal import canonical
from research.continue_comparison import SeriesPaths, predecessor, run, series_lock
from research.core_pilot_initialize import detour_heap
from research.summarize_drift import PIN, PLAN, archived_model, read, replay
from scripts.render_optimizer_job import render

RUNTIME = ROOT / "artifacts/runtime/drift"
ARCHIVES = ROOT / "artifacts/runtime/exports"
IMAGE = PLAN.parent / "axis-image-kind-import-20261201.json"
IMAGE_SHA = "07fbc5410489a8d61080a7ee0a93d94e1855029a078784f634de6d6924618bd8"


@dataclass(frozen=True)
class Campaign:
    name: str
    paths: SeriesPaths
    config: RunConfiguration
    manifest: bytes


def campaigns(root: Path) -> list[Campaign]:
    require(sha(PLAN / "pairs.json") == PIN and sha(IMAGE) == IMAGE_SHA, "Changed index or image receipt")
    image = read(IMAGE)
    require(image["status"] == "PASS", "Missing image import")
    result = []
    for row in read(PLAN / "pairs.json")["campaigns"]:
        name = row["session"]
        plan = PLAN / row["study"] / "plan.json"
        paths = SeriesPaths(plan=plan, pinned_digest=row["plan_sha256"], search=root / "search",
                            exports=root / "exports", image=IMAGE, initial_policy=root / (name + "-start.json"))
        bound = load_plan(plan, paths.digest, name)
        config = load_configuration(plan.with_name(name + ".json"))
        if not isinstance(config, RunConfiguration):
            raise ValueError("Expected BO configuration")
        bound.validate_config(config)
        if result:
            require(config.controller.baseline == result[0].config.controller.baseline,
                    "Unequal starting configuration")
        job = render(config, image=image["cluster_reference"], job="jvm-" + name, session=name,
                     mode="new", campaign=bound, active_deadline_seconds=5400)
        result.append(Campaign(name, paths, config, canonical(job) + b"\n"))
    return result


def starting_policy(item: Campaign, current: Configuration) -> bytes:
    cfg = item.config
    cfg.space.validate(current)
    detour_heap(cfg.space, current, cfg.controller.baseline)
    execution = replace(cfg, controller=replace(cfg.controller, baseline=current))
    policy = DirectRunConfiguration(2, execution, DirectOptions(method="static", total_trials=1))
    return policy.canonical_bytes + b"\n"


def verify_start(folder: Path, current: Configuration, cfg: RunConfiguration, used: set[str]) -> None:
    target = cfg.controller.baseline
    detour = detour_heap(cfg.space, current, target)
    first, second = f"operator-{detour}", f"operator-{target.xms_mib}"
    after = f"after-{target.xms_mib}-report.json"
    # Journal takes a lock. Replay only on disposable copies.
    with TemporaryDirectory() as tmp:
        stage = Path(tmp)
        for name in (first, second):
            for suffix in ("-report.json", "-config.json", ".jsonl"):
                (stage / (name + suffix)).write_bytes((folder / (name + suffix)).read_bytes())
        (stage / after).write_bytes((folder / after).read_bytes())
        proof = verify_initialization(
            stage / (first + "-report.json"), stage / (second + "-report.json"), stage / after,
            stage / (first + ".jsonl"), stage / (second + ".jsonl"), initial=current, desired=target,
            configuration_paths=(stage / (first + "-config.json"), stage / (second + "-config.json")),
            detour_xms_mib=detour)
        require(canonical(proof) + b"\n" == (folder / "initialization-proof.json").read_bytes()
                and all(sha(folder / name) == digest for name, digest in proof["files_sha256"].items()),
                "Changed initialization evidence")
    identities = {value for row in proof["initialization"]["cohort"] for value in row}
    require(not used.intersection(identities), "Repeated Pod, container or JVM identity")
    trial = read(folder / "verification.json")["trials"][0]
    require(trial["mode"] == "baseline" and trial["configuration"] == target.to_dict(),
            "First trial did not measure the shared baseline")
    used.update(identities)


def inspect_queue(root: Path, items: list[Campaign], current: Configuration,
                  archives: Path = ARCHIVES) -> tuple[int, Configuration]:
    used: set[str] = set()
    jobs: set[str] = set()
    completed = 0
    last_end = None
    for index, item in enumerate(items):
        paths, name = item.paths, item.name
        folder = paths.search / name
        manifest = paths.search / (name + ".job.json")
        policy = paths.initial_policy
        if policy is None:
            raise ValueError("Missing starting policy path")
        for path in (folder, paths.exports / name, manifest, policy):
            require(path.resolve().is_relative_to(root.resolve()), "Runtime path escapes drift directory")
        if not folder.exists():
            require(not (paths.exports / name).exists() and not manifest.exists(),
                    "Unreconciled launch or export")
            if policy.exists():
                require(index == completed and policy.read_bytes() == starting_policy(item, current),
                        "Stale starting policy")
            continue
        require(index == completed, "Gap before existing session")
        safe, _ = predecessor(paths, name, 0)
        require(policy.read_bytes() == starting_policy(item, current) and manifest.read_bytes() == item.manifest,
                "Starting policy or Job changed")
        intent = read(folder / "launch-intent.json")
        require(intent == dict(name="jvm-" + name, session=name, manifest_sha256=sha(manifest),
                               fresh_cohort_sha256=sha(folder / "initialization-proof.json"),
                               initial_policy_sha256=sha(policy)), "Changed launch intent")
        verify_start(folder, current, item.config, used)
        start = read(folder / "job-created.json")["metadata"]
        terminal = read(folder / "job-terminal.json")
        require(start["name"] == terminal["metadata"]["name"] == "jvm-" + name
                and start["uid"] and start["uid"] not in jobs, "Wrong Job identity")
        jobs.add(start["uid"])
        created = start["creationTimestamp"]
        require(last_end is None or last_end <= created, "Unexpected campaign order")
        last_end, = [c["lastTransitionTime"] for c in terminal["status"]["conditions"]
                     if c["status"] == "True" and c["type"] in ("Complete", "Failed")]
        require(last_end >= created, "Inconsistent Job timestamps")
        data, _ = archived_model(folder, archives, name)
        replay(data, item.config, load_plan(paths.plan, paths.digest, name), read(folder / "verification.json"))
        current = safe
        completed += 1
    return completed, current


def advance(initial: Path, digest: str, minutes: int | None) -> None:
    require(minutes is None or 109 <= minutes <= 480, "Use a bounded session")
    require(sha(initial) == digest, "Initial policy digest differs")
    source = load_configuration(initial)
    items = campaigns(RUNTIME)
    if not isinstance(source, DirectRunConfiguration) or source.execution.workload != items[0].config.workload:
        raise ValueError("Expected a direct policy for this Deployment")
    require(RUNTIME.resolve() == (ROOT / "artifacts/runtime").resolve() / "drift"
            and not RUNTIME.is_symlink(), "Invalid runtime directory")
    deadline = time.monotonic() + (minutes or 0) * 60
    while True:
        index, current = inspect_queue(RUNTIME, items, source.execution.controller.baseline)
        if index == len(items):
            print("DRIFT_COMPLETE", flush=True)
            return
        item = items[index]
        policy = starting_policy(item, current)
        print(json.dumps(dict(completed=index, next=item.name, expected=current.to_dict(),
                              baseline=item.config.controller.baseline.to_dict())), flush=True)
        if minutes is None or deadline - time.monotonic() < 108 * 60:
            return
        RUNTIME.mkdir(exist_ok=True)
        if item.paths.initial_policy is None:
            raise ValueError("Missing policy path")
        exact_file(item.paths.initial_policy, policy)
        run(item.name, 0, item.paths)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("initial", type=Path)
    parser.add_argument("--initial-sha256", required=True)
    parser.add_argument("--run-minutes", type=int)
    args = parser.parse_args()
    if args.run_minutes is None:
        advance(args.initial, args.initial_sha256, None)
    else:
        require(109 <= args.run_minutes <= 480, "Use a bounded session")
        with series_lock():
            advance(args.initial, args.initial_sha256, args.run_minutes)
