"""Recompute core and axis pilot results from persisted GitHub evidence."""
import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
from statistics import median

from jvm_optimizer.campaign_schedule import load_plan
from jvm_optimizer.configuration import execution_configuration, load_configuration
from jvm_optimizer.domain import Configuration, Measurement
from jvm_optimizer.objective import assess

if not __debug__:
    raise SystemExit("Run without -O: assertions enforce the audit checks.")

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("repo", type=Path)
parser.add_argument("--archive-index", type=Path)
args = parser.parse_args()
root = args.repo.resolve()
evidence = root / "docs/evidence"
archives = []
jobs = set()

def j(path):
    return json.loads(path.read_bytes())

def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def close(got, expected):
    assert math.isclose(got, expected, rel_tol=0.0, abs_tol=1e-10), (got, expected)

def check_audit(series, kind, folder, bound, expected):
    apath, epath = (folder / name for name in ("verification.json", "export-manifest.json"))
    audit, export = j(apath), j(epath)
    created, terminal = [j(folder / name)["metadata"] for name in ("job-created.json", "job-terminal.json")]
    uid = created["uid"]
    session = bound.arm.session
    assert uid not in jobs and uid == terminal["uid"] and created["name"] == terminal["name"] == f"jvm-{session}"
    jobs.add(uid)
    states = {(c["type"], c["status"]) for c in j(folder / "job-terminal.json")["status"]["conditions"]}
    assert ("Complete", "True") in states and ("Failed", "True") not in states
    assert audit["status"] == export["status"] == "PASS"
    assert audit["session"] == export["session"] == session and audit["campaign"] == bound.binding()
    assert audit["binding"]["program"]["runner"]["seed"] == bound.arm.traffic_seed
    assert audit["planned_attempts"] == audit["attempts"] == expected
    assert audit["unused_attempts"] == 0 and audit["observations"] + audit["failed_trials"] == expected
    assert [row["trial"] for row in audit["trials"]] == list(range(1, expected + 1))
    failed = [row for row in audit["trials"] if row["failure"] is not None]
    assert len(failed) == audit["failed_trials"]
    assert export["sender_sha256"] == sha(root / "scripts/session_archive_stream.py")
    archives.append((series, kind, session, uid, export["archive_bytes"], export["archive_sha256"],
                     str(epath.relative_to(root))))
    metadata = dict(job_uid=uid, state="Complete", audit_sha256=sha(apath),
                    export_manifest_sha256=sha(epath), archive_sha256=export["archive_sha256"])
    return audit, failed, metadata

def resource(c, policy):
    return (policy.cpu_weight * c.cpu_request_m / policy.cpu_baseline_m
            + policy.memory_weight * c.memory_request_mib / policy.memory_baseline_mib)

