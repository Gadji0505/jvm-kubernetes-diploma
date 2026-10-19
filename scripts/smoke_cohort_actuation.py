"""Real cohort resize, accepted-intent reconciliation and process-crash recovery."""
from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
import subprocess
import sys
import time
import uuid
from dataclasses import asdict, replace
from pathlib import Path

from smoke_kubernetes_writes import ROOT, kubectl, cgroup_cpu

from jvm_optimizer.actuation import InPlaceActuator, configuration_of
from jvm_optimizer.coordination import KubernetesLease, LeasePolicy
from jvm_optimizer.journal import Journal
from jvm_optimizer.kubernetes import KubernetesClient, KubernetesStatusError, KubernetesTransition, RuntimeReader, WorkloadRef, quantity

REF = WorkloadRef('jvm-opt', 'jvm-platform-target', 'target',
                  'app.kubernetes.io/instance=jvm-platform,app.kubernetes.io/name=jvm-target')
LEASE_POLICY = LeasePolicy(duration_s=30, renew_interval_s=5, safety_margin_s=2)


async def ready(reader: RuntimeReader):
    async with asyncio.timeout(120):
        while True:
            try:
                return await reader.snapshot()
            except KubernetesTransition:
                await asyncio.sleep(0.5)


async def child(args):
    async with KubernetesClient(args.server, ca_file=Path(args.ca), token_file=Path(args.token)) as client:
        with Journal(Path(args.journal)) as journal:
            async with KubernetesLease(client, REF.namespace, policy=LEASE_POLICY) as lease:
                actuator = InPlaceActuator(client, REF, lease, journal)
                baseline = configuration_of(await ready(actuator.reader))
                candidate = replace(baseline, cpu_request_m=baseline.cpu_request_m + 100,
                    cpu_limit_m=baseline.cpu_limit_m + 100,
                    memory_request_mib=baseline.memory_request_mib + 64,
                    memory_limit_mib=baseline.memory_limit_mib + 128)
                result = await actuator.apply(candidate, 2)
                print(json.dumps({'crash_operation': result.intent.operation_id, 'state': result.intent.state}), flush=True)
                # Deliberate process failure: no context-manager cleanup, heartbeat or rollback.
                # Journal append fsyncs before every mutation; the next process must use durable intent.
                os._exit(23)


