"""Real bounded group OOM in one attested target container during an online trial.

Uses the operator context only for fault injection and independent evidence.
The optimizer ServiceAccount never receives exec or node permissions.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import re
import subprocess
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path, PurePosixPath

from fault_optimizer_process import NODES, OBSERVE, docker
from fault_prometheus_service import save
from smoke_kubernetes_writes import kubectl

ROOT = Path(__file__).resolve().parents[1]
NAMESPACE = 'jvm-opt'
TARGET_IMAGE = 'docker.io/library/jvm-opt-target@sha256:0d60df22ce4eeb272af0ff5d66d539a6284e49347d854ebb2666caf9580047c3'
TARGET_REFERENCES = {TARGET_IMAGE, TARGET_IMAGE.removeprefix('docker.io/library/')}
JAR_SHA = '7d6964c3e62e585d6f13e420704d324c2d5afcc980be3f99d3d70ac195ba4350'
WATCH = r'''
set -eu
n=0
while [ "$n" -lt 600 ]; do
 if [ -r "$1/memory.events.local" ]; then
  events="$(cat "$1/memory.events.local")"
  kills="$(printf '%s\n' "$events" | awk '$1=="oom_kill" {print $2}')"
  if [ -n "$kills" ] && [ "$kills" -gt "$2" ]; then
   printf '%s\n' "$events"
   exit 0
  fi
 fi
 n=$((n+1))
 sleep 0.05
done
exit 7
'''


def object_at(kind: str, name: str) -> dict:
    return json.loads(kubectl('-n', NAMESPACE, 'get', kind, name, '-o', 'json'))


def events(raw: str) -> dict[str, int]:
    values: dict[str, int] = {}
    for line in raw.splitlines():
        key, value = line.split()
        assert key not in values and re.fullmatch('[0-9]+', value)
        values[key] = int(value)
    assert {'oom', 'oom_kill', 'max'} <= values.keys()
    return values


def verify_kernel_exit(before_raw: str, after_raw: str, status: dict) -> dict[str, int]:
    """Count local victims independently of which ancestor's limit was hit."""
    before, after = events(before_raw), events(after_raw)
    assert {'oom_group_kill'} <= before.keys() & after.keys()
    assert all(after[key] >= value for key, value in before.items())
    kills = after['oom_kill'] - before['oom_kill']
    groups = after['oom_group_kill'] - before['oom_group_kill']
    assert kills > 0 and groups > 0
    assert status['state'] == 'CONTAINER_EXITED' and status['exitCode'] == 137 and status['reason'] == 'OOMKilled'
    return {'oom_kill_delta': kills, 'oom_group_kill_delta': groups, 'local_max_delta': after['max'] - before['max']}


