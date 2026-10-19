"""Real VPA Off/Recreate/interlock proof and conditional restoration of the own workload."""
from __future__ import annotations

import asyncio
import base64
import copy
from dataclasses import asdict
import json
import time
import uuid

from vpa_environment import ROOT, kubectl as operator_kubectl, owned_cluster, yaml
from smoke_cohort_actuation import REF, LEASE_POLICY, ready
from jvm_optimizer.actuation import INTENT_ANNOTATION, ROLLOUT_ANNOTATION, InPlaceActuator, configuration_of
from jvm_optimizer.coordination import CompetingController, KubernetesLease, check_capabilities
from jvm_optimizer.journal import Journal
from jvm_optimizer.kubernetes import KubernetesClient, KubernetesTransition, RuntimeReader
from jvm_optimizer.rollout import RolloutActuator

DEPLOYMENT_PATH = '/apis/apps/v1/namespaces/jvm-opt/deployments/jvm-platform-target'
VPA_NAME = 'jvm-target-baseline'
VPA_PATH = '/apis/autoscaling.k8s.io/v1/namespaces/jvm-opt/verticalpodautoscalers/' + VPA_NAME
OWNER_LABEL = 'research.jvm-opt/vpa-run'


async def operator(*args: str, stdin: str | None = None) -> str:
    return await asyncio.to_thread(operator_kubectl, *args, stdin=stdin)


def reset_patch(current: dict, baseline: dict, run_id: str) -> list[dict]:
    """Maintenance reset is permitted only while the captured workload is unchanged."""
    if current['metadata']['uid'] != baseline['metadata']['uid'] or current['spec'] != baseline['spec']:
        raise RuntimeError('External Deployment change: refusing to overwrite it during VPA teardown')
    old_annotations = baseline['metadata'].get('annotations', {})
    annotations = current['metadata'].get('annotations', {})
    for name in (INTENT_ANNOTATION, ROLLOUT_ANNOTATION):
        if annotations.get(name) != old_annotations.get(name):
            raise RuntimeError('Durable intent changed during VPA baseline')
    spec = copy.deepcopy(baseline['spec'])
    spec['template'].setdefault('metadata', {}).setdefault('annotations', {})['research.jvm-opt/vpa-baseline-reset'] = run_id
    patch = [{'op': 'test', 'path': '/metadata/uid', 'value': current['metadata']['uid']},
             {'op': 'test', 'path': '/metadata/resourceVersion', 'value': current['metadata']['resourceVersion']},
             {'op': 'replace', 'path': '/spec', 'value': spec}]
    for name in (INTENT_ANNOTATION, ROLLOUT_ANNOTATION):
        if name in annotations:
            patch.append({'op': 'remove', 'path': '/metadata/annotations/' + name.replace('~', '~0').replace('/', '~1')})
    return patch


async def set_mode(client: KubernetesClient, uid: str, run_id: str, mode: str) -> dict:
    current = await client.get(VPA_PATH)
    if current['metadata']['uid'] != uid or current['metadata'].get('labels', {}).get(OWNER_LABEL) != run_id:
        raise RuntimeError('VPA identity changed; no external VPA may be modified')
    patch = [{'op': 'test', 'path': '/metadata/uid', 'value': uid},
             {'op': 'test', 'path': '/metadata/resourceVersion', 'value': current['metadata']['resourceVersion']},
             {'op': 'replace', 'path': '/spec/updatePolicy/updateMode', 'value': mode}]
    # Operator benchmark harness can manage this VPA; optimizer SA cannot write it.
    return json.loads(await operator('patch', 'vpa', VPA_NAME, '-n', REF.namespace,
                                     '--type=json', '-p', json.dumps(patch), '-o', 'json'))


