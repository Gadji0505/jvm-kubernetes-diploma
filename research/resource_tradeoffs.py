"""Decompose the fixed-load comparison into per-container requests and limits."""
from __future__ import annotations

import json
from math import isclose
from statistics import median

from analysis.warmup_statistics import ROOT, require, sha
from research.summarize_core_comparison import read, summarize

SUMMARY = ROOT / "outputs/core-comparison/summary.json"
FIELDS = ("cpu_request_m", "memory_request_mib", "cpu_limit_m", "memory_limit_mib")
CONTROLS = ("direct-static", "direct-random")


def contrast(summary: dict) -> dict:
    index = {}
    jobs = set()
    for arm in summary["campaigns"]:
        key = arm["block"], arm["method"]
        require(key not in index and arm["validation_pass"] and len(arm["windows"]) == 2,
                "Repeated arm or missing validation")
        for w in arm["windows"]:
            require(w["feasible"] and w["job_uid"] and w["job_uid"] not in jobs, "Invalid holdout")
            jobs.add(w["job_uid"])
        x = arm["requests"]
        require(all(type(x[k]) is int and x[k] > 0 for k in FIELDS)
                and x["cpu_request_m"] <= x["cpu_limit_m"]
                and x["memory_request_mib"] <= x["memory_limit_mib"], "Invalid resource envelope")
        score = 0.4 * x["cpu_request_m"] / 1000 + 0.4 * x["memory_request_mib"] / 1024
        require(isclose(score, arm["resource"], rel_tol=1e-12), "Unexpected resource score")
        index[key] = x
    require(set(index) == {(b, m) for b in (1, 2, 3) for m in (*CONTROLS, "bo-hybrid")},
            "Incomplete comparison")
    result = {}
    for control in CONTROLS:
        rows = []
        for b in (1, 2, 3):
            a, c = index[b, "bo-hybrid"], index[b, control]
            delta = {k: a[k] - c[k] for k in FIELDS}
            pct = {k: 100 * delta[k] / c[k] for k in FIELDS}
            rows.append(dict(block=b, delta=delta, change_pct=pct,
                             cpu_contribution=0.4 * delta["cpu_request_m"] / 1000,
                             memory_contribution=0.4 * delta["memory_request_mib"] / 1024))
        result[control] = dict(blocks=rows, median_change_pct={
            k: median(r["change_pct"][k] for r in rows) for k in FIELDS})
    return result


def report() -> dict:
    data = summarize()
    require(data == read(SUMMARY), "Stored summary differs from audited campaigns")
    return dict(direction="BO minus control, per container", source_sha256=sha(SUMMARY),
                comparisons=contrast(data))


if __name__ == "__main__":
    print(json.dumps(report(), indent=2, allow_nan=False))
