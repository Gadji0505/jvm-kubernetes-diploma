"""Own and clean up loopback kubectl transports for the live collector acceptance."""
from __future__ import annotations

import json
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from contextlib import ExitStack
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def stop(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=10)


def main() -> None:
    evidence = ROOT / 'docs/evidence'
    run_id = uuid.uuid4().hex[:10]
    kubeconfig = ROOT / 'artifacts/runtime/kubeconfig-kind.yaml'
    if not kubeconfig.is_file():
        raise FileNotFoundError('Create the owned cluster before running the live smoke')
    kubernetes_port, prometheus_port, target_port = free_port(), free_port(), free_port()
    while len({kubernetes_port, prometheus_port, target_port}) < 3:
        kubernetes_port, prometheus_port, target_port = free_port(), free_port(), free_port()
    common = ['kubectl', '--kubeconfig', str(kubeconfig), '--context', 'kind-jvm-opt']
    commands = [
        ('api', common + ['--as=system:serviceaccount:jvm-opt:jvm-optimizer', 'proxy', '--address=127.0.0.1',
                         '--accept-hosts=^127\\.0\\.0\\.1$', f'--port={kubernetes_port}'],
         f'http://127.0.0.1:{kubernetes_port}/api/v1/namespaces/jvm-opt/pods?limit=1'),
        ('prometheus', common + ['-n', 'monitoring', 'port-forward', 'service/jvm-monitoring-prometheus',
                                f'{prometheus_port}:9090', '--address=127.0.0.1'],
         f'http://127.0.0.1:{prometheus_port}/-/ready'),
        ('target', common + ['-n', 'jvm-opt', 'port-forward', 'service/jvm-platform-target',
                            f'{target_port}:8080', '--address=127.0.0.1'],
         f'http://127.0.0.1:{target_port}/actuator/health/readiness')]
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    transport: dict[str, object] = {'run_id': run_id, 'status': 'STARTED', 'processes': []}
    with ExitStack() as stack:
        try:
            for name, command, ready in commands:
                log = evidence / f'phase-5-forward-{name}-{run_id}.txt'
                handle = stack.enter_context(log.open('xb'))
                child = subprocess.Popen(command, stdout=handle, stderr=subprocess.STDOUT,
                    creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0)
                stack.callback(stop, child)
                transport['processes'].append({'name': name, 'pid': child.pid,
                    'log': str(log.relative_to(ROOT)), 'command': command})
                deadline = time.perf_counter() + 60
                while True:
                    if child.poll() is not None:
                        raise RuntimeError(f'{name} transport exited; inspect {log.name}')
                    try:
                        with opener.open(ready, timeout=2) as response:
                            if response.status == 200:
                                break
                    except (urllib.error.URLError, OSError):
                        if time.perf_counter() >= deadline:
                            raise TimeoutError(f'{name} readiness timeout; inspect {log.name}') from None
                    time.sleep(0.2)
                print('Transport ready: ' + name, flush=True)
            command = [sys.executable, str(ROOT / 'scripts/smoke_kubernetes_telemetry.py'),
                '--kubernetes', f'http://127.0.0.1:{kubernetes_port}',
                '--prometheus', f'http://127.0.0.1:{prometheus_port}',
                '--target', f'http://127.0.0.1:{target_port}']
            result = subprocess.run(command, cwd=ROOT, check=False)
            transport['status'], transport['exit_code'] = 'PASS' if result.returncode == 0 else 'FAIL', result.returncode
            if result.returncode:
                raise RuntimeError('Live collector acceptance failed; raw evidence retained')
        finally:
            with (evidence / f'phase-5-transport-{run_id}.json').open('x', encoding='utf-8') as handle:
                json.dump(transport, handle, indent=2, ensure_ascii=False)


if __name__ == '__main__':
    main()