async def verify(server: str, ca: Path, token: Path, run_id: str, report: dict[str, object]):
    async with KubernetesClient(server, ca_file=ca, token_file=token) as client:
        before = await ready(RuntimeReader(client, REF))
        baseline = configuration_of(before)
        report['baseline'] = asdict(before)
        candidate = replace(baseline, cpu_request_m=baseline.cpu_request_m + 100,
            cpu_limit_m=baseline.cpu_limit_m + 100,
            memory_request_mib=baseline.memory_request_mib + 64,
            memory_limit_mib=baseline.memory_limit_mib + 128)
        main_journal = ROOT / f'docs/evidence/phase-5-cohort-journal-{run_id}.jsonl'
        with Journal(main_journal) as journal:
            async with KubernetesLease(client, REF.namespace, policy=LEASE_POLICY, acquire_timeout_s=70) as lease:
                actuator = InPlaceActuator(client, REF, lease, journal)
                old = await actuator.intent()
                if old is not None and old.state not in ('accepted', 'rolled_back'):
                    raise RuntimeError('A previous pending operation needs explicit recovery before a new smoke')
                operation_id = None
                try:
                    result = await actuator.apply(candidate, 1)
                    operation_id = result.intent.operation_id
                    if result.before.identities != result.after.identities:
                        raise AssertionError('Cohort resize restarted a process')
                    report['applied'] = asdict(result)
                    report['kernel_applied'] = {p.identity.name: {
                        'cpu': cgroup_cpu(p.identity.name),
                        'memory_max': int(kubectl('-n', REF.namespace, 'exec', p.identity.name, '-c', REF.container,
                                                  '--', 'cat', '/sys/fs/cgroup/memory.max').strip())} for p in result.after.pods}
                    for kernel in report['kernel_applied'].values():
                        if kernel['memory_max'] != candidate.memory_limit_mib * 1024 ** 2:
                            raise AssertionError('Cgroup memory limit does not match the candidate')
                    await actuator.accept(operation_id)
                    print('Cohort CPU/memory apply and acceptance confirmed', flush=True)
                    # Independent operator-context fault injector replaces one owned Pod.
                    # The restricted actuator cannot delete or exec Pods.
                    replaced = result.after.pods[-1].identity
                    report['controlled_replacement'] = asdict(replaced)
                    kubectl('-n', REF.namespace, 'delete', 'pod', replaced.name, '--wait=false')
                    replacement = await ready(actuator.reader)
                    if replaced.uid in {p.identity.uid for p in replacement.pods}:
                        raise AssertionError('Fault injector did not replace the selected Pod')
                    report['replacement_before_reconcile'] = asdict(replacement)
                    reconciled = await actuator.recover()
                    if configuration_of(reconciled) != candidate:
                        raise AssertionError('Accepted resource intent did not reconcile the replacement Pod')
                    report['reconciled'] = asdict(reconciled)
                    restored = await actuator.rollback(operation_id)
                    if configuration_of(restored) != baseline:
                        raise AssertionError('Cohort rollback did not restore baseline')
                    report['normal_rollback'] = asdict(restored)
                    print('Replacement reconciled and entire cohort rolled back', flush=True)
                finally:
                    current = await actuator.intent()
                    if operation_id is not None and current is not None and current.operation_id == operation_id and current.state != 'rolled_back':
                        await actuator.rollback(operation_id)
        crash_journal = ROOT / f'docs/evidence/phase-5-crash-journal-{run_id}.jsonl'
        command = [sys.executable, str(Path(__file__).resolve()), '--child', '--server', server,
                   '--ca', str(ca), '--token', str(token), '--journal', str(crash_journal)]
        process = await asyncio.to_thread(subprocess.run, command, capture_output=True, text=True, encoding='utf-8',
            timeout=110, creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0)
        (ROOT / f'docs/evidence/phase-5-crash-process-{run_id}.txt').write_text(process.stdout + process.stderr, encoding='utf-8')
        report['crash_exit_code'] = process.returncode
        if process.returncode != 23:
            raise AssertionError('The crash verifier did not reach its deliberate process exit')
        print('Child exited with code 23 after apply; waiting for observed Lease expiry', flush=True)
        recovery_journal = ROOT / f'docs/evidence/phase-5-recovery-journal-{run_id}.jsonl'
        started = time.perf_counter()
        with Journal(recovery_journal) as journal:
            async with KubernetesLease(client, REF.namespace, policy=LEASE_POLICY, acquire_timeout_s=45) as lease:
                actuator = InPlaceActuator(client, REF, lease, journal)
                pending = await actuator.intent()
                report['pending_after_process_exit'] = asdict(pending) if pending else None
                if pending is None or pending.state != 'applied':
                    raise AssertionError('Crash did not leave an unaccepted durable resource intent')
                restored = await actuator.recover()
                report['crash_recovered'] = asdict(restored)
                report['recovered_intent'] = asdict(await actuator.intent())
                if configuration_of(restored) != baseline or (await actuator.intent()).state != 'rolled_back':
                    raise AssertionError('Fresh process/journal did not recover the safe baseline')
                report['recovery_elapsed_s'] = time.perf_counter() - started
        print('Fresh Lease holder and fresh journal recovered the baseline', flush=True)


async def restore_intent(server: str, ca: Path, token: Path, run_id: str, report: dict[str, object]):
    async with KubernetesClient(server, ca_file=ca, token_file=token) as client:
        with Journal(ROOT / f'docs/evidence/phase-5-cohort-restore-{run_id}.jsonl') as journal:
            async with KubernetesLease(client, REF.namespace, policy=LEASE_POLICY, acquire_timeout_s=70) as lease:
                actuator = InPlaceActuator(client, REF, lease, journal)
                intent = await actuator.intent()
                if intent is None:
                    raise RuntimeError('No durable intent exists to restore')
                report['intent_before_restore'] = asdict(intent)
                report['restored'] = asdict(await actuator.rollback(intent.operation_id))
                print('Previous resources restored from durable intent', flush=True)