async def verify(server, ca, token, run_id, report):
    async with KubernetesClient(server, ca_file=ca, token_file=token) as client:
        with Journal(ROOT / f'docs/evidence/phase-5-vpa-journal-{run_id}.jsonl') as journal:
            async with KubernetesLease(client, REF.namespace, policy=LEASE_POLICY, acquire_timeout_s=70) as lease:
                actor = RolloutActuator(client, REF, lease, journal)
                await check_capabilities(client, REF)
                before = await actor.recover()
                baseline_config = configuration_of(before)
                baseline = await client.get(DEPLOYMENT_PATH)
                # A template that differs from actual resources needs promotion
                # before the VPA baseline, not an unrecorded change during teardown.
                container = next(c for c in baseline['spec']['template']['spec']['containers'] if c['name'] == REF.container)
                if before.pods[0].desired_resources.to_api() != container['resources']:
                    # API quantities can be canonically different spellings.
                    from jvm_optimizer.kubernetes import ContainerResources
                    if ContainerResources.parse(container['resources']) != before.pods[0].desired_resources:
                        raise RuntimeError('Promote accepted actual resources before the VPA baseline')
                existing = await operator('get', 'vpa', VPA_NAME, '-n', REF.namespace, '--ignore-not-found', '-o', 'json')
                if existing.strip():
                    raise RuntimeError('Existing VPA baseline requires explicit recovery; refusing another experiment')
                source = yaml.safe_load((ROOT / 'infra/k8s/vpa/baseline-off.yaml').read_text(encoding='utf-8'))
                source['metadata']['labels'] = {OWNER_LABEL: run_id}
                journal.append({'kind': 'vpa_baseline_begin', 'run_id': run_id, 'baseline_deployment': baseline, 'baseline_runtime': asdict(before)})
                report['baseline'] = asdict(before)
                uid = None
                try:
                    created = json.loads(await operator('create', '-f', '-', '-o', 'json', stdin=json.dumps(source)))
                    uid = created['metadata']['uid']
                    journal.append({'kind': 'vpa_created', 'uid': uid})
                    deadline = time.monotonic() + 180
                    while True:
                        recommendation = await client.get(VPA_PATH)
                        status = recommendation.get('status', {})
                        conditions = status.get('conditions', [])
                        if any(c.get('type') == 'ConfigUnsupported' and c.get('status') == 'True' for c in conditions):
                            raise RuntimeError('VPA reported unsupported configuration')
                        if (any(c.get('type') == 'RecommendationProvided' and c.get('status') == 'True' for c in conditions)
                                and status.get('recommendation', {}).get('containerRecommendations')):
                            break
                        if time.monotonic() >= deadline:
                            raise TimeoutError('VPA did not produce a real recommendation')
                        await asyncio.sleep(2)
                    after_off = await ready(actor.reader)
                    if before.identities != after_off.identities or configuration_of(after_off) != baseline_config:
                        raise AssertionError('Off mode altered the actual runtime')
                    report['off_recommendation'] = recommendation
                    journal.append({'kind': 'vpa_off_verified', 'vpa': recommendation, 'runtime': asdict(after_off)})
                    print('Off: real recommendation obtained; actual resources unchanged', flush=True)
                    report['active_vpa'] = await set_mode(client, uid, run_id, 'Recreate')
                    for name, actuator in [('rollout', actor), ('inplace', InPlaceActuator(client, REF, lease, journal))]:
                        try:
                            await actuator.apply(baseline_config, 501)
                        except CompetingController:
                            journal.append({'kind': 'vpa_interlock_verified', 'actuator': name})
                        else:
                            raise AssertionError('Active VPA did not block ' + name)
                    print('Recreate: both own actuators blocked by competing-controller guard', flush=True)
                    deadline = time.monotonic() + 240
                    old_uids = {p.uid for p in before.identities}
                    samples = []
                    while True:
                        dep = await client.get(DEPLOYMENT_PATH)
                        samples.append({'time': time.time(), 'deployment_status': dep.get('status')})
                        try:
                            actual = await actor.reader.snapshot()
                        except KubernetesTransition:
                            actual = None
                        if actual is not None and not any(p.identity.uid in old_uids for p in actual.pods):
                            valid = True
                            for pod in actual.pods:
                                r = pod.desired_resources
                                valid = valid and (r == pod.applied_resources and 100 <= r.cpu_request_m <= 800
                                    and 640 * 1024 ** 2 <= r.memory_request_bytes <= 768 * 1024 ** 2
                                    and r.cpu_limit_m == baseline_config.cpu_limit_m
                                    and r.memory_limit_bytes == baseline_config.memory_limit_mib * 1024 ** 2
                                    and pod.initial_heap_bytes == baseline_config.xms_mib * 1024 ** 2
                                    and pod.maximum_heap_bytes == baseline_config.xmx_mib * 1024 ** 2)
                            if valid:
                                break
                        if time.monotonic() >= deadline:
                            raise TimeoutError('VPA Recreate did not replace all pods with applied recommended resources')
                        await asyncio.sleep(2)
                    report['recreate_applied'] = asdict(actual)
                    report['availability_samples'] = samples
                    report['final_recommendation'] = await client.get(VPA_PATH)
                    journal.append({'kind': 'vpa_update_verified', 'runtime': asdict(actual)})
                    print('Recreate: all replacement Pods have applied VPA requests; heap and limits preserved', flush=True)
                finally:
                    if uid is not None:
                        await set_mode(client, uid, run_id, 'Off')
                        await check_capabilities(client, REF)
                        # Allow watcher propagation; the actual-resource check
                        # below, not this delay, is the authoritative proof.
                        await asyncio.sleep(5)
                        current = await client.get(DEPLOYMENT_PATH)
                        patch = reset_patch(current, baseline, run_id)
                        journal.append({'kind': 'vpa_maintenance_reset_begin', 'archived_annotations': baseline['metadata'].get('annotations', {}), 'patch': patch})
                        await lease.ensure_held()
                        await client.patch(DEPLOYMENT_PATH, current, patch[2:])
                        restored = await ready(RuntimeReader(client, REF))
                        if configuration_of(restored) != baseline_config or any(p.uid in {i.uid for i in before.identities} for p in restored.identities):
                            raise AssertionError('VPA teardown failed to restore original actual baseline on new JVMs')
                        report['restored'] = asdict(restored)
                        journal.append({'kind': 'vpa_maintenance_reset_verified', 'runtime': asdict(restored)})
                        # Keep the known Off VPA as a transparent recommender;
                        # subsequent baselines require explicit review of it.
                        print('Off restored; conditional maintenance rollout returned original JVM/resources', flush=True)


