"""Independently verify and replay local search exports before archiving compact evidence."""
import argparse
import json
import tarfile
from pathlib import Path

from analysis.warmup_statistics import ROOT, sha
from research.replay_http_traces import compare, replay, require
from research.summarize_extended import PINS, summarize
from research.verify_defense_archives import verify


def check(study: str, root: Path, archives: Path) -> list[dict]:
    search = root / "search"
    summary = summarize(study, search, root / "validation")
    result = []
    previous = None
    plan = json.loads((root / "plan/plan.json").read_bytes())
    require(sha(root / "plan/plan.json") == PINS[study][0], "Local plan mismatch")
    for index, campaign in enumerate(summary["campaigns"]):
        name = campaign["session"]
        require(name == plan["arms"][index]["session"], "Gap in search history")
        folder = search / name
        intent = json.loads((folder / "launch-intent.json").read_bytes())
        require(intent["session"] == name and intent["name"] == "jvm-" + name
                and intent["manifest_sha256"] == sha(search / (name + ".job.json"))
                and intent["fresh_cohort_sha256"] == sha(folder / "initialization-proof.json"),
                "Launch receipt differs")
        if previous is None:
            require(intent["initial_policy_sha256"] == sha(root / "initial-policy.json"), "Initial policy changed")
        else:
            require(intent["predecessor_audit_sha256"] == previous, "Broken search chain")
        previous = campaign["search"]["audit_sha256"]
        audit = json.loads((folder / "verification.json").read_bytes())
        manifest = json.loads((folder / "export-manifest.json").read_bytes())
        archive = next((p for p in archives.rglob("*.tar.gz") if p.stat().st_size == manifest["archive_bytes"]
                        and sha(p) == manifest["archive_sha256"]), None)
        if archive is None:
            raise FileNotFoundError(name)
        files = verify(archive, manifest)
        trials = {row["trial"]: row for row in audit["trials"]}
        totals = dict(scheduled=0, succeeded=0, failed=0, dropped=0)
        with tarfile.open(archive, "r|gz") as stream:
            for member in stream:
                if not member.name.endswith(".requests.jsonl"):
                    continue
                number = int(Path(member.name).name.split("-")[1])
                row = trials.pop(number)
                with stream.extractfile(member) as trace:
                    _, stats = replay(trace)
                if row["traffic"] is not None:
                    compare(stats, row["traffic"])
                else:
                    require(row["failure"] is not None, "Missing traffic audit")
                for key in totals:
                    totals[key] += stats["measure"][key]
        require(not trials, "Missing HTTP trace, inspect technical failures")
        unique = {tuple(sorted(t["configuration"].items())) for t in audit["trials"]}
        result.append(dict(session=name, files=files, archive_bytes=manifest["archive_bytes"],
                           archive_sha256=manifest["archive_sha256"], attempts=campaign["attempts"],
                           unique_configurations=len(unique), measured=totals))
    require(bool(result), "No audited campaigns")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("study", choices=("axis-repeat", "bo-search"))
    args = parser.parse_args()
    runtime = ROOT / "artifacts/runtime"
    print(json.dumps(check(args.study, runtime / args.study, runtime / "exports"), indent=2))
