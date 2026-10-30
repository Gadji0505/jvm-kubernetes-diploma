"""Real constrained-container checks; remove only the container created here."""
from __future__ import annotations

import json
import subprocess
import time
import uuid
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, build_opener

ROOT = Path(__file__).resolve().parents[1]


def docker(*args: str) -> str:
    result = subprocess.run(["docker", *args], capture_output=True, text=True,
                            encoding="utf-8", errors="replace", timeout=90)
    if result.returncode:
        raise RuntimeError(f"docker {' '.join(args[:2])} failed: {result.stderr[-4000:]}")
    return result.stdout.strip()


def smoke() -> dict[str, object]:
    image = "jvm-opt-target:0.1.0"
    name = "jvm-opt-smoke-" + uuid.uuid4().hex[:12]
    identifier = docker("run", "--detach", "--name", name, "--label", "io.jvm-opt.owner=smoke-docker",
                        "--memory=512m", "--cpus=1", "--pids-limit=128", "--read-only",
                        "--tmpfs", "/tmp:rw,noexec,nosuid,size=64m", "--cap-drop=ALL",
                        "--security-opt=no-new-privileges", "-p", "127.0.0.1::8080",
                        "-e", "JAVA_TOOL_OPTIONS=-Xms64m -Xmx256m -XX:+UseG1GC",
                        "-e", "JVM_RUN_ID=docker-smoke", image)
    if len(identifier) != 64 or any(c not in "0123456789abcdef" for c in identifier):
        raise RuntimeError("Unexpected Docker container identifier")
    try:
        metadata = json.loads(docker("inspect", identifier))[0]
        binding = metadata["NetworkSettings"]["Ports"]["8080/tcp"][0]
        if binding["HostIp"] != "127.0.0.1":
            raise AssertionError("Smoke service exposed beyond loopback")
        base = "http://127.0.0.1:" + binding["HostPort"]
        opener = build_opener(ProxyHandler({}))

        def get(path: str) -> tuple[int, str]:
            try:
                with opener.open(base + path, timeout=5) as response:
                    return response.status, response.read().decode("utf-8")
            except HTTPError as exc:
                return exc.code, exc.read().decode("utf-8")

        deadline = time.monotonic() + 60
        while True:
            try:
                if get("/actuator/health/readiness")[0] == 200:
                    break
            except (URLError, TimeoutError, ConnectionError):
                if docker("inspect", "--format", "{{.State.Running}}", identifier) != "true":
                    raise RuntimeError("Smoke container exited during startup: " + docker("logs", identifier)[-4000:])
            if time.monotonic() >= deadline:
                raise TimeoutError("Container readiness timed out: " + docker("logs", identifier)[-4000:])
            time.sleep(0.2)
        config = json.loads(get("/configuration")[1])
        if config["maximumHeapBytes"] != 268435456 or not config["jvmRunId"].startswith("docker-smoke-"):
            raise AssertionError(f"Container JVM flags were not applied: {config}")
        uid = int(docker("exec", identifier, "id", "-u"))
        if uid == 0:
            raise AssertionError("Container must run as non-root")
        memory_max = int(docker("exec", identifier, "cat", "/sys/fs/cgroup/memory.max"))
        quota, period = map(int, docker("exec", identifier, "cat", "/sys/fs/cgroup/cpu.max").split())
        if memory_max != 512 * 1024 * 1024 or quota / period != 1:
            raise AssertionError("Actual cgroups v2 constraints differ from requested resources")
        for _ in range(8):
            status, body = get("/work?profile=MIXED&allocationKib=1024&cpuIterations=10000")
            if status != 200 or json.loads(body)["allocatedBytes"] != 1024 * 1024:
                raise AssertionError("Constrained-container workload failed")
        status, metrics = get("/actuator/prometheus")
        if status != 200 or f'jvm_run_id="{config["jvmRunId"]}"' not in metrics or "jvm_memory_used_bytes" not in metrics:
            raise AssertionError("Container metrics are not attributed to the correct trial")
        return {"status": "PASS", "image_id": metadata["Image"], "container_id": identifier,
                "non_root_uid": uid, "memory_max_bytes": memory_max, "cpu_quota": quota,
                "cpu_period": period, "configuration": config, "successful_work_requests": 8,
                "cgroups_version": 2, "scope": "Real local Docker runtime; Kubernetes not yet verified"}
    finally:
        inspected = json.loads(docker("inspect", identifier))[0]
        if inspected["Config"]["Labels"].get("io.jvm-opt.owner") != "smoke-docker" or inspected["Name"] != "/" + name:
            raise RuntimeError("Container ownership changed; refusing cleanup")
        docker("rm", "--force", identifier)


if __name__ == "__main__":
    evidence = smoke()
    (ROOT / "docs/evidence/phase-4-identity-docker.json").write_text(
        json.dumps(evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(evidence, ensure_ascii=False, indent=2))
