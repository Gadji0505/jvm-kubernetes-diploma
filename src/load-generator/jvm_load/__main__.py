"""Run a JSON traffic scenario and persist a complete, non-overwriting raw log."""
from __future__ import annotations

import argparse
import asyncio
import json
from dataclasses import asdict
from pathlib import Path
from typing import cast

from jvm_optimizer.journal import mapping
from .runner import RunnerOptions, run_load
from .schedule import TrafficStage


def main() -> None:
    parser = argparse.ArgumentParser(description="Open-loop JVM target-service load generator")
    parser.add_argument("--url", default="http://127.0.0.1:8080")
    parser.add_argument("--scenario", type=Path, required=True)
    parser.add_argument("--raw-log", type=Path, required=True)
    parser.add_argument("--concurrency", type=int, default=32)
    parser.add_argument("--timeout", type=float, default=5.0)
    parser.add_argument("--max-lag", type=float, default=0.05)
    parser.add_argument("--seed", type=int, default=17)
    parser.add_argument("--arrival-process", choices=("deterministic", "poisson"), default="deterministic")
    args = parser.parse_args()
    scenario = mapping(json.loads(args.scenario.read_text(encoding="utf-8")), "scenario")
    if set(scenario) != {"warmup_s", "stages"} or not isinstance(scenario["stages"], list):
        raise ValueError("Scenario requires exactly warmup_s and stages")
    values = cast(list[object], scenario["stages"])
    stages = [TrafficStage.from_dict(mapping(value, "stage")) for value in values]
    options = RunnerOptions(concurrency=args.concurrency, timeout_s=args.timeout,
                            max_scheduler_lag_s=args.max_lag, seed=args.seed,
                            arrival_process=args.arrival_process)
    destination = args.raw_log.with_suffix(".summary.json")
    if destination.exists():
        raise FileExistsError(f"Summary already exists: {destination}")
    warmup, summary = asyncio.run(run_load(args.url, stages, options, args.raw_log,
                                           warmup_s=cast(float, scenario["warmup_s"])))
    result = {"warmup": asdict(warmup) if warmup else None, "measured": asdict(summary)}
    with destination.open("x", encoding="utf-8", newline="\n") as output:
        output.write(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2) + "\n")
    print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))


if __name__ == "__main__":
    main()
