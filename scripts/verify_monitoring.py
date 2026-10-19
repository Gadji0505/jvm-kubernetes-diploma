"""Provision source-scoped dashboards and verify live JVM OTLP attribution and every PromQL query."""
from __future__ import annotations

import asyncio
import base64
from contextlib import ExitStack
from dataclasses import asdict
import json
import math
import subprocess
import sys
import time
from urllib.parse import urlencode
from urllib.request import ProxyHandler, Request, build_opener
import uuid

from vpa_environment import ROOT, KUBECTL, kubectl, owned_cluster
from build_dashboards import dashboards, DIRECTORY
from run_kubernetes_smoke import free_port, stop
from smoke_cohort_actuation import REF, ready
from jvm_optimizer.kubernetes import KubernetesClient, RuntimeReader
from jvm_optimizer.prometheus import PrometheusClient


async def verify_identity(prometheus_url, server, ca, token, report):
    async with KubernetesClient(server, ca_file=ca, token_file=token) as kube, PrometheusClient(prometheus_url) as prom:
        reader = RuntimeReader(kube, REF)
        before = await ready(reader)
        report['runtime_before'] = asdict(before)
        initial_counts = await prom.query('sum by(jvm_run_id)(workload_requests_completed_total{job="target",namespace="jvm-opt"})')
        required_counts = {}
        for pod in before.pods:
            values = [s.samples[0].value for s in initial_counts.series if s.label('jvm_run_id') == pod.identity.jvm_run_id]
            if len(values) != 1:
                raise AssertionError('Initial workload counters are missing or ambiguous')
            required_counts[pod.identity.jvm_run_id] = values[0] + 24
        report['required_workload_counts'] = required_counts
        for pod in before.pods:
            for _ in range(24):
                await kube.get(f'/api/v1/namespaces/jvm-opt/pods/{pod.identity.name}:8080/proxy/work',
                               {'profile': 'ALLOCATION', 'allocationKib': '8192'})
        deadline = time.monotonic() + 60
        while True:
            direct = await prom.query('jvm_memory_used_bytes{job="target",namespace="jvm-opt"}')
            otlp = await prom.query('otel_jvm_memory_used_bytes{job="target-otel",k8s_namespace_name="jvm-opt"}')
            delivered = await prom.query('sum by(jvm_run_id)(otel_workload_requests_completed_total{job="target-otel",k8s_namespace_name="jvm-opt"})')
            complete = True
            for pod in before.pods:
                identity = pod.identity
                direct_series = [s for s in direct.series if s.label('jvm_run_id') == identity.jvm_run_id]
                otlp_series = [s for s in otlp.series if s.label('jvm_run_id') == identity.jvm_run_id]
                complete = complete and bool(direct_series) and bool(otlp_series)
                counter = [s.samples[0].value for s in delivered.series if s.label('jvm_run_id') == identity.jvm_run_id]
                complete = complete and len(counter) == 1 and counter[0] >= required_counts[identity.jvm_run_id]
                for series in direct_series:
                    if series.label('pod_uid') != identity.uid or series.label('pod') != identity.name:
                        raise AssertionError('Direct metrics attribution differs from actual runtime')
                for series in otlp_series:
                    if (series.label('k8s_pod_uid') != identity.uid or series.label('k8s_pod_name') != identity.name
                            or series.label('exported_instance') != identity.jvm_run_id):
                        raise AssertionError('OTLP data/resource/instance attributes differ from actual JVM process')
            if complete:
                break
            if time.monotonic() >= deadline:
                raise TimeoutError('Not every actual Pod/JVM is visible on both metrics paths')
            await asyncio.sleep(1)
        report['direct_metrics'], report['otlp_metrics'] = asdict(direct), asdict(otlp)
        ages = []
        for pod in before.pods:
            selector = '{job="target-otel",jvm_run_id="' + pod.identity.jvm_run_id + '"}'
            age = await prom.query('time() - timestamp(otel_jvm_memory_used_bytes' + selector + ')')
            if not age.series or any(not -2 <= sample.value <= 15 for series in age.series for sample in series.samples):
                raise AssertionError('OTLP source timestamps are missing or stale')
            counts = await prom.query('sum(otel_workload_requests_completed_total' + selector + ')')
            if len(counts.series) != 1 or counts.series[0].samples[0].value < required_counts[pod.identity.jvm_run_id]:
                raise AssertionError('Actual workload did not reach OTLP counter')
            ages.append({'jvm_run_id': pod.identity.jvm_run_id, 'age': asdict(age), 'completed': asdict(counts)})
        after = await ready(reader)
        before.window_to(after)
        report['runtime_after'], report['source_ages'] = asdict(after), ages


