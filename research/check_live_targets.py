"""Read-only post-restart check for the existing kind-jvm-opt lab."""
import json
import math
import time
from datetime import datetime, timezone
from urllib.parse import quote

from scripts.smoke_kubernetes_writes import kubectl
from jvm_optimizer.kubernetes import ContainerResources

AS = "--as=system:serviceaccount:jvm-opt:jvm-optimizer"
SELECTOR = "app.kubernetes.io/instance=jvm-platform,app.kubernetes.io/name=jvm-target"


def read(*args):
    return json.loads(kubectl(AS, *args))


def cohort():
    result = {}
    for pod in read("get", "pods", "-n", "jvm-opt", "-l", SELECTOR, "-o", "json")["items"]:
        meta = pod["metadata"]
        status, = [c for c in pod["status"]["containerStatuses"] if c["name"] == "target"]
        spec, = [c for c in pod["spec"]["containers"] if c["name"] == "target"]
        resources = ContainerResources.parse(spec["resources"])
        if (not status["ready"] or meta.get("deletionTimestamp") or pod["status"]["phase"] != "Running"
                or resources != ContainerResources.parse(status["resources"])):
            raise ValueError("Target not stable or resource resize incomplete")
        proxy = f"/api/v1/namespaces/jvm-opt/pods/{meta['name']}:8080/proxy/"
        if read("get", "--raw", proxy + "actuator/health/readiness")["status"] != "UP":
            raise ValueError("Readiness failed")
        jvm = read("get", "--raw", proxy + "configuration")
        if not jvm["memoryEvents"]["available"] or not jvm["javaVersion"].startswith("21."):
            raise ValueError("Missing cgroup events or unexpected Java version")
        result[meta["name"]] = dict(uid=meta["uid"], run=jvm["jvmRunId"],
            restarts=status["restartCount"], java=jvm["javaVersion"], resources=resources.to_api(),
            heap_bytes=[jvm["initialHeapBytes"], jvm["maximumHeapBytes"]])
    if len(result) != 2 or len({p["run"] for p in result.values()}) != 2:
        raise ValueError("Expected two distinct JVMs")
    return result


def verify(pods, samples, now):
    ages = {}
    for sample in samples:
        labels = sample["metric"]
        name = labels["pod"]
        if (name not in pods or labels["pod_uid"] != pods[name]["uid"]
                or labels["jvm_run_id"] != pods[name]["run"]):
            raise ValueError("Foreign pod or JVM")
        age = now - float(sample["value"][1])
        if not math.isfinite(age) or not 0 <= age <= 30:
            raise ValueError("Stale or future sample")
        ages[name] = max(age, ages.get(name, 0))
    if not pods or set(ages) != set(pods):
        raise ValueError("Missing target")
    return ages


def check():
    before = cohort()
    expr = 'timestamp(jvm_memory_used_bytes{namespace="jvm-opt",job="target",area="heap"})'
    url = "/api/v1/namespaces/monitoring/services/jvm-monitoring-prometheus:9090/proxy/api/v1/query?query="
    response = json.loads(kubectl("get", "--raw", url + quote(expr, safe="")))
    if response["status"] != "success" or response.get("warnings"):
        raise ValueError("Incomplete Prometheus response")
    now = time.time()
    samples = response["data"]["result"]
    ages = verify(before, samples, now)
    if cohort() != before:
        raise ValueError("Targets changed during check")
    return dict(status="PASS_READ_ONLY", at=datetime.fromtimestamp(now, timezone.utc).isoformat(),
        context="kind-jvm-opt", pod_access=AS, prometheus_access="kubeconfig user",
        targets=before, query=expr, max_age_seconds=ages, samples=samples)


if __name__ == "__main__":
    print(json.dumps(check(), indent=2))
