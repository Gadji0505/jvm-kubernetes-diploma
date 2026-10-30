"""Launch the built Java JAR and verify actual flags, HTTP profiles and metrics."""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import re
import subprocess
import time
import sys
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

ROOT = Path(__file__).resolve().parents[1]


def smoke(java: str, load_generator: bool = False) -> dict[str, object]:
    jar = ROOT / "src/target-service/target/target-service-0.1.0.jar"
    if not jar.is_file():
        raise FileNotFoundError("Run Maven verify before the JAR smoke test")
    work = ROOT / "artifacts/java-smoke"
    work.mkdir(parents=True, exist_ok=True)
    console = work / "console.log"
    command = [java, "-Xms64m", "-Xmx256m", "-XX:+UseG1GC",
               "-Dfile.encoding=UTF-8", "-Xlog:gc*:file=gc.log:time,level,tags",
               "-jar", str(jar), "--server.address=127.0.0.1", "--server.port=0"]
    environment = dict(os.environ)
    environment["JVM_RUN_ID"] = "jar-smoke"
    with console.open("wb") as output:
        process = subprocess.Popen(command, cwd=work, env=environment, stdout=output,
                                   stderr=subprocess.STDOUT,
                                   creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        try:
            deadline = time.monotonic() + 60
            port: int | None = None
            while time.monotonic() < deadline:
                text = console.read_text(encoding="utf-8", errors="replace")
                match = re.search(r"Tomcat started on port (\d+)", text)
                if match:
                    port = int(match.group(1))
                    break
                if process.poll() is not None:
                    raise RuntimeError(f"Java exited during startup: {text[-4000:]}")
                time.sleep(0.1)
            if port is None:
                raise TimeoutError("Java did not report a listening port within 60 seconds")
            base = f"http://127.0.0.1:{port}"

            def get(path: str, method: str = "GET") -> tuple[int, str]:
                # Each thread uses its own opener. Local HTTP must not use a corporate/system proxy.
                opener = build_opener(ProxyHandler({}))
                request = Request(base + path, method=method)
                try:
                    with opener.open(request, timeout=10) as response:
                        return response.status, response.read().decode("utf-8")
                except HTTPError as error:
                    return error.code, error.read().decode("utf-8")

            status, body = get("/configuration")
            config = json.loads(body)
            if status != 200 or config["maximumHeapBytes"] != 256 * 1024 * 1024 or not config["jvmRunId"].startswith("jar-smoke-"):
                raise AssertionError(f"Observed JVM configuration differs from requested flags: {config}")
            if get("/actuator/health/readiness")[0] != 200:
                raise AssertionError("Service is not ready")
            completed: dict[str, int] = {}
            for profile in ("CPU", "ALLOCATION", "MIXED", "RETENTION"):
                path = f"/work?profile={profile}&allocationKib=1024&blockKib=64&cpuIterations=10000"
                if profile == "RETENTION":
                    path += "&retainKib=64"
                with ThreadPoolExecutor(max_workers=4) as executor:
                    results = list(executor.map(lambda _: get(path), range(8)))
                if any(code != 200 for code, _ in results):
                    raise AssertionError(f"Profile {profile} did not serve all requests: {results}")
                parsed = [json.loads(result) for _, result in results]
                expected_bytes = 0 if profile == "CPU" else 1024 * 1024
                if any(result["allocatedBytes"] != expected_bytes for result in parsed):
                    raise AssertionError(f"Profile {profile} returned incorrect allocation count")
                completed[profile] = len(results)
            if get("/work?allocationKib=-1")[0] != 400:
                raise AssertionError("Invalid request was not rejected")
            status, metrics = get("/actuator/prometheus")
            if status != 200 or "jvm_memory_used_bytes" not in metrics or "workload_duration_seconds_bucket" not in metrics:
                raise AssertionError("Prometheus endpoint did not export required metrics")
            if "jvm_gc_pause_seconds_bucket" not in metrics or f'jvm_run_id="{config["jvmRunId"]}"' not in metrics:
                raise AssertionError("GC histogram or actual process identity is absent from JVM metrics")
            for profile in completed:
                match = re.search(r'workload_requests_completed_total\{[^}]*profile="' + profile + r'"[^}]*\}\s+([0-9.Ee+-]+)', metrics)
                if match is None or float(match.group(1)) != completed[profile]:
                    raise AssertionError(f"Prometheus counter for {profile} disagrees with HTTP completions")
            (work / "metrics.prom").write_text(metrics, encoding="utf-8")
            if load_generator:
                from dataclasses import asdict
                sys.path.insert(0, str(ROOT / ".tools/python"))
                sys.path.insert(0, str(ROOT / "src/load-generator"))
                sys.path.insert(0, str(ROOT / "src/optimizer-engine"))
                from jvm_load.runner import RunnerOptions, run_load
                from jvm_load.schedule import TrafficStage
                raw_log = ROOT / "docs/evidence" / ("phase-4-jar-requests-" + uuid.uuid4().hex[:8] + ".jsonl")
                warmup, measured = asyncio.run(run_load(base, [
                    TrafficStage("steady", 1, 20, 20),
                    TrafficStage("burst", 0.5, 80, 80),
                    TrafficStage("recovery", 1, 20, 20),
                ], RunnerOptions(concurrency=8, max_scheduler_lag_s=0.5), raw_log, warmup_s=0.5))
                if warmup is None or measured.scheduled != 80 or measured.succeeded != 80 or measured.dropped:
                    raise AssertionError(f"Open-loop JAR load did not complete its known schedule: {measured}")
                _, after_load = get("/actuator/prometheus")
                match = re.search(r'workload_requests_completed_total\{[^}]*profile="MIXED"[^}]*\}\s+([0-9.Ee+-]+)', after_load)
                if match is None or float(match.group(1)) != 8 + warmup.succeeded + measured.succeeded:
                    raise AssertionError("Open-loop generator and real JVM completion counter disagree")
                load_evidence = {"status": "PASS", "warmup": asdict(warmup), "measured": asdict(measured),
                                 "raw_log": str(raw_log.relative_to(ROOT)), "jvm_counter_verified": True,
                                 "scope": "Real local JVM workload; not an optimizer comparison"}
                (ROOT / "docs/evidence/phase-4-identity-jar-load.json").write_text(
                    json.dumps(load_evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            if get("/retained", "DELETE")[0] != 200:
                raise AssertionError("Retained state could not be cleared")
            gc_log = work / "gc.log"
            if not gc_log.exists() or "Using G1" not in gc_log.read_text(encoding="utf-8"):
                raise AssertionError("Expected G1 GC evidence missing")
            return {"status": "PASS", "jar_sha256": hashlib.sha256(jar.read_bytes()).hexdigest(),
                    "configuration": config, "completed_by_profile": completed,
                    "successful_work_requests": sum(completed.values()), "invalid_request_status": 400,
                    "prometheus_counters_verified": True, "gc_log_verified": True,
                    "scope": "Local JAR integration; no Kubernetes or optimization efficacy claim"}
        finally:
            process.terminate()
            try:
                process.wait(timeout=20)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--java", default="java")
    parser.add_argument("--load-generator", action="store_true")
    args = parser.parse_args()
    result = smoke(args.java, args.load_generator)
    destination = ROOT / "docs/evidence/phase-4-identity-jar.json"
    destination.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
