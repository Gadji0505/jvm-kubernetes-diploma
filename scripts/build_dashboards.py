"""Generate reproducible Grafana dashboards from explicit, source-scoped PromQL."""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIRECTORY = ROOT / 'infra/monitoring/dashboards'
DIRECT = 'job="target",namespace="jvm-opt",pod=~"$pod",jvm_run_id=~"$jvm"'
CGROUP = 'job="kubelet-cadvisor",namespace="jvm-opt",container="target",pod=~"$pod"'
KSM = 'namespace="jvm-opt",container="target",pod=~"$pod"'
OTLP = 'job="target-otel",k8s_namespace_name="jvm-opt",k8s_pod_name=~"$pod",jvm_run_id=~"$jvm"'


def panel(title: str, unit: str, queries: list[tuple[str, str]], description: str) -> dict:
    return {'type': 'timeseries', 'title': title, 'description': description,
            'datasource': {'type': 'prometheus', 'uid': '$datasource'},
            'fieldConfig': {'defaults': {'unit': unit, 'custom': {'drawStyle': 'line', 'lineWidth': 1,
                'fillOpacity': 8, 'spanNulls': False}}, 'overrides': []},
            'options': {'tooltip': {'mode': 'multi'}, 'legend': {'displayMode': 'list', 'placement': 'bottom'}},
            'targets': [{'refId': chr(65 + i), 'expr': expr, 'legendFormat': legend, 'range': True,
                         'datasource': {'type': 'prometheus', 'uid': '$datasource'}} for i, (expr, legend) in enumerate(queries)]}


def metric(name: str, labels: str = DIRECT) -> str:
    return name + '{' + labels + '}'