for series, plan_dir, runtime, validations in (
    ("core-comparison", "core-comparison-plan", "core-comparison-runtime", "core-validation-runtime"),
    ("axis-pilot", "axis-pilot-plan-20261201", "axis-pilot-runtime", "axis-pilot-validation-20261207"),
):
    pilot = series == "axis-pilot"
    summary = j(root / f"outputs/{series}/summary.json")
    plan = evidence / plan_dir / "plan.json"
    digest = plan.with_suffix(".sha256").read_text().strip()
    assert sha(plan) == digest == summary["plan_sha256"]
    schedule = j(plan)
    arms = schedule["arms"]
    counts = dict(attempts=0, failed=0, windows=0, scheduled=0, warmup_failed=0, warmup_dropped=0)
    p95s = []
    outcomes = {}
    print(f"{series} plan {digest}")
    assert len(arms) == (3 if pilot else 9)
    for arm in arms:
        method, block, session = arm["method"], arm["block"], arm["session"]
        row = next(item for item in summary["results" if pilot else "campaigns"]
                   if (item["mode"] == method if pilot else item["session"] == session))
        quote = load_configuration(plan.with_name(session + ".json"))
        bound = load_plan(plan, digest, session)
        bound.validate_config(quote)
        run = execution_configuration(quote)
        planned = 4 if pilot else 12
        assert len(bound.scales) == planned
        search, failures, event = check_audit(series, "search", evidence / runtime / session, bound, planned)
        assert search["trials"][0]["keep_candidate"]
        stage, = search["binding"]["program"]["stages"]
        assert stage["start_rps"] == stage["end_rps"] == 250 and stage["duration_s"] == 120
        assert all(candidate["traffic"]["warmup"]["scheduled"] == 40000
                   for candidate in search["trials"] if candidate.get("traffic"))
        chosen = next(candidate for candidate in reversed(search["trials"]) if candidate["keep_candidate"])
        cfg = chosen["configuration"]
        cfg_model = Configuration.from_dict(cfg)
        score = resource(cfg_model, run.objective)
        close(score, row["resource"])
        assert cfg == row["configuration" if pilot else "requests"] and row["search_attempts"] == planned
        if not pilot:
            assert event == row["search"] and chosen["trial"] == row["selected_trial"]
            assert search["observations"] == row["search_observations"]
            assert len(failures) == row["search_failures"] and row["validation_pass"]
        else:
            assert summary["status"] == "PASS_PILOT_ONLY"
            close(100 * (1 - score / resource(run.controller.baseline, run.objective)),
                  row["reduction_from_fixed_pct"])
            axes = set(cfg)
            jvm_axes = {"xms_mib", "xmx_mib"}
            frozen = axes - jvm_axes if method.endswith("jvm-only") else (jvm_axes if method.endswith("resources-only") else set())
            base = run.controller.baseline.to_dict()
            assert all(candidate["configuration"][key] == base[key]
                       for candidate in search["trials"] for key in frozen)
        validation = evidence / validations / session
        selection = j(validation / "selection.json")
        assert selection["status"] == "VALIDATION_PREPARED" and selection["configuration"] == cfg
        assert selection["source_plan_sha256"] == digest and selection["source_session"] == session
        assert selection["search_config_sha256"] == arm["config_sha256"]
        assert selection["search_audit_sha256"] == event["audit_sha256"]
        assert selection["search_attempts"] == planned and selection["selected_trial"] == chosen["trial"]
        assert [x["window"] for x in selection["windows"]] == [1, 2]
        window_seeds = []
        for saved, item in zip(row["windows"], selection["windows"], strict=True):
            ordinal, name, seed = item["window"], item["session"], item["traffic_seed"]
            folder = validation / f"window-{ordinal}"
            wplan = folder / "plan.json"
            assert sha(wplan) == item["plan_sha256"] == wplan.with_suffix(".sha256").read_text().strip()
            wbound = load_plan(wplan, item["plan_sha256"], name)
            wquote = load_configuration(folder / f"{name}.json")
            wbound.validate_config(wquote)
            wrun = execution_configuration(wquote)
            assert wbound.arm.config_sha256 == item["config_sha256"]
            assert wrun.controller.baseline == cfg_model and wrun.slo == run.slo and wrun.objective == run.objective
            assert seed == wrun.traffic.runner.seed == saved["seed"] and seed != arm["traffic_seed"]
            if not pilot:
                assert seed == 880000 + 2 * block + ordinal - 1
            holdout, _, metadata = check_audit(series, "holdout", folder / "execution", wbound, 1)
            assert all(value == saved[key] for key, value in metadata.items())
            trial, = holdout["trials"]
            m = Measurement.from_dict(trial["measurement"])
            fresh = assess(cfg_model, m, wrun.slo, wrun.objective)
            assert trial["configuration"] == cfg and trial["mode"] == "baseline" and trial["keep_candidate"]
            assert fresh.feasible == saved["feasible"] == True and not fresh.reasons
            assert m.scheduled == m.started == m.succeeded == saved["scheduled"] == saved["succeeded"] == 30000
            assert m.failed == m.dropped == 0
            close(m.duration_s, 120)
            close(m.latency_p95_ms, saved["p95_ms"])
            program, warmup = holdout["binding"]["program"], trial["traffic"]["warmup"]
            stage, = program["stages"]
            assert stage["start_rps"] == stage["end_rps"] == 250 and stage["duration_s"] == 120
            assert warmup["scheduled"] == 40000
            if not pilot:
                assert saved["window"] == ordinal and saved["errors"] == saved["dropped"] == 0
            counts["windows"] += 1
            counts["scheduled"] += m.scheduled
            counts["warmup_failed"] += warmup["failed"]
            counts["warmup_dropped"] += warmup["dropped"]
            p95s.append(m.latency_p95_ms)
            window_seeds.append(seed)
        outcomes[block, method] = score, tuple(window_seeds)
        counts["attempts"] += planned
        counts["failed"] += len(failures)
        notes = [f'{t["trial"]}:{t["failure"]}' for t in failures]
        print(f"  b{block:03} {method:<24}  attempts={planned} last retained=#{chosen['trial']} "
              f"R={score:.3f} failures={notes or 'none'}")
    assert counts["attempts"] == summary["search_attempts" if pilot else "attempts"]
    assert counts["windows"] == summary["validation_windows"]
    assert counts["failed"] == (0 if pilot else summary["failed_search_attempts"])
    for block in {item["block"] for item in arms}:
        seeds, = {v[1] for (b, _), v in outcomes.items() if b == block}
        assert len(set(seeds)) == 2
    print(f"  totals={counts}; measured p95 range={min(p95s):.6f}–{max(p95s):.6f} ms")
    if not pilot:
        for control in ("direct-static", "direct-random"):
            reductions = [100 * (1 - outcomes[b, "bo-hybrid"][0] / outcomes[b, control][0]) for b in (1, 2, 3)]
            expected = summary["paired_comparisons"][control]
            for block, pair, value in zip((1, 2, 3), expected["pairs"], reductions, strict=True):
                assert pair["block"] == block and pair["both_pass"]
                close(pair["resource_reduction_pct"], value)
                close(pair["resource_difference"], outcomes[block, "bo-hybrid"][0] - outcomes[block, control][0])
            close(expected["median_reduction_pct"], median(reductions))
            print(f"  {control}: pairwise=[{', '.join(f'{v:.6f}' for v in reductions)}]%; median={median(reductions):.6f}%")

assert len(jobs) == len(archives) == 36
if args.archive_index:
    with args.archive_index.open("w", encoding="utf-8", newline="") as file:
        writer = csv.writer(file, delimiter="\t", lineterminator="\n")
        writer.writerow(("series", "kind", "archive_session", "job_uid", "archive_bytes",
                         "archive_sha256", "export_manifest_in_repository"))
        writer.writerows(archives)
print("PASS: 36 audit/export/job chains verified; raw archives themselves not rehashed.")