def main():
    owned_cluster()
    run_id = uuid.uuid4().hex[:12]
    ca, token = (ROOT / f'artifacts/runtime/vpa-{name}-{run_id}.{suffix}' for name, suffix in [('ca', 'crt'), ('token', 'txt')])
    report = {'status': 'STARTED', 'run_id': run_id, 'started_at': time.time(),
              'scope': 'Functional VPA policy/interlock/application proof on idle target; no optimization or SLO efficacy claim'}
    try:
        config = json.loads(operator_kubectl('config', 'view', '--raw', '--minify', '-o', 'json'))
        cluster = config['clusters'][0]['cluster']
        ca.write_bytes(base64.b64decode(cluster['certificate-authority-data'], validate=True))
        token.write_text(operator_kubectl('create', 'token', 'jvm-optimizer', '-n', REF.namespace, '--duration=15m').strip(), encoding='utf-8')
        asyncio.run(verify(cluster['server'], ca, token, run_id, report))
        report['status'] = 'PASS'
    except BaseException as exc:
        report.update(status='FAIL', error_type=type(exc).__name__, error=str(exc))
        raise
    finally:
        ca.unlink(missing_ok=True)
        token.unlink(missing_ok=True)
        report['finished_at'] = time.time()
        path = ROOT / f'docs/evidence/phase-5-vpa-live-{run_id}.json'
        path.write_text(json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False) + '\n', encoding='utf-8')
        print('Evidence: ' + str(path.relative_to(ROOT)), flush=True)


if __name__ == '__main__':
    main()
