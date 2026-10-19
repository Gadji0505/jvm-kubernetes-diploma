"""Real Java JAR -> OTLP/HTTP -> pinned Collector -> Prometheus text end-to-end proof."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import time
import uuid
from urllib.error import URLError
from urllib.request import ProxyHandler, build_opener

from smoke_docker import docker
from run_kubernetes_smoke import stop
from vpa_environment import ROOT


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--java', required=True)
    args = parser.parse_args()
    run_id = uuid.uuid4().hex[:12]
    image = json.loads((ROOT / 'infra/monitoring/otel/image.lock.json').read_text(encoding='utf-8'))['image']
    jar = ROOT / 'src/target-service/target/target-service-0.1.0.jar'
    report = {'status': 'STARTED', 'run_id': run_id, 'image': image, 'jar_sha256': hashlib.sha256(jar.read_bytes()).hexdigest(),
              'scope': 'Local functional transport and process attribution, not optimizer performance'}
    name = 'jvm-opt-otel-' + run_id
    container = None
    process = None
    console = ROOT / f'docs/evidence/phase-5-otel-jar-{run_id}.txt'
    opener = build_opener(ProxyHandler({}))

    def get(url):
        with opener.open(url, timeout=5) as response:
            return response.read(4 * 1024 * 1024).decode('utf-8')

    try:
        config = ROOT / 'infra/monitoring/otel/collector.yaml'
        container = docker('run', '--detach', '--name', name, '--label', 'io.jvm-opt.owner=otel-smoke',
            '--memory=256m', '--cpus=0.5', '--pids-limit=128', '--read-only', '--cap-drop=ALL',
            '--security-opt=no-new-privileges', '-p', '127.0.0.1::4318', '-p', '127.0.0.1::8889',
            '-p', '127.0.0.1::8888', '-p', '127.0.0.1::13133', '--mount',
            f'type=bind,source={config},target=/etc/otelcol-contrib/collector.yaml,readonly', image,
            '--config=/etc/otelcol-contrib/collector.yaml')
        metadata = json.loads(docker('inspect', container))[0]
        bindings = metadata['NetworkSettings']['Ports']
        if any(v[0]['HostIp'] != '127.0.0.1' for v in bindings.values()):
            raise AssertionError('Collector was exposed beyond loopback')
        ports = {int(key.split('/')[0]): value[0]['HostPort'] for key, value in bindings.items()}
        deadline = time.monotonic() + 30
        while True:
            try:
                get('http://127.0.0.1:' + ports[13133] + '/')
                break
            except (URLError, TimeoutError, ConnectionError):
                if docker('inspect', '--format', '{{.State.Running}}', container) != 'true':
                    raise RuntimeError('Collector exited before readiness')
                if time.monotonic() >= deadline:
                    raise TimeoutError('Collector health endpoint did not become ready')
                time.sleep(0.2)
        endpoint = 'http://127.0.0.1:' + ports[4318] + '/v1/metrics'
        environment = dict(os.environ, JVM_RUN_ID='otel-smoke', OTLP_METRICS_ENABLED='true',
            OTLP_METRICS_URL=endpoint, OTLP_METRICS_STEP='1s', POD_UID='local-otel-pod',
            POD_NAME='local-target', POD_NAMESPACE='jvm-opt')
        with console.open('xb') as output:
            process = subprocess.Popen([args.java, '-Xms64m', '-Xmx256m', '-XX:+UseG1GC', '-Dfile.encoding=UTF-8',
                '-jar', str(jar), '--server.address=127.0.0.1', '--server.port=0'], env=environment,
                stdout=output, stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
            deadline = time.monotonic() + 60
            while True:
                if process.poll() is not None:
                    raise RuntimeError('JAR exited before readiness; inspect ' + console.name)
                matches = re.search(r'Tomcat started on port (\d+)', console.read_text(encoding='utf-8', errors='replace'))
                if matches:
                    base = 'http://127.0.0.1:' + matches[1]
                    break
                if time.monotonic() >= deadline:
                    raise TimeoutError('JAR did not start')
                time.sleep(0.1)
            actual = json.loads(get(base + '/configuration'))
            report['configuration'] = actual
            for _ in range(24):
                get(base + '/work?profile=ALLOCATION&allocationKib=8192')
            direct = get(base + '/actuator/prometheus')
            if 'jvm_run_id="' + actual['jvmRunId'] + '"' not in direct:
                raise AssertionError('Direct Prometheus identity differs')
            deadline = time.monotonic() + 30
            while True:
                exported = get('http://127.0.0.1:' + ports[8889] + '/metrics')
                data = [line for line in exported.splitlines() if line.startswith('otel_workload_requests_completed_total{')
                        and 'jvm_run_id="' + actual['jvmRunId'] + '"' in line]
                if data and sum(float(line.split('} ', 1)[1].split()[0]) for line in data) >= 24:
                    break
                if time.monotonic() >= deadline:
                    (ROOT / f'docs/evidence/phase-5-otel-exported-failed-{run_id}.txt').write_text(exported, encoding='utf-8')
                    raise TimeoutError('Collector did not export the actual workload counter')
                time.sleep(0.5)
            if ('otel_jvm_memory_used_bytes{' not in exported or 'otel_jvm_gc_pause_seconds_bucket{' not in exported
                    or 'k8s_pod_uid="local-otel-pod"' not in exported):
                raise AssertionError('Actual OTLP JVM memory/GC/resource labels are missing')
            path = ROOT / f'docs/evidence/phase-5-otel-exported-{run_id}.txt'
            path.write_text(exported, encoding='utf-8')
            report['workload_counter_samples'] = data
            report['collector_self_metrics'] = get('http://127.0.0.1:' + ports[8888] + '/metrics')
            report['status'] = 'PASS'
            print('PASS actual JAR OTLP metrics/GC histogram/resource identity through pinned Collector', flush=True)
    except BaseException as exc:
        report.update(status='FAIL', error_type=type(exc).__name__, error=str(exc))
        raise
    finally:
        if process is not None:
            stop(process)
        if container is not None:
            actual = json.loads(docker('inspect', container))[0]
            if actual['Config']['Labels'].get('io.jvm-opt.owner') != 'otel-smoke' or actual['Name'] != '/' + name:
                raise RuntimeError('Collector ownership changed; refusing cleanup')
            logs = subprocess.run(['docker', 'logs', container], capture_output=True, text=True, encoding='utf-8', timeout=15)
            (ROOT / f'docs/evidence/phase-5-otel-collector-{run_id}.txt').write_text(logs.stdout + logs.stderr, encoding='utf-8')
            docker('rm', '--force', container)
        path = ROOT / f'docs/evidence/phase-5-otel-smoke-{run_id}.json'
        path.write_text(json.dumps(report, indent=2, allow_nan=False) + '\n', encoding='utf-8')
        print('Evidence: ' + str(path.relative_to(ROOT)), flush=True)


if __name__ == '__main__':
    main()
