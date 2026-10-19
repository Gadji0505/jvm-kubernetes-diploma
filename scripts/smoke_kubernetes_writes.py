"""Real TLS/ServiceAccount/CAS/Lease and reversible single-Pod CPU resize proof.

This is an integration verifier, not the pending durable production actuator.
"""
from __future__ import annotations

import asyncio
import base64
import copy
import json
import os
import subprocess
import sys
import time
import uuid
from dataclasses import asdict, replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / '.tools/python'))
sys.path.insert(0, str(ROOT / 'src/optimizer-engine'))
sys.path.insert(0, str(ROOT / 'src/load-generator'))
from jvm_optimizer.coordination import KubernetesLease, LeaseBusy, check_capabilities
from jvm_optimizer.journal import Journal
from jvm_optimizer.kubernetes import (ContainerResources, KubernetesClient, KubernetesStatusError,
    KubernetesWriteUncertain, KubernetesTransition, RuntimeReader, RuntimeSnapshot, WorkloadRef)


def kubectl(*arguments: str) -> str:
    command = ['kubectl', '--request-timeout=20s', '--kubeconfig', str(ROOT / 'artifacts/runtime/kubeconfig-kind.yaml'),
               '--context', 'kind-jvm-opt', *arguments]
    result = subprocess.run(command, capture_output=True, text=True, encoding='utf-8', timeout=25,
                            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0)
    if result.returncode:
        raise RuntimeError('kubectl verification setup failed; credentials/server bodies are not logged')
    return result.stdout


def no_restart(before: RuntimeSnapshot, after: RuntimeSnapshot) -> None:
    if before.deployment_uid != after.deployment_uid or before.deployment_generation != after.deployment_generation:
        raise AssertionError('Deployment changed during Pod-only resize')
    if before.identities != after.identities:
        raise AssertionError('Pod/container/JVM identity changed')
    for old, new in zip(before.pods, after.pods, strict=True):
        if (old.restarts, old.initial_heap_bytes, old.maximum_heap_bytes) != (new.restarts, new.initial_heap_bytes, new.maximum_heap_bytes):
            raise AssertionError('JVM restarted or heap changed during CPU-only resize')


def cgroup_cpu(pod_name: str) -> dict[str, int]:
    # Independent read-only verifier uses the local operator context; the actuator
    # client itself retains the restricted ServiceAccount and cannot pods/exec.
    maximum = kubectl('-n', 'jvm-opt', 'exec', pod_name, '-c', 'target', '--', 'cat', '/sys/fs/cgroup/cpu.max').split()
    weight = kubectl('-n', 'jvm-opt', 'exec', pod_name, '-c', 'target', '--', 'cat', '/sys/fs/cgroup/cpu.weight').strip()
    if len(maximum) != 2 or maximum[0] == 'max':
        raise AssertionError('Expected an actual bounded cgroup v2 CPU quota')
    return {'quota_us': int(maximum[0]), 'period_us': int(maximum[1]), 'weight': int(weight)}


async def wait_applied(reader: RuntimeReader, original: RuntimeSnapshot, pod_name: str,
                       expected: ContainerResources) -> RuntimeSnapshot:
    deadline = time.perf_counter() + 60
    while True:
        try:
            snapshot = await reader.snapshot()
        except KubernetesTransition:
            if time.perf_counter() >= deadline:
                raise TimeoutError('Runtime snapshots did not settle after resource change') from None
            await asyncio.sleep(0.5)
            continue
        no_restart(original, snapshot)
        selected = next(p for p in snapshot.pods if p.identity.name == pod_name)
        conditions = selected.raw_pod['status']['conditions']
        active = [c for c in conditions if c.get('type') in ('PodResizePending', 'PodResizeInProgress') and c.get('status') == 'True']
        if any(c.get('reason') == 'Infeasible' for c in active):
            raise AssertionError('Actual kubelet rejected the resize as Infeasible')
        if selected.desired_resources == expected and selected.applied_resources == expected and not active:
            return snapshot
        if time.perf_counter() >= deadline:
            raise TimeoutError('Container status.resources did not confirm actual resize')
        await asyncio.sleep(0.5)


