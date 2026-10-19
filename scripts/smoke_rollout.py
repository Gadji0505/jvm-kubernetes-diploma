"""Real JVM heap rollout, in-place promotion, failed rollout and crash recovery."""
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

from smoke_kubernetes_writes import ROOT, kubectl
from smoke_cohort_actuation import REF, LEASE_POLICY, ready
from jvm_optimizer.actuation import ActuationError, InPlaceActuator, configuration_of
from jvm_optimizer.coordination import KubernetesLease
from jvm_optimizer.journal import Journal
from jvm_optimizer.kubernetes import KubernetesClient, RuntimeReader
from jvm_optimizer.rollout import RolloutActuator, RolloutPolicy


async def child(args):
    async with KubernetesClient(args.server, ca_file=Path(args.ca), token_file=Path(args.token)) as client:
        with Journal(Path(args.journal)) as journal:
            async with KubernetesLease(client, REF.namespace, policy=LEASE_POLICY) as lease:
                actor = RolloutActuator(client, REF, lease, journal)
                baseline = configuration_of(await ready(actor.reader))
                result = await actor.apply(replace(baseline, xms_mib=192, xmx_mib=640), 20)
                print(json.dumps({'operation_id': result.intent.operation_id, 'state': result.intent.state}), flush=True)
                os._exit(23)


async def restore_baseline(client, baseline, run_id, report):
    with Journal(ROOT / f'docs/evidence/phase-5-rollout-cleanup-{run_id}.jsonl') as journal:
        async with KubernetesLease(client, REF.namespace, policy=LEASE_POLICY, acquire_timeout_s=70) as lease:
            actor = RolloutActuator(client, REF, lease, journal)
            recovered = await actor.recover()
            if configuration_of(recovered) != baseline:
                result = await actor.apply(baseline, 999)
                await actor.accept(result.intent.operation_id)
            final = await ready(actor.reader)
            if configuration_of(final) != baseline:
                raise AssertionError('Final cleanup did not restore the original actual baseline')
            report['final_restored'] = asdict(final)