def stream_exec(pod: str, command: list[str], payload: bytes | None = None) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(['kubectl', '--request-timeout=20s', '--kubeconfig',
        str(ROOT / 'artifacts/runtime/kubeconfig-kind.yaml'), '--context', 'kind-jvm-opt',
        '-n', NAMESPACE, 'exec', '-i', pod, '-c', 'target', '--', *command],
        input=payload, capture_output=True, timeout=45)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--job', required=True)
    parser.add_argument('--session', required=True)
    parser.add_argument('--trial', type=int, required=True)
    parser.add_argument('--javac', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    for name in (args.job, args.session):
        assert re.fullmatch('[a-z0-9](?:[-a-z0-9]{0,61}[a-z0-9])?', name)
    assert args.job.startswith('jvm-optimizer-') and args.trial > 0
    assert args.output.resolve().is_relative_to(ROOT) and not args.output.exists()
    nonce = uuid.uuid4().hex
    scratch = ROOT / 'artifacts/test-runs' / ('kube-oom-' + nonce)
    scratch.mkdir()
    fixture = ROOT / 'scripts/fixtures/CgroupMemoryHog.java'
    subprocess.run([str(args.javac), '--release', '21', '-d', str(scratch), str(fixture)],
                   check=True, timeout=30)
    bytecode = (scratch / 'CgroupMemoryHog.class').read_bytes()
    remote = '/tmp/jvm-opt-oom-' + nonce
    report = {'status': 'STARTED', 'started_at': time.time(), 'job': args.job, 'session': args.session,
        'trial': args.trial, 'fault_requested': False, 'fixture_sha256': hashlib.sha256(bytecode).hexdigest(),
        'scope': 'Actual Kubernetes target container group OOM; not simulated counters or optimizer SIGKILL'}
    save(args.output, report)
    target: dict | None = None
    staged = False
    try:
        job = object_at('job', args.job)
        assert job['metadata']['labels']['app.kubernetes.io/name'] == 'jvm-optimizer'
        assert job['metadata']['labels']['jvm-opt/session'] == args.session
        imported = json.loads((ROOT / 'docs/evidence/phase-6-oom-runner-import.json').read_bytes())
        deadline = time.monotonic() + 180
        while True:
            drivers = json.loads(kubectl('-n', NAMESPACE, 'get', 'pods', '-l',
                                        'job-name=' + args.job, '-o', 'json'))['items']
            assert len(drivers) <= 1
            if drivers and drivers[0]['status']['phase'] in ('Succeeded', 'Failed'):
                raise RuntimeError('Requested Job is already terminal; no fault injected')
            if drivers and drivers[0]['status']['phase'] == 'Running':
                driver = drivers[0]
                observed = json.loads(kubectl('-n', NAMESPACE, 'exec', driver['metadata']['name'],
                    '-c', 'optimizer', '--', 'python', '-c', OBSERVE, args.session, str(args.trial)))
                if observed['ready']:
                    break
                if observed.get('phase_event') in ('trial_decision', 'trial_complete'):
                    raise RuntimeError('Trial already decided; no late fault injected')
            if time.monotonic() >= deadline:
                raise TimeoutError('Trial did not start physical HTTP under bounded wait')
            time.sleep(0.5)
        assert driver['metadata']['ownerReferences'][0]['uid'] == job['metadata']['uid']
        assert driver['spec']['serviceAccountName'] == 'jvm-optimizer'
        assert driver['spec']['restartPolicy'] == 'Never' and len(driver['spec']['containers']) == 1
        container = driver['spec']['containers'][0]
        assert container['name'] == 'optimizer' and container['image'] == imported['cluster_reference']
        assert container['args'][:2] == ['resume', '/config/run.json']
        assert container['args'][container['args'].index('--state-dir') + 1] == '/data/' + args.session
        assert int(container['args'][container['args'].index('--trials') + 1]) == args.trial
        deployment = object_at('deployment', 'jvm-platform-target')
        assert deployment['metadata']['annotations']['meta.helm.sh/release-name'] == 'jvm-platform'
        assert deployment['spec']['replicas'] == 2
        assert deployment['status']['observedGeneration'] == deployment['metadata']['generation']
        selector = ','.join(k + '=' + v for k, v in sorted(deployment['spec']['selector']['matchLabels'].items()))
        pods = json.loads(kubectl('-n', NAMESPACE, 'get', 'pods', '-l', selector, '-o', 'json'))['items']
        pods = [p for p in pods if not p['metadata'].get('deletionTimestamp')]
        assert len(pods) == 2
        target = sorted(pods, key=lambda p: p['metadata']['name'])[0]
        name, uid = target['metadata']['name'], target['metadata']['uid']
        owner = target['metadata']['ownerReferences'][0]
        assert owner['kind'] == 'ReplicaSet'
        replica_set = object_at('replicaset', owner['name'])
        assert replica_set['metadata']['uid'] == owner['uid']
        assert replica_set['metadata']['ownerReferences'][0]['uid'] == deployment['metadata']['uid']
        assert target['spec']['containers'][0]['name'] == 'target'
        assert target['spec']['containers'][0]['image'] in TARGET_REFERENCES
        status = next(c for c in target['status']['containerStatuses'] if c['name'] == 'target')
        assert status['ready'] and status['restartCount'] == 0
        identity = status['containerID']
        assert re.fullmatch('containerd://[a-f0-9]{64}', identity)
        cid = identity.split('://')[1]
        node = target['spec']['nodeName']
        assert node in NODES
        inspected = json.loads(docker('exec', node, 'crictl', 'inspect', cid))
        assert inspected['status']['state'] == 'CONTAINER_RUNNING'
        for key, value in (('io.kubernetes.pod.uid', uid), ('io.kubernetes.pod.namespace', NAMESPACE),
                           ('io.kubernetes.pod.name', name), ('io.kubernetes.container.name', 'target')):
            assert inspected['status']['labels'][key] == value
        pid = inspected['info']['pid']
        assert type(pid) is int and pid > 1
        unified = docker('exec', node, 'cat', f'/proc/{pid}/cgroup').strip()
        assert unified.startswith('0::/') and '\n' not in unified
        relative = unified[3:]
        assert re.fullmatch('/kubelet[.a-z0-9_/-]+', relative)
        assert uid.replace('-', '_') in relative and relative.endswith('/cri-containerd-' + cid + '.scope')
        assert '..' not in PurePosixPath(relative).parts
        cgroup = '/sys/fs/cgroup' + relative
        parent = cgroup.rsplit('/', 1)[0]
        maximum = int(docker('exec', node, 'cat', cgroup + '/memory.max'))
        assert 256 * 1024**2 <= maximum <= 1792 * 1024**2
        parent_maximum = int(docker('exec', node, 'cat', parent + '/memory.max'))
        assert 256 * 1024**2 <= parent_maximum <= 1792 * 1024**2
        parent_before = docker('exec', node, 'cat', parent + '/memory.events.local')
        assert docker('exec', node, 'cat', cgroup + '/memory.swap.max').strip() == '0'
        assert docker('exec', node, 'cat', cgroup + '/memory.oom.group').strip() == '1'
        available_kib = int(docker('exec', node, 'sh', '-c', "awk '/MemAvailable/ {print $2}' /proc/meminfo"))
        assert available_kib * 1024 > maximum + 512 * 1024**2
        before_raw = docker('exec', node, 'cat', cgroup + '/memory.events.local')
        before = events(before_raw)
        assert before['oom_kill'] == 0 and 'oom_group_kill' in before
        jar = kubectl('-n', NAMESPACE, 'exec', name, '-c', 'target', '--', 'sha256sum', '/app/app.jar')
        assert jar.split()[0] == JAR_SHA
        report.update({'job_uid': job['metadata']['uid'], 'driver_pod_uid': driver['metadata']['uid'],
            'observation_before_fault': observed, 'target_pod': name, 'target_pod_uid': uid,
            'deployment_uid': deployment['metadata']['uid'], 'node': node, 'container_id': identity,
            'node_cgroup': cgroup, 'memory_limit_bytes': maximum, 'swap_limit_bytes': 0, 'oom_group': 1,
            'pod_cgroup': parent, 'pod_memory_limit_bytes': parent_maximum, 'pod_kernel_before_raw': parent_before,
            'vm_available_bytes_before': available_kib * 1024, 'kernel_before_raw': before_raw,
            'main_pid_before': pid, 'jar_sha256': JAR_SHA})
        save(args.output, report)
        staged_process = stream_exec(name, ['sh', '-c',
            'umask 077; mkdir "$1" && base64 -d > "$1/CgroupMemoryHog.class"', 'stage', remote],
            base64.b64encode(bytecode))
        assert staged_process.returncode == 0, staged_process.stderr.decode(errors='replace')
        staged = True
        assert kubectl('-n', NAMESPACE, 'exec', name, '-c', 'target', '--',
                       'sha256sum', remote + '/CgroupMemoryHog.class').split()[0] == report['fixture_sha256']
        fresh = object_at('pod', name)
        assert fresh['metadata']['uid'] == uid and fresh['status']['containerStatuses'][0]['containerID'] == identity
        current_trial = json.loads(kubectl('-n', NAMESPACE, 'exec', driver['metadata']['name'],
            '-c', 'optimizer', '--', 'python', '-c', OBSERVE, args.session, str(args.trial)))
        assert current_trial['ready'] and current_trial['operation_id'] == observed['operation_id']
        assert current_trial['last_request']['phase'] == 'warmup', 'No late fault after warmup'
        report['observation_immediately_before_fault'] = current_trial
        report.update({'fault_requested': True, 'injected_at': time.time(), 'maximum_stimulus_mib': 2048})
        save(args.output, report)
        with ThreadPoolExecutor(max_workers=1) as executor:
            watch = executor.submit(docker, 'exec', node, 'sh', '-c', WATCH, 'watch', cgroup, str(before['oom_kill']))
            child = stream_exec(name, ['env', 'JAVA_TOOL_OPTIONS=', 'java', '-Xms16m', '-Xmx32m',
                '-XX:+UseSerialGC', '-XX:MaxDirectMemorySize=2304m', '-XX:-UsePerfData', '-cp', remote,
                'CgroupMemoryHog', '2048'])
            report.update({'child_exit': child.returncode, 'child_stdout': child.stdout.decode(errors='replace'),
                           'child_stderr': child.stderr.decode(errors='replace')})
            after_raw = watch.result(timeout=35)
        after = events(after_raw)
        report.update({'kernel_after_raw': after_raw, 'kernel_oom_kill_delta': after['oom_kill'] - before['oom_kill'],
                       'kernel_oom_group_kill_delta': after['oom_group_kill'] - before['oom_group_kill']})
        save(args.output, report)
        deadline = time.monotonic() + 30
        while True:
            exited = json.loads(docker('exec', node, 'crictl', 'inspect', cid))['status']
            if exited['state'] == 'CONTAINER_EXITED':
                break
            if time.monotonic() > deadline:
                raise TimeoutError('Main target process did not exit after local group OOM')
            time.sleep(0.1)
        report['main_container_exit'] = {key: exited.get(key) for key in
            ('id', 'state', 'exitCode', 'reason', 'startedAt', 'finishedAt')}
        save(args.output, report)
        # Victims can belong to this cgroup while the limit is hit in an
        # ancestor Pod cgroup. memory.events.local max/oom need not rise here.
        report['verified_kernel_exit'] = verify_kernel_exit(before_raw, after_raw, exited)
        report['status'] = 'PASS'
        print('PASS actual local cgroup OOM delta and main target OOMKilled137; controller outcome requires separate audit', flush=True)
    except BaseException as exc:
        report.update({'status': 'FAIL', 'error_type': type(exc).__name__, 'error': str(exc)})
        raise
    finally:
        if staged and target is not None:
            try:
                text = kubectl('-n', NAMESPACE, 'get', 'pod', target['metadata']['name'], '--ignore-not-found', '-o', 'json')
                if text.strip():
                    current = json.loads(text)
                    assert current['metadata']['uid'] == target['metadata']['uid']
                    kubectl('-n', NAMESPACE, 'exec', target['metadata']['name'], '-c', 'target', '--',
                        'sh', '-c', 'rm -f -- "$1/CgroupMemoryHog.class" && rmdir -- "$1"', 'cleanup', remote)
                    report['fixture_cleanup'] = 'own_file_removed'
                else:
                    report['fixture_cleanup'] = 'removed_with_owned_pod'
            except (RuntimeError, AssertionError) as cleanup_error:
                report['fixture_cleanup'] = 'unconfirmed:' + type(cleanup_error).__name__
        report['finished_at'] = time.time()
        save(args.output, report)


if __name__ == '__main__':
    main()
