"""Paired descriptive checks: requests and sampled consumption are different metrics."""
import json
import math
from collections import defaultdict
from statistics import median

from research.summarize_core_comparison import EVIDENCE, ROOT, read, sha

METRICS = ("resource", "cpu_mean_cores", "memory_peak_mib", "heap_peak_mib", "latency_p95_ms")


def paired(values: dict[int, float]) -> dict:
    if len(values) < 3 or not all(math.isfinite(x) for x in values.values()):
        raise ValueError("Need at least three finite block contrasts")
    return dict(blocks={str(k): v for k, v in values.items()}, median=median(values.values()),
                observed_range=[min(values.values()), max(values.values())],
                median_omitting={str(k): median(v for i, v in values.items() if i != k) for k in values})


def describe(campaigns: list[dict], method: str, controls: tuple[str, ...], blocks: int) -> dict:
    index = {}
    seen = set()
    for c in campaigns:
        key = c["block"], c["method"]
        windows = c["windows"]
        if key in index or not c["validation_pass"] or len(windows) != 2:
            raise ValueError("Incomplete or repeated campaign")
        for w in windows:
            if not w["passed"] or not w["job_uid"] or w["job_uid"] in seen:
                raise ValueError("Invalid holdout")
            seen.add(w["job_uid"])
        index[key] = {"resource": c["resource"]}
        for metric in METRICS[1:]:
            values = [w["measurement"][metric] for w in windows]
            if any(not math.isfinite(x) or x <= 0 for x in values):
                raise ValueError("Missing or nonpositive metric")
            index[key][metric] = sum(values) / 2
    expected = {(b, m) for b in range(1, blocks + 1) for m in (method, *controls)}
    if set(index) != expected:
        raise ValueError("Unmatched blocks")
    contrasts = defaultdict(dict)
    for control in controls:
        for metric in METRICS:
            contrasts[control][metric] = paired({
                i: 100 * (index[i, method][metric] / index[i, control][metric] - 1)
                for i in range(1, blocks + 1)})
    return dict(method=method, direction="positive means higher than control",
                block_values=[dict(block=b, method=m, **index[b, m]) for b, m in sorted(index)],
                relative_change_pct=dict(contrasts))


def core() -> dict:
    path = ROOT / "outputs/core-comparison/summary.json"
    summary = read(path)
    campaigns = summary["campaigns"]
    for c in campaigns:
        for w in c["windows"]:
            audit = (EVIDENCE / "core-validation-runtime" / c["session"]
                     / f"window-{w['window']}" / "execution/verification.json")
            if sha(audit) != w["audit_sha256"]:
                raise ValueError("Changed validation record")
            row, = read(audit)["trials"]
            if row["configuration"] != c["requests"] or row["measurement"]["latency_p95_ms"] != w["p95_ms"]:
                raise ValueError("Wrong validation data")
            w.update(measurement=row["measurement"], passed=w["feasible"] and row["keep_candidate"])
    result = describe(campaigns, "bo-hybrid", ("direct-static", "direct-random"), 3)
    result["summary_sha256"] = sha(path)
    return result


if __name__ == "__main__":
    print(json.dumps(core(), indent=2, allow_nan=False))
