"""Read-only comparison of audited axis and acquisition experiments."""
import argparse
import json
from dataclasses import replace
from pathlib import Path
from statistics import median

from analysis.warmup_statistics import ROOT, require, sha
from jvm_optimizer.campaign_schedule import ABLATION_FROZEN_AXES, load_plan
from jvm_optimizer.configuration import DirectRunConfiguration, load_configuration
from jvm_optimizer.domain import Configuration, Measurement
from jvm_optimizer.objective import assess
from research.prepare_campaign_plan import seed_for
from research.summarize_core_comparison import audited, read

EVIDENCE = ROOT / "docs/evidence"
PINS = {
    "axis-pilot": ("6ab8af492c2dcfdd1a8990e18b1ef520fbe67b2973e3e20b83ab180625588434", 1, 4),
    "axis-repeat": ("3a19901f68b24e118b6e774edbeb7b016dfa09bb243ae7538539d183dd977ab9", 3, 12),
    "bo-search": ("ce663c6c92382f45114fd3bbbf5b53b370eb22c0c855e094dbd54fb636b344c2", 4, 12),
}


def contrast(rows: list[dict], method: str, control: str, blocks: int) -> dict:
    by_key = {(r["block"], r["method"]): r for r in rows}
    require(len(by_key) == len(rows), "Repeated block and method")
    pairs = []
    values = []
    for block in range(1, blocks + 1):
        a, b = (by_key[block, m] for m in (method, control))
        value = None
        if a["validation_pass"] and b["validation_pass"]:
            require(b["resource"] > 0, "Invalid control")
            value = 100 * (1 - a["resource"] / b["resource"])
            values.append(value)
        pairs.append(dict(block=block, reduction_pct=value))
    return dict(method=method, control=control, pairs=pairs, eligible_blocks=len(values),
                median_pct=median(values) if values else None,
                range_pct=[min(values), max(values)] if values else None)


def summarize(study: str, search: Path, validation: Path) -> dict:
    pin, blocks, budget = PINS[study]
    plan = EVIDENCE / ("axis-pilot-plan-20261201" if study == "axis-pilot" else study + "-plan") / "plan.json"
    require(sha(plan) == pin, "Changed search plan")
    arms = read(plan)["arms"]
    results, missing = [], []
    jobs, archives = set(), set()

    def check(folder, name, count, bound):
        audit, meta = audited(folder, name, count, bound.binding())
        uid = meta["job_uid"]
        archive = meta["archive_sha256"]
        require(uid and uid not in jobs and archive not in archives, "Reused Job or export")
        require(read(folder / "job-terminal.json")["metadata"]["name"] == "jvm-" + name,
                "Terminal job changed")
        jobs.add(uid)
        archives.add(archive)
        return audit, meta

    for arm in arms:
        session = arm["session"]
        bound = load_plan(plan, pin, session)
        config = load_configuration(plan.with_name(session + ".json"))
        bound.validate_config(config)
        folder = search / session
        if not (folder / "verification.json").exists() or not (folder / "export-manifest.json").exists():
            missing.append(session)
            continue
        audit, meta = check(folder, session, budget, bound)
        trials = audit["trials"]
        for trial in trials:
            candidate = Configuration.from_dict(trial["configuration"])
            config.space.validate(candidate)
            if arm["method"] in ABLATION_FROZEN_AXES:
                bound.verify_ablation_candidate(config, candidate)
        require(meta["state"] == "Complete" and trials[0]["keep_candidate"] is True,
                "Search stopped or baseline rejected, inspect separately")
        chosen = next(t for t in reversed(trials) if t["keep_candidate"])
        selected = Configuration.from_dict(chosen["configuration"])
        objective = config.objective
        resource = (objective.cpu_weight * selected.cpu_request_m / objective.cpu_baseline_m
                    + objective.memory_weight * selected.memory_request_mib / objective.memory_baseline_mib)
        windows = []
        root = validation / session
        if (root / "selection.json").exists():
            choice = read(root / "selection.json")
            require(choice["status"] == "VALIDATION_PREPARED" and choice["source_session"] == session
                    and choice["source_plan_sha256"] == pin and choice["search_audit_sha256"] == meta["audit_sha256"]
                    and choice["configuration"] == selected.to_dict() and choice["selected_trial"] == chosen["trial"]
                    and [w["window"] for w in choice["windows"]] == [1, 2], "Invalid selection")
            for item in choice["windows"]:
                ordinal, name = item["window"], item["session"]
                base = root / f"window-{ordinal}"
                live = base / "execution"
                if not (live / "export-manifest.json").exists() or not (live / "verification.json").exists():
                    missing.append(name)
                    continue
                fixed = load_configuration(base / (name + ".json"))
                window = load_plan(base / "plan.json", item["plan_sha256"], name)
                window.validate_config(fixed)
                seed = seed_for(study, 0, arm["block"], f"validation-{ordinal}-{pin}")
                expected = replace(config, controller=replace(config.controller, baseline=selected),
                                   traffic=replace(config.traffic, runner=replace(config.traffic.runner, seed=seed)))
                require(isinstance(fixed, DirectRunConfiguration) and fixed.strategy.method == "static"
                        and fixed.execution.canonical_bytes == expected.canonical_bytes
                        and seed == item["traffic_seed"] != arm["traffic_seed"], "Window policy changed")
                proof, evidence = check(live, name, 1, window)
                row, = proof["trials"]
                require(row["mode"] == "baseline" and row["configuration"] == selected.to_dict(),
                        "Window configuration changed")
                measurement = Measurement.from_dict(row["measurement"])
                score = assess(selected, measurement, config.slo, objective)
                require(row["keep_candidate"] == score.feasible, "SLO verdict changed")
                windows.append(dict(window=ordinal, seed=seed, measurement=row["measurement"],
                    passed=score.feasible and evidence["state"] == "Complete", reasons=list(score.reasons), **evidence))
        else:
            missing.append(session + "/selection")
        work = [t["proposal_work"] for t in trials if t.get("proposal_work") is not None]
        results.append(dict(session=session, block=arm["block"], method=arm["method"],
            selected_trial=chosen["trial"], configuration=selected.to_dict(), resource=resource,
            attempts=audit["attempts"], failures=audit["failed_trials"], search=meta,
            work_records=len(work), evaluations=sum(x["acquisition_evaluations"] for x in work),
            proposal_ns=sum(x["elapsed_ns"] for x in work), windows=windows,
            validation_pass=len(windows) == 2 and all(w["passed"] for w in windows)))
    comparisons = []
    if not missing:
        if study == "bo-search":
            comparisons = [contrast(results, "bo-hybrid", "bo-" + m, blocks) for m in ("random", "pso", "bfo")]
        else:
            comparisons = [contrast(results, "bo-hybrid-joint", "bo-hybrid-resources-only", blocks)]
    return dict(study=study, plan_sha256=pin, status="INCOMPLETE" if missing else "AUDITED",
                missing=missing, campaigns=results, comparisons=comparisons)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("study", choices=PINS)
    parser.add_argument("search", type=Path)
    parser.add_argument("validation", type=Path)
    args = parser.parse_args()
    print(json.dumps(summarize(args.study, args.search, args.validation), indent=2, allow_nan=False))