async def verify(server: str, ca: Path, token: Path, output: dict[str, object], journal: Journal) -> None:
    ref = WorkloadRef('jvm-opt', 'jvm-platform-target', 'target',
                      'app.kubernetes.io/instance=jvm-platform,app.kubernetes.io/name=jvm-target')
    async with KubernetesClient(server, token_file=token, ca_file=ca) as client:
        reader = RuntimeReader(client, ref)
        original = await reader.snapshot()
        output['before'] = asdict(original)
        next_token = token.with_suffix('.next')
        next_token.write_text(kubectl('-n', ref.namespace, 'create', 'token', 'jvm-optimizer', '--duration=10m').strip(), encoding='utf-8')
        os.replace(next_token, token)
        rotated = await reader.snapshot()
        no_restart(original, rotated)
        output['tls_serviceaccount_read_and_token_rotation'] = 'PASS'
        try:
            await client.get('/api/v1/namespaces/jvm-opt/secrets')
        except KubernetesStatusError as exc:
            if exc.status != 403:
                raise
            output['secrets_read_denied'] = 'PASS'
        else:
            raise AssertionError('Optimizer ServiceAccount must not be able to read Secrets')
        capabilities = await check_capabilities(client, ref)
        output['capabilities'] = asdict(capabilities)
        if not capabilities.resize:
            raise AssertionError('This cluster must advertise actual pods/resize PATCH capability')
        async with KubernetesLease(client, ref.namespace) as lease:
            second = KubernetesLease(client, ref.namespace)
            try:
                await second.acquire()
            except LeaseBusy:
                output['second_writer_denied'] = 'PASS'
            else:
                await second.release()
                raise AssertionError('A second controller acquired an occupied Lease')
            selected = original.pods[0]
            before_cgroup = cgroup_cpu(selected.identity.name)
            output['cgroup_before'] = before_cgroup
            if selected.desired_resources != selected.applied_resources:
                raise AssertionError('Original resources are not fully applied')
            desired = replace(selected.desired_resources,
                cpu_request_m=selected.desired_resources.cpu_request_m + 100,
                cpu_limit_m=selected.desired_resources.cpu_limit_m + 100)
            pod_path = f'/api/v1/namespaces/{ref.namespace}/pods/{selected.identity.name}'
            raw = await client.get(pod_path)
            index = next(i for i, c in enumerate(raw['spec']['containers']) if c['name'] == ref.container)
            previous = copy.deepcopy(raw['spec']['containers'][index]['resources'])
            proposed = copy.deepcopy(previous)
            proposed['requests']['cpu'] = f'{desired.cpu_request_m}m'
            proposed['limits']['cpu'] = f'{desired.cpu_limit_m}m'
            journal.append({'kind': 'smoke_resize_intent', 'pod': selected.identity.name,
                'uid': selected.identity.uid, 'previous': previous, 'candidate': proposed})
            attempted = False
            try:
                await lease.ensure_held()
                await check_capabilities(client, ref)
                attempted = True
                try:
                    await client.patch(pod_path + '/resize', raw,
                        [{'op': 'add', 'path': f'/spec/containers/{index}/resources', 'value': proposed}])
                except KubernetesWriteUncertain:
                    observed = await client.get(pod_path)
                    if observed['spec']['containers'][index]['resources'] != proposed:
                        raise
                resized = await wait_applied(reader, original, selected.identity.name, desired)
                output['resized'] = asdict(resized)
                resized_cgroup = cgroup_cpu(selected.identity.name)
                output['cgroup_resized'] = resized_cgroup
                if (resized_cgroup['quota_us'] * 1000 != desired.cpu_limit_m * resized_cgroup['period_us']
                        or resized_cgroup['weight'] <= before_cgroup['weight']):
                    raise AssertionError('Actual cgroup CPU quota/weight did not reflect API resources')
                journal.append({'kind': 'smoke_resize_applied', 'snapshot': asdict(resized)})
                print('Actual in-place CPU resources confirmed; same JVM process', flush=True)
                # Use stale original resourceVersion: the API must reject the second write.
                try:
                    await client.patch(pod_path + '/resize', raw,
                        [{'op': 'add', 'path': f'/spec/containers/{index}/resources', 'value': previous}])
                except KubernetesStatusError as exc:
                    if exc.status not in (409, 422):
                        raise
                    output['stale_resource_version_denied'] = 'PASS'
                else:
                    raise AssertionError('API accepted stale resourceVersion')
            finally:
                if attempted:
                    journal.append({'kind': 'smoke_rollback_intent', 'resources': previous})
                    await lease.ensure_held()
                    await check_capabilities(client, ref)
                    current = await client.get(pod_path)
                    if current['metadata']['uid'] != selected.identity.uid:
                        raise AssertionError('Pod replaced; refuse blind rollback')
                    await client.patch(pod_path + '/resize', current,
                        [{'op': 'add', 'path': f'/spec/containers/{index}/resources', 'value': previous}])
                    restored = await wait_applied(reader, original, selected.identity.name, selected.desired_resources)
                    output['restored'] = asdict(restored)
                    output['cgroup_restored'] = cgroup_cpu(selected.identity.name)
                    if output['cgroup_restored'] != before_cgroup:
                        raise AssertionError('Original cgroup CPU quota/weight not restored')
                    journal.append({'kind': 'smoke_rollback_confirmed', 'snapshot': asdict(restored)})
                    print('Original CPU resources restored; no Pod/container/JVM restart', flush=True)


def main() -> None:
    run_id = uuid.uuid4().hex[:12]
    runtime = ROOT / 'artifacts/runtime'
    ca, token = runtime / f'smoke-ca-{run_id}.crt', runtime / f'smoke-token-{run_id}.txt'
    journal_path = ROOT / f'docs/evidence/phase-5-resize-journal-{run_id}.jsonl'
    evidence = ROOT / f'docs/evidence/phase-5-writes-live-{run_id}.json'
    output: dict[str, object] = {'status': 'STARTED', 'run_id': run_id, 'started_at': time.time(),
        'scope': 'Actual TLS ServiceAccount, Lease and single-Pod CPU resize/restore. Production durable actuator, VPA live mode and rollout recovery remain separate requirements.'}
    try:
        config = json.loads(kubectl('config', 'view', '--raw', '--minify', '-o', 'json'))
        cluster = config['clusters'][0]['cluster']
        ca.write_bytes(base64.b64decode(cluster['certificate-authority-data'], validate=True))
        token.write_text(kubectl('-n', 'jvm-opt', 'create', 'token', 'jvm-optimizer', '--duration=10m').strip(), encoding='utf-8')
        with Journal(journal_path) as journal:
            asyncio.run(verify(cluster['server'], ca, token, output, journal))
        output['status'] = 'PASS'
        print('PASS real Kubernetes write-safety smoke', flush=True)
    except BaseException as exc:
        output['status'], output['error_type'], output['error'] = 'FAIL', type(exc).__name__, str(exc)
        raise
    finally:
        for path in (ca, token, token.with_suffix('.next')):
            path.unlink(missing_ok=True)
        output['finished_at'] = time.time()
        with evidence.open('x', encoding='utf-8') as handle:
            json.dump(output, handle, indent=2, ensure_ascii=False, allow_nan=False)
        print('Evidence: ' + str(evidence.relative_to(ROOT)), flush=True)


if __name__ == '__main__':
    main()