def dashboard(uid: str, title: str, panels: list[dict]) -> dict:
    for i, entry in enumerate(panels):
        entry.update(id=i + 1, gridPos={'x': (i % 2) * 12, 'y': (i // 2) * 9, 'w': 12, 'h': 9})
    query_source = {'type': 'prometheus', 'uid': '$datasource'}
    return {'uid': uid, 'title': title, 'tags': ['jvm-opt', 'research'], 'schemaVersion': 39,
            'version': 1, 'editable': False, 'timezone': 'utc', 'refresh': '5s',
            'time': {'from': 'now-15m', 'to': 'now'}, 'panels': panels,
            'templating': {'list': [
                {'name': 'datasource', 'label': 'Prometheus', 'type': 'datasource', 'query': 'prometheus', 'refresh': 1},
                {'name': 'pod', 'label': 'Target Pod', 'type': 'query', 'datasource': query_source,
                 'query': 'label_values(up{job="target",namespace="jvm-opt"},pod)', 'refresh': 1,
                 'includeAll': True, 'allValue': '.*', 'multi': True, 'current': {'text': 'All', 'value': '$__all'}},
                {'name': 'jvm', 'label': 'JVM process', 'type': 'query', 'datasource': query_source,
                 'query': 'label_values(jvm_memory_used_bytes{job="target",namespace="jvm-opt"},jvm_run_id)', 'refresh': 1,
                 'includeAll': True, 'allValue': '.*', 'multi': True, 'current': {'text': 'All', 'value': '$__all'}}]},
            'links': [{'type': 'dashboards', 'tags': ['jvm-opt'], 'title': 'JVM research dashboards', 'asDropdown': True}],
            'annotations': {'list': []}}


def dashboards() -> dict[str, dict]:
    runtime = [
        panel('Heap used / committed / maximum', 'bytes', [
            (f'sum by(pod)({metric("jvm_memory_used_bytes", DIRECT + ",area=\"heap\"")})', '{{pod}} used'),
            (f'sum by(pod)({metric("jvm_memory_committed_bytes", DIRECT + ",area=\"heap\"")})', '{{pod}} committed'),
            (f'sum by(pod)({metric("jvm_memory_max_bytes", DIRECT + ",area=\"heap\"")} > 0)', '{{pod}} max')],
            'Direct JVM metrics. Unknown negative pool maxima are excluded; heap is only part of process memory.'),
        panel('Non-heap used', 'bytes', [(f'sum by(pod)({metric("jvm_memory_used_bytes", DIRECT + ",area=\"nonheap\"")})', '{{pod}}')],
              'Metaspace and code pools; this does not include every native allocation.'),
        panel('Workload allocated bytes / second', 'Bps', [(f'sum by(pod)(rate({metric("workload_allocated_bytes_total")}[1m]))', '{{pod}}')],
              'Counter incremented for the intentional byte[] workload. Not a derivative of heap used and not every JVM allocation.'),
        panel('Recorded GC pause time (ms/s)', 'short', [(f'sum by(pod)(rate({metric("jvm_gc_pause_seconds_sum")}[1m])) * 1000', '{{pod}}')],
              'Milliseconds of recorded GC pauses per second; not CPU consumption or an inferred throughput guarantee.'),
        panel('GC pause p99', 'ms', [(f'histogram_quantile(0.99,sum by(pod,le)(rate({metric("jvm_gc_pause_seconds_bucket")}[1m]))) * 1000', '{{pod}}')],
              'Classic histogram quantile after combining bucket rates. No events produce an undefined gap, not zero.'),
        panel('Workload retained bytes', 'bytes', [(f'{metric("workload_retained_bytes")}', '{{pod}}')],
              'Bounded retained workload store; distinct from total live heap.'),
        panel('Live threads', 'short', [(metric('jvm_threads_live_threads'), '{{pod}}')], 'Actual JVM live thread gauge.'),
        panel('Inflight admitted workload', 'short', [(metric('workload_inflight'), '{{pod}}')], 'Admitted workload only; client-side dropped arrivals require the load-generator journal.')]
    resources = [
        panel('Container CPU usage / request / limit', 'cores', [
            (f'sum by(pod)(rate({metric("container_cpu_usage_seconds_total", CGROUP)}[1m]))', '{{pod}} usage'),
            (metric('kube_pod_container_resource_requests', KSM + ',resource="cpu",unit="core"'), '{{pod}} request'),
            (metric('kube_pod_container_resource_limits', KSM + ',resource="cpu",unit="core"'), '{{pod}} limit')],
              'Usage from cAdvisor; requests/limits from kube-state-metrics. A lower limit alone is not lower consumption.'),
        panel('Container working set / memory request / limit', 'bytes', [
            (metric('container_memory_working_set_bytes', CGROUP), '{{pod}} working set'),
            (metric('kube_pod_container_resource_requests', KSM + ',resource="memory",unit="byte"'), '{{pod}} request'),
            (metric('kube_pod_container_resource_limits', KSM + ',resource="memory",unit="byte"'), '{{pod}} limit')],
              'Working set is a cgroup-derived measure, not heap used or a complete application live set.'),
        panel('CFS throttled periods', 'percent', [
            (f'sum by(pod)(rate({metric("container_cpu_cfs_throttled_periods_total", CGROUP)}[1m])) / sum by(pod)(rate({metric("container_cpu_cfs_periods_total", CGROUP)}[1m])) * 100', '{{pod}}')],
              'Fraction of scheduling periods throttled, not percent of requested CPU lost. Missing/zero denominators remain gaps.'),
        panel('Completed workload / second', 'reqps', [(f'sum by(pod)(rate({metric("workload_requests_completed_total")}[1m]))', '{{pod}}')],
              'Server completions. Offered arrivals and dropped requests are recorded independently by the open-loop generator.'),
        panel('Server workload p95 / p99', 'ms', [
            (f'histogram_quantile(0.95,sum by(pod,le)(rate({metric("workload_duration_seconds_bucket")}[1m]))) * 1000', '{{pod}} p95'),
            (f'histogram_quantile(0.99,sum by(pod,le)(rate({metric("workload_duration_seconds_bucket")}[1m]))) * 1000', '{{pod}} p99')],
              'Server-side admitted workload duration. End-to-end SLOs use independent load-generator latency including failures.'),
        panel('Admission rejections / second', 'reqps', [(f'sum by(pod)(rate({metric("workload_requests_rejected_total")}[1m]))', '{{pod}}')],
              'Admission capacity rejections (HTTP429), not every possible HTTP/network error.'),
        panel('Target container restart count', 'short', [(metric('kube_pod_container_status_restarts_total', KSM), '{{pod}}')],
              'Counter is per Pod UID. Pod replacement starts a different series; consult rollout/optimizer journals for cohort changes.'),
        panel('Target readiness', 'short', [(metric('kube_pod_container_status_ready', KSM), '{{pod}}')],
              'Ready container count per target pod; application HTTP availability must be measured independently.')]
    pipeline = [
        panel('JVM memory by direct / OTLP paths', 'bytes', [
            (f'sum by(jvm_run_id)({metric("jvm_memory_used_bytes", DIRECT + ",area=\"heap\"")})', 'direct {{jvm_run_id}}'),
            (f'sum by(jvm_run_id)({metric("otel_jvm_memory_used_bytes", OTLP + ",area=\"heap\"")})', 'OTLP {{jvm_run_id}}')],
              'Same process identity, different sampling times. Exact equality is not expected.'),
        panel('Source sample age direct / OTLP', 's', [
            (f'time() - max by(jvm_run_id)(timestamp({metric("jvm_memory_used_bytes")}))', 'direct {{jvm_run_id}}'),
            (f'time() - max by(jvm_run_id)(timestamp({metric("otel_jvm_memory_used_bytes", OTLP)}))', 'OTLP {{jvm_run_id}}')],
              'OTLP source timestamps are preserved. Scrape success alone does not prove fresh app data.'),
        panel('Completed workload direct / OTLP', 'reqps', [
            (f'sum by(jvm_run_id)(rate({metric("workload_requests_completed_total")}[1m]))', 'direct {{jvm_run_id}}'),
            (f'sum by(jvm_run_id)(rate({metric("otel_workload_requests_completed_total", OTLP)}[1m]))', 'OTLP {{jvm_run_id}}')],
              'Cumulative counters on both routes; never sum the two routes into a global completion count.'),
        panel('Scrape health by path', 'short', [('up{job=~"target|target-otel|otel-collector"}', '{{job}} {{pod}}')],
              'target-otel up means the gateway was scraped; the source-age and missing-process panels test delivery.'),
        panel('Collector accepted metric points / second', 'ops', [('sum(rate(otelcol_receiver_accepted_metric_points{job="otel-collector"}[1m]))', 'accepted')],
              'Receiver self-telemetry. Verify actual instrument names for the pinned Collector version.'),
        panel('Collector refused metric points / second', 'ops', [('sum(rate(otelcol_receiver_refused_metric_points{job="otel-collector"}[1m]))', 'refused')],
              'Memory-limiter/backpressure losses must remain visible.'),
        panel('Direct JVM processes missing OTLP data', 'short', [
            (f'group by(jvm_run_id)({metric("jvm_memory_used_bytes")}) unless on(jvm_run_id) group by(jvm_run_id)({metric("otel_jvm_memory_used_bytes", OTLP)})', '{{jvm_run_id}}')],
              'Empty means no missing current process. This is deliberately not zero-filled.'),
        panel('Collector resident memory', 'bytes', [('otelcol_process_memory_rss{job="otel-collector"}', '{{pod}}')],
              'Collector overhead is separate from target resource usage and must be fixed across compared methods.')]
    return {'jvm-runtime.json': dashboard('jvm-opt-runtime', 'JVM Research Runtime', runtime),
            'kubernetes-resources.json': dashboard('jvm-opt-resources', 'JVM Research Kubernetes Resources', resources),
            'telemetry-pipeline.json': dashboard('jvm-opt-pipeline', 'JVM Research Telemetry Pipeline', pipeline)}


if __name__ == '__main__':
    DIRECTORY.mkdir(parents=True, exist_ok=True)
    for name, content in dashboards().items():
        (DIRECTORY / name).write_text(json.dumps(content, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    print('Generated 3 dashboards / 24 panels; live query and Grafana rendering still required')