def main() -> None:
    owned_cluster()
    run_id = uuid.uuid4().hex[:12]
    evidence = ROOT / 'docs/evidence'
    report = {'status': 'STARTED', 'run_id': run_id, 'started_at': time.time(),
              'scope': 'Functional runtime/metrics/dashboard validation; Pod proxy traffic is not a service performance experiment'}
    ca, token = (ROOT / f'artifacts/runtime/monitoring-{kind}-{run_id}.{suffix}' for kind, suffix in [('ca', 'crt'), ('token', 'txt')])
    opener = build_opener(ProxyHandler({}))
    children = []

    def get_json(url, headers=None):
        with opener.open(Request(url, headers=headers or {}), timeout=15) as response:
            return json.loads(response.read(8 * 1024 * 1024))

    with ExitStack() as stack:
        try:
            ports = [free_port(), free_port()]
            while ports[0] == ports[1]:
                ports[1] = free_port()
            urls = {}
            for key, service, remote, port in [('prometheus', 'jvm-monitoring-prometheus', 9090, ports[0]),
                                                ('grafana', 'jvm-monitoring-grafana', 80, ports[1])]:
                log = stack.enter_context((evidence / f'phase-5-monitoring-forward-{key}-{run_id}.txt').open('xb'))
                child = subprocess.Popen(KUBECTL + ['-n', 'monitoring', 'port-forward', 'service/' + service,
                    f'{port}:{remote}', '--address=127.0.0.1'], stdout=log, stderr=subprocess.STDOUT,
                    creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0)
                stack.callback(stop, child)
                children.append(child)
                urls[key] = f'http://127.0.0.1:{port}'
                deadline = time.monotonic() + 45
                while True:
                    if child.poll() is not None:
                        raise RuntimeError(key + ' transport exited')
                    try:
                        get_json(urls[key] + ('/api/v1/status/buildinfo' if key == 'prometheus' else '/api/health'))
                        break
                    except (OSError, TimeoutError, ValueError):
                        if time.monotonic() >= deadline:
                            raise TimeoutError(key + ' did not become ready')
                        time.sleep(0.2)
            report['transport_pids'] = [p.pid for p in children]
            config = json.loads(kubectl('config', 'view', '--raw', '--minify', '-o', 'json'))['clusters'][0]['cluster']
            ca.write_bytes(base64.b64decode(config['certificate-authority-data'], validate=True))
            token.write_text(kubectl('create', 'token', 'jvm-optimizer', '-n', REF.namespace, '--duration=10m').strip(), encoding='utf-8')
            asyncio.run(verify_identity(urls['prometheus'], config['server'], ca, token, report))
            print('Every actual Pod/JVM has matching direct and OTLP identity, fresh source timestamps and workload counts', flush=True)
            sources = dashboards()
            DIRECTORY.mkdir(parents=True, exist_ok=True)
            data = {}
            for name, content in sources.items():
                raw = json.dumps(content, indent=2, ensure_ascii=False) + '\n'
                (DIRECTORY / name).write_text(raw, encoding='utf-8')
                data[name] = raw
            manifest = {'apiVersion': 'v1', 'kind': 'ConfigMap', 'metadata': {'name': 'jvm-opt-dashboards',
                         'namespace': 'monitoring', 'labels': {'grafana_dashboard': '1'}}, 'data': data}
            kubectl('apply', '--server-side', '--field-manager=jvm-dashboard-installer', '-f', '-', stdin=json.dumps(manifest))
            secret = json.loads(kubectl('get', 'secret', 'jvm-monitoring-grafana', '-n', 'monitoring', '-o', 'json'))['data']
            credentials = base64.b64decode(secret['admin-user']) + b':' + base64.b64decode(secret['admin-password'])
            authorization = {'Authorization': 'Basic ' + base64.b64encode(credentials).decode('ascii')}
            # Auth is attached only to this known Grafana origin; never to Prometheus/evidence.
            def grafana(path):
                return get_json(urls['grafana'] + path, authorization)
            deadline = time.monotonic() + 90
            expected = {d['uid'] for d in sources.values()}
            def signature(dashboard):
                return [(p['title'], p['fieldConfig']['defaults']['unit'], [t['expr'] for t in p['targets']])
                        for p in dashboard['panels']]
            while True:
                found = grafana('/api/search?type=dash-db&tag=jvm-opt')
                if expected <= {item['uid'] for item in found}:
                    actual_dashboards = [grafana('/api/dashboards/uid/' + uid) for uid in sorted(expected)]
                    desired = {d['uid']: signature(d) for d in sources.values()}
                    if all(signature(item['dashboard']) == desired[item['dashboard']['uid']] for item in actual_dashboards):
                        break
                if time.monotonic() >= deadline:
                    raise TimeoutError('Grafana sidecar did not provision all research dashboards')
                time.sleep(2)
            report['grafana_dashboards'] = actual_dashboards
            report['datasources'] = [{k: v for k, v in ds.items() if k in ('uid', 'name', 'type', 'url')}
                                     for ds in grafana('/api/datasources') if ds['type'] == 'prometheus']
            report['queries'] = []
            for content in sources.values():
                for panel in content['panels']:
                    for target in panel['targets']:
                        expression = target['expr'].replace('$pod', '.*').replace('$jvm', '.*')
                        result = get_json(urls['prometheus'] + '/api/v1/query?' + urlencode({'query': expression}))
                        if result.get('status') != 'success' or result.get('warnings'):
                            raise AssertionError('Dashboard PromQL failed or produced warnings: ' + panel['title'])
                        report['queries'].append({'dashboard': content['uid'], 'panel': panel['title'],
                            'expression': expression, 'result': result})
            report['status'] = 'PASS'
            print('PASS 3 Grafana dashboards provisioned and all PromQL queries accepted by live Prometheus', flush=True)
        except BaseException as exc:
            report.update(status='FAIL', error_type=type(exc).__name__, error=str(exc))
            raise
        finally:
            ca.unlink(missing_ok=True)
            token.unlink(missing_ok=True)
            # ExitStack stops transports after leaving this block. Record their
            # live state here and verify terminal cleanup immediately afterwards.
            report['finished_at'] = time.time()
            path = evidence / f'phase-5-monitoring-live-{run_id}.json'
            path.write_text(json.dumps(report, indent=2, allow_nan=False) + '\n', encoding='utf-8')
            print('Evidence: ' + str(path.relative_to(ROOT)), flush=True)
    if any(child.poll() is None for child in children):
        raise AssertionError('A monitoring transport survived cleanup')
    print('Owned loopback transports stopped; temporary credentials removed', flush=True)


if __name__ == '__main__':
    main()
