"""Descriptive re-scoring only. No new search, SLO certification or selection."""
import hashlib
import json
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parents[1]
SUMMARY = ROOT / "outputs/core-comparison/summary.json"
METHODS = ("direct-static", "direct-random", "bo-hybrid")


def score(row: dict, cpu_share: float) -> float:
    if not 0 <= cpu_share <= 1:
        raise ValueError("Invalid weight")
    cfg = row["requests"]
    return 0.8 * (cpu_share * cfg["cpu_request_m"] / 1000
                  + (1 - cpu_share) * cfg["memory_request_mib"] / 1024)


def sensitivity(raw: bytes) -> dict:
    rows = json.loads(raw)["campaigns"]
    by_key = {(r["block"], r["method"]): r for r in rows}
    keys = {(b, m) for b in (1, 2, 3) for m in METHODS}
    if len(rows) != len(keys) or set(by_key) != keys:
        raise ValueError("Expected three complete blocks")
    jobs = set()
    for r in rows:
        if not r["validation_pass"] or len(r["windows"]) != 2 or abs(score(r, .5) - r["resource"]) > 1e-10:
            raise ValueError("Unexpected baseline or incomplete validation")
        for w in r["windows"]:
            if not w["feasible"] or w["job_uid"] in jobs or not 0 < w["p95_ms"] <= 200:
                raise ValueError("Invalid holdout")
            jobs.add(w["job_uid"])
    comparisons = []
    for weight in (0, .25, .5, .75, 1):
        for control in METHODS[:2]:
            changes = [100 * (1 - score(by_key[b, METHODS[2]], weight)
                              / score(by_key[b, control], weight)) for b in (1, 2, 3)]
            comparisons.append(dict(cpu_share=weight, control=control,
                                    reductions_pct=[round(x, 6) for x in changes],
                                    median_pct=round(median(changes), 6)))
    counts = {}
    for threshold in (5.25, 5.3, 5.35, 5.4, 10, 200):
        counts[str(threshold)] = {
            m: sum(w["p95_ms"] <= threshold for r in rows if r["method"] == m for w in r["windows"])
            for m in METHODS}
    return dict(scope="fixed selected configurations only", source_sha256=hashlib.sha256(raw).hexdigest(),
                comparisons=comparisons, passing_windows_out_of_six_by_p95_ms=counts)


if __name__ == "__main__":
    SUMMARY.with_name("sensitivity.json").write_bytes(
        (json.dumps(sensitivity(SUMMARY.read_bytes()), indent=2) + "\n").encode())
