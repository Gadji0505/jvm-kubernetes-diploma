"""Independent replay of search and holdout HTTP traces, without extraction."""
import argparse
import csv
import hashlib
import json
import math
import statistics
import tarfile
from pathlib import Path

from research.verify_defense_archives import INDEX, ROOT, digest


def require(condition, detail):
    if not condition:
        raise ValueError(detail)


def replay(stream):
    header = json.loads(stream.readline())
    stage, = header["stages"]
    require(header["kind"] == "header" and header["schema"] == 1
            and header["options"]["arrival_process"] == "deterministic"
            and header["warmup_s"] == 160 and stage["duration_s"] == 120
            and stage["start_rps"] == stage["end_rps"] == 250
            and stage["profile"] == "CPU" and stage["cpu_iterations"] == 2000000,
            "Unexpected workload")
    summaries = {}
    for phase, count in (("warmup", 40000), ("measure", 30000)):
        seen = bytearray(count)
        values = []
        successes = 0
        anchor = None
        for _ in range(count):
            event = json.loads(stream.readline())
            seq = event["sequence"]
            require(event["kind"] == "request" and event["phase"] == phase
                    and type(seq) is int and 0 <= seq < count and not seen[seq], "Invalid phase or sequence")
            seen[seq] = 1
            scheduled, started, end = event["scheduled_at"], event["started_at"], event["finished_at"]
            if anchor is None:
                anchor = scheduled - seq / 250
            # Epoch times have sub-microsecond rounding relative to monotonic deltas.
            require(abs(scheduled - anchor - seq / 250) <= 1e-6 and end >= scheduled, "Bad schedule")
            status, outcome, latency = event["status"], event["outcome"], event["latency_ms"]
            if started is None:
                require(outcome in ("dropped_late", "dropped_concurrency")
                        and latency is None and status is None, "Bad drop")
                continue
            require(scheduled <= started <= end and math.isfinite(latency)
                    and abs(latency - (end - scheduled) * 1000) <= .001, "Bad latency")
            require((outcome == "success" and type(status) is int and 200 <= status < 300)
                    or (outcome == "http_error" and type(status) is int and not 200 <= status < 300)
                    or outcome in ("timeout", "transport_error", "response_too_large"), "Bad outcome")
            values.append(latency)
            successes += outcome == "success"
        percentiles = statistics.quantiles(values, n=100, method="inclusive")
        summaries[phase] = dict(scheduled=count, started=len(values), succeeded=successes,
                                failed=len(values)-successes, dropped=count-len(values),
                                p95_ms=percentiles[94], p99_ms=percentiles[98])
    footer = json.loads(stream.readline())
    require(footer["kind"] == "summary" and footer["warmup"]["drain_end_at"] <= footer["measured"]["started_at"],
            "Invalid summary or overlapping phases")
    compare(summaries, {"warmup": footer["warmup"], "measure": footer["measured"]})
    require(not stream.read(1), "Extra trace data")
    return header["options"]["seed"], summaries


def compare(actual, expected):
    for phase, summary in actual.items():
        for key, value in summary.items():
            tolerance = 1e-9 if key.endswith("_ms") else 0
            require(abs(value - expected[phase][key]) <= tolerance, f"{phase} {key} mismatch")


def run(folder):
    with INDEX.open(encoding="utf-8") as file:
        rows = list(csv.DictReader(file, delimiter="\t"))
    paths = {}
    for path in folder.rglob("*.tar.gz"):
        paths.setdefault(path.stat().st_size, []).append(path)
    output = []
    for series, key, n in (("core-comparison", "campaigns", 9), ("axis-pilot", "results", 3)):
        report = json.loads((ROOT / "outputs" / series / "summary.json").read_bytes())
        windows = {w["job_uid"]: w for item in report[key] for w in item["windows"]}
        require(len(windows) == n * 2, "Invalid holdout count")
        for row in rows:
            if row["series"] != series:
                continue
            uid = row["job_uid"]
            manifest = ROOT / row["export_manifest_in_repository"]
            audit = manifest.parent / "verification.json"
            trials = json.loads(audit.read_bytes())["trials"]
            holdout = row["kind"] == "holdout"
            window = windows.pop(uid) if holdout else None
            if window:
                require(window["archive_sha256"] == row["archive_sha256"]
                        and window["audit_sha256"] == hashlib.sha256(audit.read_bytes()).hexdigest(),
                        "Wrong evidence")
            for path in paths[int(row["archive_bytes"])]:
                with path.open("rb") as stream:
                    if digest(stream) == row["archive_sha256"]:
                        break
            else:
                raise FileNotFoundError(row["archive_session"])
            pending = {t["trial"]: t for t in trials}
            require(len(pending) == len(trials) == (1 if holdout else (12 if n == 9 else 4)), "Trial count")
            with tarfile.open(path, "r|gz") as archive:
                for member in archive:
                    if not member.name.endswith(".requests.jsonl"):
                        continue
                    number = int(Path(member.name).name.split("-")[1])
                    trial = pending.pop(number)
                    with archive.extractfile(member) as trace:
                        seed, stats = replay(trace)
                    if trial["failure"] is None:
                        compare(stats, trial["traffic"])
                    else:
                        require(not holdout and trial["failure"] == "trial_error:TelemetryError",
                                "Unexpected trial failure")
                    if window:
                        measured = stats["measure"]
                        require(seed == window["seed"] and measured["scheduled"] == window["scheduled"]
                                and measured["succeeded"] == window["succeeded"]
                                and abs(measured["p95_ms"] - window["p95_ms"]) <= 1e-9, "Summary mismatch")
                    output.append(dict(series=series, kind=row["kind"], session=row["archive_session"],
                                       trial=number, failure=trial["failure"], seed=seed, **stats))
            require(not pending, "Missing trace")
        require(not windows, "Missing window")
    require(len(rows) == len({r["job_uid"] for r in rows}) == 36 and len(output) == 144
            and sum(x["failure"] is not None for x in output) == 4, "Incomplete replay")
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    print(json.dumps(run(args.folder), indent=2, allow_nan=False))