async def verify(args, server, ca, token, run_id, report):
    async with KubernetesClient(server, ca_file=ca, token_file=token) as client:
        initial = await ready(RuntimeReader(client, REF))
        baseline = configuration_of(initial)
        report['baseline'] = asdict(initial)
        if args.scenario == 'recover':
            with Journal(ROOT / f'docs/evidence/phase-5-rollout-recover-{run_id}.jsonl') as journal:
                async with KubernetesLease(client, REF.namespace, policy=LEASE_POLICY, acquire_timeout_s=70) as lease:
                    actor = RolloutActuator(client, REF, lease, journal)
                    intent = await actor.intent()
                    report['pending'] = asdict(intent) if intent else None
                    report['recovered'] = asdict(await actor.recover())
            return
        try:
            if args.scenario == 'crash':
                path = ROOT / f'docs/evidence/phase-5-rollout-crash-{run_id}.jsonl'
                command = [sys.executable, str(Path(__file__).resolve()), '--child', '--server', server,
                    '--ca', str(ca), '--token', str(token), '--journal', str(path)]
                result = await asyncio.to_thread(subprocess.run, command, capture_output=True, text=True, encoding='utf-8',
                    timeout=150, creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0)
                (ROOT / f'docs/evidence/phase-5-rollout-crash-process-{run_id}.txt').write_text(result.stdout + result.stderr, encoding='utf-8')
                report['process_exit_code'] = result.returncode
                if result.returncode != 23:
                    raise AssertionError('Child did not reach the deliberate rollout crash')
                print('Rollout child exited 23; observing Lease expiry before recovery', flush=True)
                started = time.perf_counter()
                with Journal(ROOT / f'docs/evidence/phase-5-rollout-fresh-journal-{run_id}.jsonl') as journal:
                    async with KubernetesLease(client, REF.namespace, policy=LEASE_POLICY, acquire_timeout_s=45) as lease:
                        actor = RolloutActuator(client, REF, lease, journal)
                        report['pending'] = asdict(await actor.intent())
                        restored = await actor.recover()
                        report['crash_recovered'] = asdict(restored)
                        if configuration_of(restored) != baseline:
                            raise AssertionError('New rollout process did not restore previous actual config')
                report['recovery_elapsed_s'] = time.perf_counter() - started
                print('Fresh process and journal restored the previous heap/template', flush=True)
                return
            with Journal(ROOT / f'docs/evidence/phase-5-rollout-journal-{run_id}.jsonl') as journal:
                async with KubernetesLease(client, REF.namespace, policy=LEASE_POLICY, acquire_timeout_s=70) as lease:
                    actor = RolloutActuator(client, REF, lease, journal, RolloutPolicy(timeout_s=90))
                    await actor.recover()
                    if args.scenario == 'qos':
                        guaranteed = replace(baseline, cpu_request_m=baseline.cpu_limit_m,
                                             memory_request_mib=baseline.memory_limit_mib)
                        result = await actor.apply(guaranteed, 11)
                        if not all(p.qos_class == 'Guaranteed' for p in result.after.pods):
                            raise AssertionError('Actual Pod QoS did not become Guaranteed through rollout')
                        report['guaranteed_rollout'] = asdict(result)
                        restored = await actor.rollback(result.intent.operation_id)
                        if any(a.qos_class != b.qos_class for a, b in zip(initial.pods, restored.pods, strict=True)):
                            raise AssertionError('Rollback did not restore the original QoS class')
                        report['qos_restored'] = asdict(restored)
                        print('Actual Guaranteed QoS verified; original QoS restored through rollout', flush=True)
                        return
                    if args.scenario == 'quota':
                        candidate = replace(baseline, cpu_request_m=3000, cpu_limit_m=3500)
                        try:
                            await actor.apply(candidate, 10)
                        except ActuationError as exc:
                            report['failure_type'] = type(exc).__name__
                            intent = await actor.intent()
                            if intent is None or intent.state != 'rolled_back':
                                raise AssertionError('Failed rollout was not rolled back')
                            if configuration_of(await ready(actor.reader)) != baseline:
                                raise AssertionError('Actual baseline not restored after failed rollout')
                            report['failed_rollout_intent'] = asdict(intent)
                            report['failure_events'] = json.loads(kubectl('-n', REF.namespace, 'get', 'events', '-o', 'json'))
                        else:
                            raise AssertionError('Expected ResourceQuota to prevent completing the requested rollout')
                        print('Actual failed rollout restored previous configuration', flush=True)
                        return
                    inplace = InPlaceActuator(client, REF, lease, journal)
                    accepted_config = replace(baseline, cpu_request_m=baseline.cpu_request_m + 100,
                                               cpu_limit_m=baseline.cpu_limit_m + 100)
                    resource_trial = await inplace.apply(accepted_config, 1)
                    await inplace.accept(resource_trial.intent.operation_id)
                    promotion = await actor.apply(accepted_config, 2)
                    await actor.accept(promotion.intent.operation_id)
                    if not promotion.requires_new_pods or promotion.intent.archived_resource_intent is None:
                        raise AssertionError('Promotion must commit the accepted Pod-only resources through rollout')
                    report['promotion'] = asdict(promotion)
                    print('Accepted in-place config promoted into Deployment template', flush=True)
                    heap_config = replace(accepted_config, xms_mib=192, xmx_mib=640)
                    changed = await actor.apply(heap_config, 3)
                    if configuration_of(changed.after) != heap_config or not changed.requires_new_pods:
                        raise AssertionError('Actual JVM heap did not change through a complete rollout')
                    report['heap_rollout'] = asdict(changed)
                    report['heap_rollback'] = asdict(await actor.rollback(changed.intent.operation_id))
                    if configuration_of(await ready(actor.reader)) != accepted_config:
                        raise AssertionError('Heap rollback restored stale template resources instead of prior actual config')
                    print('Actual Xms192m/Xmx640m verified; previous accepted config restored', flush=True)
        finally:
            await restore_baseline(client, baseline, run_id, report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--scenario', choices=('normal', 'quota', 'crash', 'qos', 'recover'), default='normal')
    parser.add_argument('--child', action='store_true')
    parser.add_argument('--server')
    parser.add_argument('--ca')
    parser.add_argument('--token')
    parser.add_argument('--journal')
    args = parser.parse_args()
    if args.child:
        asyncio.run(child(args))
        return
    run_id = uuid.uuid4().hex[:12]
    runtime = ROOT / 'artifacts/runtime'
    ca, token = runtime / f'rollout-ca-{run_id}.crt', runtime / f'rollout-token-{run_id}.txt'
    evidence = ROOT / f'docs/evidence/phase-5-rollout-live-{run_id}.json'
    report: dict[str, object] = {'status': 'STARTED', 'run_id': run_id, 'scenario': args.scenario,
        'started_at': time.time(), 'scope': 'Functional JVM/template rollout and restoration on the owned cluster; no optimizer efficacy claim'}
    try:
        config = json.loads(kubectl('config', 'view', '--raw', '--minify', '-o', 'json'))
        cluster = config['clusters'][0]['cluster']
        ca.write_bytes(base64.b64decode(cluster['certificate-authority-data'], validate=True))
        token.write_text(kubectl('-n', REF.namespace, 'create', 'token', 'jvm-optimizer', '--duration=10m').strip(), encoding='utf-8')
        asyncio.run(verify(args, cluster['server'], ca, token, run_id, report))
        report['status'] = 'PASS'
        print('PASS real rollout scenario: ' + args.scenario, flush=True)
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
