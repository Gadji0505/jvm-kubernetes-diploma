"""Verify the adapter against real Prometheus scraping the actual Java container."""
from __future__ import annotations

import asyncio
import json
import sys
import time
import uuid
from dataclasses import asdict
from pathlib import Path

from smoke_docker import docker

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / ".tools/python"))
sys.path.insert(0, str(ROOT / "src/optimizer-engine"))
sys.path.insert(0, str(ROOT / "src/load-generator"))
import aiohttp
from jvm_load.runner import RunnerOptions, run_load
from jvm_load.schedule import TrafficStage
from jvm_optimizer.prometheus import ClientOptions, PrometheusClient


def mapped_url(identifier: str, port: str) -> str:
    metadata = json.loads(docker("inspect", identifier))[0]
    binding = metadata["NetworkSettings"]["Ports"][port + "/tcp"][0]
    if binding["HostIp"] != "127.0.0.1":
        raise AssertionError("Verification endpoint must be bound to loopback")
    return "http://127.0.0.1:" + binding["HostPort"]


async def verify(prometheus_url: str, target_url: str, raw: Path) -> dict[str, object]:
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=2), trust_env=False) as session:
        for url in (target_url + "/actuator/health/readiness", prometheus_url + "/-/ready"):
            deadline = time.perf_counter() + 60
            while True:
                try:
                    async with session.get(url) as response:
                        await response.read()
                        if response.status == 200:
                            break
                except (aiohttp.ClientError, TimeoutError):
                    if time.perf_counter() >= deadline:
                        raise TimeoutError("Live verification endpoint did not become ready")
                if time.perf_counter() >= deadline:
                    raise TimeoutError("Live verification readiness deadline exceeded")
                await asyncio.sleep(0.2)
    async with PrometheusClient(prometheus_url, ClientOptions(backoff_s=0.1)) as client:
        deadline = time.perf_counter() + 20
        while True:
            up = await client.query('up{job="target"}')
            if up.series and up.series[0].samples[0].value == 1:
                break
            if time.perf_counter() >= deadline:
                raise AssertionError("Prometheus did not discover and scrape the actual target")
            await asyncio.sleep(0.5)
        warmup, measured = await run_load(target_url, [TrafficStage("prometheus-live", 2, 30, 30)],
                                           RunnerOptions(concurrency=8, max_scheduler_lag_s=0.5), raw, warmup_s=1)
        if warmup is None or measured.succeeded != 60 or measured.failed or measured.dropped:
            raise AssertionError("Actual Java workload did not complete the planned arrivals")
        expected = warmup.succeeded + measured.succeeded
        deadline = time.perf_counter() + 15
        while True:
            counter = await client.query('sum(workload_requests_completed_total{profile="MIXED"})')
            if counter.series and counter.series[0].samples[0].value == expected:
                break
            if time.perf_counter() >= deadline:
                raise AssertionError("Scraped completion counter does not match real load generator results")
            await asyncio.sleep(0.5)
        heap = await client.query('jvm_memory_used_bytes{area="heap"}')
        age = await client.query('time() - timestamp(jvm_memory_used_bytes{area="heap"})')
        history = await client.query_range('sum(workload_requests_completed_total{profile="MIXED"})',
                                           measured.started_at, time.time(), 1)
        if not heap.series or sum(s.samples[0].value for s in heap.series) <= 0:
            raise AssertionError("No actual JVM heap measurements were scraped")
        if not age.series or max(s.samples[0].value for s in age.series) > 5:
            raise AssertionError("Live JVM series are stale")
        if not history.series or len(history.series[0].samples) < 2:
            raise AssertionError("Range API did not return the real counter timeline")
        build = await client.query("prometheus_build_info")
        if not build.series:
            raise AssertionError("Prometheus self-scrape build information is missing")
        return {"status": "PASS", "prometheus_version": build.series[0].label("version"),
                "scrape_up": 1, "jvm_heap_series": len(heap.series), "observed_completed_requests": expected,
                "maximum_sample_age_s": max(s.samples[0].value for s in age.series),
                "range_points": len(history.series[0].samples), "load": asdict(measured),
                "raw_log": str(raw.relative_to(ROOT)),
                "scope": "Real Prometheus HTTP API and actual JVM/container; Kubernetes pending"}


def main() -> None:
    suffix = uuid.uuid4().hex[:10]
    network = "jvm-opt-prom-" + suffix
    owner = "smoke-prometheus-" + suffix
    created: list[str] = []
    work = ROOT / "artifacts/runtime"
    work.mkdir(parents=True, exist_ok=True)
    config = work / (network + ".yml")
    config.write_text(
        "global:\n  scrape_interval: 2s\n  evaluation_interval: 2s\nscrape_configs:\n"
        "  - job_name: target\n    metrics_path: /actuator/prometheus\n"
        "    static_configs:\n      - targets: ['target:8080']\n"
        "  - job_name: prometheus\n    static_configs:\n      - targets: ['localhost:9090']\n", encoding="utf-8")
    docker("network", "create", "--label", "io.jvm-opt.owner=" + owner, network)
    try:
        target = docker("run", "--detach", "--name", network + "-target", "--network", network,
                        "--network-alias", "target", "--label", "io.jvm-opt.owner=" + owner,
                        "--memory=512m", "--cpus=1", "--pids-limit=128", "--read-only",
                        "--tmpfs", "/tmp:rw,noexec,nosuid,size=64m", "--cap-drop=ALL",
                        "--security-opt=no-new-privileges", "-p", "127.0.0.1::8080",
                        "-e", "JAVA_TOOL_OPTIONS=-Xms64m -Xmx256m -XX:+UseG1GC",
                        "-e", "JVM_RUN_ID=prometheus-smoke", "jvm-opt-target:0.1.0")
        created.append(target)
        prometheus = docker("run", "--detach", "--name", network + "-server", "--network", network,
                            "--label", "io.jvm-opt.owner=" + owner, "--memory=512m", "--cpus=0.5",
                            "--pids-limit=128", "--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges",
                            "--tmpfs", "/prometheus:rw,size=128m,uid=65534,gid=65534",
                            "--mount", f"type=bind,source={config},target=/etc/prometheus/prometheus.yml,readonly",
                            "-p", "127.0.0.1::9090", "prom/prometheus:v3.15.0@sha256:efd719c99d83b060d9daefdcf00360461adf279f45ef5391f8d111892118753e",
                            "--config.file=/etc/prometheus/prometheus.yml", "--storage.tsdb.path=/prometheus",
                            "--storage.tsdb.retention.time=1h")
        created.append(prometheus)
        raw = ROOT / "docs/evidence" / ("phase-4-prometheus-requests-" + suffix + ".jsonl")
        evidence = asyncio.run(verify(mapped_url(prometheus, "9090"), mapped_url(target, "8080"), raw))
        evidence["prometheus_image_id"] = json.loads(docker("inspect", prometheus))[0]["Image"]
        (ROOT / "docs/evidence/phase-4-identity-prometheus.json").write_text(
            json.dumps(evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(evidence, ensure_ascii=False, indent=2))
    finally:
        for identifier in reversed(created):
            meta = json.loads(docker("inspect", identifier))[0]
            if meta["Config"]["Labels"].get("io.jvm-opt.owner") != owner:
                raise RuntimeError("Refusing to remove a container without this run's ownership label")
            docker("rm", "--force", identifier)
        meta = json.loads(docker("network", "inspect", network))[0]
        if meta["Labels"].get("io.jvm-opt.owner") != owner:
            raise RuntimeError("Refusing to remove an unowned network")
        docker("network", "rm", network)


if __name__ == "__main__":
    main()
