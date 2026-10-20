"""Genuine child OOM in one owned Docker container; main JVM must remain alive."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import time
import uuid
from pathlib import Path
from urllib.error import URLError
from urllib.request import ProxyHandler, build_opener

from smoke_docker import docker

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--javac', type=Path, required=True)
    args = parser.parse_args()
    run = uuid.uuid4().hex[:12]
    scratch = ROOT / 'artifacts/test-runs' / ('oom-' + run)
    scratch.mkdir()
    subprocess.run([str(args.javac), '--release', '21', '-d', str(scratch),
                    str(ROOT / 'scripts/fixtures/CgroupMemoryHog.java')], check=True, timeout=30)
    name = 'jvm-opt-oom-' + run
    image = 'jvm-opt-target:0.1.0-oom'
    report: dict[str, object] = {'status': 'STARTED', 'run_id': run, 'scope': 'Local Docker child-process cgroup OOM, not Kubernetes controller recovery', 'started_at': time.time()}
    identifier = docker('run', '--detach', '--name', name, '--label', 'io.jvm-opt.owner=cgroup-oom-smoke',
        '--memory=512m', '--memory-swap=512m', '--cpus=1', '--pids-limit=128', '--read-only',
        '--tmpfs', '/tmp:rw,noexec,nosuid,size=64m', '--cap-drop=ALL', '--security-opt=no-new-privileges',
        '--mount', f'type=bind,source={scratch},target=/fault,readonly',
        '-p', '127.0.0.1::8080', '-e', 'JAVA_TOOL_OPTIONS=-Xms64m -Xmx256m -XX:+UseG1GC',
        '-e', 'JVM_RUN_ID=oom-smoke', image)
    try:
        if re.fullmatch('[a-f0-9]{64}', identifier) is None:
            raise ValueError('Unexpected owned container ID')
        original = json.loads(docker('inspect', identifier))[0]
        binding = original['NetworkSettings']['Ports']['8080/tcp'][0]
        assert binding['HostIp'] == '127.0.0.1'
        opener = build_opener(ProxyHandler({}))
        origin = 'http://127.0.0.1:' + binding['HostPort']

        def get(path: str) -> str:
            with opener.open(origin + path, timeout=5) as response:
                assert response.status == 200
                return response.read().decode('utf-8')

        deadline = time.monotonic() + 75
        while True:
            try:
                get('/actuator/health/readiness')
                break
            except (URLError, TimeoutError, ConnectionError):
                if not json.loads(docker('inspect', identifier))[0]['State']['Running'] or time.monotonic() >= deadline:
                    raise RuntimeError('Target startup failed: ' + docker('logs', identifier)[-2000:])
                time.sleep(0.25)
        before = json.loads(get('/configuration'))
        assert before['memoryEvents']['available'] is True, before['memoryEvents']
        assert before['memoryEvents']['scope'] == 'cgroup_v2_local'
        assert docker('exec', identifier, 'cat', '/sys/fs/cgroup/memory.oom.group') == '0'
        assert docker('exec', identifier, 'cat', '/sys/fs/cgroup/memory.max') == str(512 * 1024**2)
        assert docker('exec', identifier, 'cat', '/sys/fs/cgroup/memory.swap.max') == '0'
        before_raw = docker('exec', identifier, 'cat', before['memoryEvents']['eventsFile'])
        child = subprocess.run(['docker', 'exec', '-e', 'JAVA_TOOL_OPTIONS=', identifier, 'java', '-Xms16m', '-Xmx32m',
            '-XX:+UseSerialGC', '-XX:MaxDirectMemorySize=2g', '-XX:-UsePerfData', '-cp', '/fault', 'CgroupMemoryHog'],
            capture_output=True, text=True, encoding='utf-8', timeout=60)
        after = json.loads(get('/configuration'))
        actual = json.loads(docker('inspect', identifier))[0]
        after_raw = docker('exec', identifier, 'cat', after['memoryEvents']['eventsFile'])
        raw_values = dict(line.split() for line in after_raw.splitlines())
        delta = after['memoryEvents']['oomKills'] - before['memoryEvents']['oomKills']
        report.update({'before': before, 'after': after, 'raw_before': before_raw, 'raw_after': after_raw,
            'child_exit': child.returncode, 'child_stdout': child.stdout, 'child_stderr': child.stderr,
            'main_running': actual['State']['Running'], 'main_restart_count': actual['RestartCount'],
            'oom_kill_delta': delta, 'container_id': identifier, 'image_id': actual['Image'],
            'jar_sha256': hashlib.sha256((ROOT / 'src/target-service/target/target-service-0.1.0.jar').read_bytes()).hexdigest()})
        assert child.returncode == 137, 'Expected a real kernel kill, not Java heap OOME'
        assert delta >= 1 and int(raw_values['oom_kill']) == after['memoryEvents']['oomKills']
        assert before['jvmRunId'] == after['jvmRunId'] and actual['State']['Running'] is True
        assert actual['RestartCount'] == 0
        metrics = get('/actuator/prometheus')
        counter = [line for line in metrics.splitlines() if line.startswith('workload_cgroup_memory_oom_kills_total{')]
        assert len(counter) == 1 and float(counter[0].split()[-1]) == after['memoryEvents']['oomKills']
        report['prometheus_counter'] = counter[0]
        report['status'] = 'PASS'
        print('PASS actual child OOM exit137, exact kernel/Java/Prometheus counter, main JVM unchanged/restart0', flush=True)
    except BaseException as exc:
        report.update({'status': 'FAIL', 'error_type': type(exc).__name__, 'error': str(exc)})
        raise
    finally:
        current = json.loads(docker('inspect', identifier))[0]
        if current['Name'] != '/' + name or current['Config']['Labels'].get('io.jvm-opt.owner') != 'cgroup-oom-smoke':
            raise RuntimeError('Container ownership changed; refusing cleanup')
        docker('rm', '--force', identifier)
        report.update({'container_removed': True, 'finished_at': time.time()})
        (ROOT / f'docs/evidence/phase-6-child-oom-{run}.json').write_text(
            json.dumps(report, indent=2, ensure_ascii=False) + '\n', encoding='utf-8', newline='\n')


if __name__ == '__main__':
    main()
