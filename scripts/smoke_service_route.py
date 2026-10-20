"""Read-only real TLS/ServiceAccount proof of exact Service backend attribution."""
from __future__ import annotations

import asyncio
import base64
import json
import sys
import time
import uuid
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for directory in ('.tools/python', 'src/optimizer-engine', 'src/load-generator'):
    sys.path.insert(0, str(ROOT / directory))

from smoke_kubernetes_writes import kubectl
from jvm_optimizer.kubernetes import KubernetesClient, KubernetesStatusError, RuntimeReader, WorkloadRef
from jvm_optimizer.service_route import ServiceIdentity, ServiceRef, ServiceRouteError, ServiceRouteReader

WORKLOAD = WorkloadRef('jvm-opt', 'jvm-platform-target', 'target',
                      'app.kubernetes.io/instance=jvm-platform,app.kubernetes.io/name=jvm-target')
SERVICE = ServiceRef('jvm-opt', 'jvm-platform-target')
ORIGIN = 'http://jvm-platform-target.jvm-opt.svc:8080'


async def verify(server: str, ca: Path, token: Path, report: dict[str, object]) -> None:
    async with KubernetesClient(server, ca_file=ca, token_file=token) as client:
        reader = RuntimeReader(client, WORKLOAD)
        routes = ServiceRouteReader(client, WORKLOAD, SERVICE, ORIGIN)
        pinned = await routes.identity()
        before = await reader.snapshot()
        first = await routes.prove(before, pinned)
        for path in ('/api/v1/namespaces/jvm-opt/services/unrelated', '/api/v1/namespaces/jvm-opt/secrets'):
            try:
                await client.get(path)
            except KubernetesStatusError as exc:
                if exc.status != 403:
                    raise AssertionError('Expected RBAC Forbidden for unrelated Service/Secrets') from exc
            else:
                raise AssertionError('Read exceeded the dedicated ServiceAccount scope')
        # Invalid identities/origins are rejected locally using genuine API objects;
        # no Service/EndpointSlice/Pod mutation is used to inject these faults.
        rejected: list[str] = []
        try:
            await routes.prove(before, ServiceIdentity(str(uuid.uuid4()), pinned.spec_sha256))
        except ServiceRouteError:
            rejected.append('wrong_pinned_service_uid')
        else:
            raise AssertionError('Foreign pinned Service UID was accepted')
        try:
            await ServiceRouteReader(client, WORKLOAD, SERVICE, 'http://127.0.0.1:8080').identity()
        except ServiceRouteError:
            rejected.append('unapproved_loopback_origin')
        else:
            raise AssertionError('A proxy origin was silently accepted as a direct Service')
        after = await reader.snapshot()
        before.window_to(after)
        second = await routes.prove(after, pinned)
        first.verify_bracket(second)
        report.update({'status': 'PASS', 'service_ref': asdict(SERVICE), 'origin': ORIGIN,
            'scope': 'Read-only control-plane Service/EndpointSlice/TLS/SA attribution; no HTTP throughput or equal-distribution claim',
            'before': asdict(before), 'after': asdict(after), 'route_before': asdict(first), 'route_after': asdict(second),
            'rbac_forbidden': ['unrelated_service', 'secrets'], 'rejected': rejected})


def main() -> None:
    run_id = uuid.uuid4().hex[:12]
    runtime = ROOT / 'artifacts/runtime'
    ca, token = runtime / f'route-ca-{run_id}.crt', runtime / f'route-token-{run_id}.txt'
    report: dict[str, object] = {'status': 'STARTED', 'run_id': run_id, 'started_at': time.time()}
    evidence = ROOT / f'docs/evidence/phase-6-service-route-live-{run_id}.json'
    try:
        config = json.loads(kubectl('config', 'view', '--raw', '--minify', '-o', 'json'))
        cluster = config['clusters'][0]['cluster']
        ca.write_bytes(base64.b64decode(cluster['certificate-authority-data'], validate=True))
        token.write_text(kubectl('-n', WORKLOAD.namespace, 'create', 'token', 'jvm-optimizer', '--duration=10m').strip(), encoding='utf-8')
        asyncio.run(verify(cluster['server'], ca, token, report))
        print('PASS exact real Service/EndpointSlice cohort with TLS and limited ServiceAccount', flush=True)
    except BaseException as exc:
        report['status'], report['error_type'] = 'FAIL', type(exc).__name__
        raise
    finally:
        ca.unlink(missing_ok=True)
        token.unlink(missing_ok=True)
        report['credentials_removed'] = not ca.exists() and not token.exists()
        report['finished_at'] = time.time()
        with evidence.open('x', encoding='utf-8') as handle:
            json.dump(report, handle, ensure_ascii=False, indent=2, allow_nan=False)
            handle.write('\n')
        print('Evidence: ' + str(evidence.relative_to(ROOT)), flush=True)


if __name__ == '__main__':
    main()