async def quota_failure(server: str, ca: Path, token: Path, run_id: str, report: dict[str, object]):
    quota = json.loads(kubectl('-n', REF.namespace, 'get', 'resourcequota', 'jvm-research-budget', '-o', 'json'))
    quota_cpu = quantity(quota['spec']['hard']['requests.cpu'], cpu=True)
    report['quota_before'] = quota
    async with KubernetesClient(server, ca_file=ca, token_file=token) as client:
        with Journal(ROOT / f'docs/evidence/phase-5-quota-journal-{run_id}.jsonl') as journal:
            async with KubernetesLease(client, REF.namespace, policy=LEASE_POLICY, acquire_timeout_s=70) as lease:
                actuator = InPlaceActuator(client, REF, lease, journal)
                before = await ready(actuator.reader)
                baseline = configuration_of(before)
                request = quota_cpu // len(before.pods) + 100
                candidate = replace(baseline, cpu_request_m=request, cpu_limit_m=request + 400)
                report['baseline'], report['candidate'] = asdict(before), asdict(candidate)
                operation_id = None
                try:
                    try:
                        result = await actuator.apply(candidate, 3)
                        operation_id = result.intent.operation_id
                    except KubernetesStatusError as exc:
                        if exc.status != 403:
                            raise
                        report['admission_status'] = exc.status
                    else:
                        raise AssertionError('Expected ResourceQuota to reject the cohort after a partial apply')
                    intent = await actuator.intent()
                    operation_id = intent.operation_id if intent else operation_id
                    if intent is None or intent.state != 'rolled_back':
                        raise AssertionError('Partial ResourceQuota failure did not confirm rollback')
                    pending = [e for e in journal.events if e['kind'] == 'pod_resize_pending']
                    confirmed = [e for e in journal.events if e['kind'] == 'pod_resize_desired_confirmed']
                    if len({e['pod'] for e in pending}) != len(before.pods) or not confirmed:
                        raise AssertionError('Quota failure did not exercise a genuinely partial cohort mutation')
                    after = await ready(actuator.reader)
                    if configuration_of(after) != baseline or after.identities != before.identities:
                        raise AssertionError('Quota failure did not restore the original cohort configuration')
                    report['restored'], report['intent'] = asdict(after), asdict(intent)
                    print('Actual quota 403 after partial apply; entire cohort restored without restart', flush=True)
                finally:
                    intent = await actuator.intent()
                    if intent is not None and operation_id == intent.operation_id and intent.state != 'rolled_back':
                        await actuator.rollback(intent.operation_id)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--child', action='store_true')
    parser.add_argument('--server')
    parser.add_argument('--ca')
    parser.add_argument('--token')
    parser.add_argument('--journal')
    parser.add_argument('--restore-intent', action='store_true')
    parser.add_argument('--quota-failure', action='store_true')
    args = parser.parse_args()
    if args.child:
        asyncio.run(child(args))
        return
    run_id = uuid.uuid4().hex[:12]
    runtime = ROOT / 'artifacts/runtime'
    ca, token = runtime / f'cohort-ca-{run_id}.crt', runtime / f'cohort-token-{run_id}.txt'
    report: dict[str, object] = {'status': 'STARTED', 'run_id': run_id, 'started_at': time.time(),
        'scope': 'Real cohort CPU/memory resize, accepted-intent Pod replacement reconciliation, rollback and process exit recovery. No comparative optimization claim.'}
    report['scenario'] = 'restore_intent' if args.restore_intent else 'quota_failure' if args.quota_failure else 'full_cohort_recovery'
    if args.restore_intent:
        report['scope'] = 'Restore the recorded previous cohort resources from durable intent'
    elif args.quota_failure:
        report['scope'] = 'Real ResourceQuota partial admission failure and cohort rollback without restart'
    evidence = ROOT / f'docs/evidence/phase-5-cohort-live-{run_id}.json'
    try:
        config = json.loads(kubectl('config', 'view', '--raw', '--minify', '-o', 'json'))
        cluster = config['clusters'][0]['cluster']
        ca.write_bytes(base64.b64decode(cluster['certificate-authority-data'], validate=True))
        token.write_text(kubectl('-n', REF.namespace, 'create', 'token', 'jvm-optimizer', '--duration=10m').strip(), encoding='utf-8')
        scenario = restore_intent if args.restore_intent else quota_failure if args.quota_failure else verify
        asyncio.run(scenario(cluster['server'], ca, token, run_id, report))
        report['status'] = 'PASS'
        print('PASS real cohort actuation and recovery', flush=True)
    except BaseException as exc:
        report['status'], report['error_type'], report['error'] = 'FAIL', type(exc).__name__, str(exc)
        raise
    finally:
        ca.unlink(missing_ok=True)
        token.unlink(missing_ok=True)
        report['finished_at'] = time.time()
        with evidence.open('x', encoding='utf-8') as handle:
            json.dump(report, handle, indent=2, ensure_ascii=False, allow_nan=False)
        print('Evidence: ' + str(evidence.relative_to(ROOT)), flush=True)


if __name__ == '__main__':
    main()
