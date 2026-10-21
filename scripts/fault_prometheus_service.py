"""Bounded real Prometheus Service transport outage with durable guarded restore."""
from __future__ import annotations

import argparse
import json
import os
import re
import time
import uuid
from pathlib import Path
from urllib.parse import quote

from fault_optimizer_process import OBSERVE
from smoke_kubernetes_writes import kubectl

ROOT = Path(__file__).resolve().parents[1]
NAMESPACE, SERVICE = 'monitoring', 'jvm-monitoring-prometheus'
MARKER = 'research.jvm-opt/prometheus-fault'
LABEL = 'research.jvm-opt/fault'

PROBE = r'''
import json,urllib.request,urllib.error
opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
try:
 with opener.open('http://jvm-monitoring-prometheus.monitoring.svc:9090/-/ready',timeout=2) as response:
  result={'reachable':True,'status':response.status}
except (urllib.error.URLError,TimeoutError,OSError) as error:
 result={'reachable':False,'error_type':type(error).__name__}
print(json.dumps(result))
'''


def save(path: Path, value: object) -> None:
    temporary = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        with temporary.open('x', encoding='utf-8', newline='\n') as file:
            json.dump(value, file, indent=2, allow_nan=False)
            file.write('\n')
            file.flush()
            os.fsync(file.fileno())
        for attempt in range(100):
            try:
                os.replace(temporary, path)
                break
            except PermissionError:
                # Brief Windows readers can lack delete sharing. The old backup
                # stays intact while replacement is retried under a 1s budget.
                if attempt == 99:
                    raise
                time.sleep(0.01)
    finally:
        temporary.unlink(missing_ok=True)


def service() -> dict:
    value = json.loads(kubectl('-n', NAMESPACE, 'get', 'service', SERVICE, '-o', 'json'))
    assert value['metadata']['name'] == SERVICE and value['metadata']['namespace'] == NAMESPACE
    assert value['metadata']['annotations']['meta.helm.sh/release-name'] == 'jvm-monitoring'
    assert value['metadata']['labels']['app.kubernetes.io/managed-by'] == 'Helm'
    return value


def endpoints() -> int:
    slices = json.loads(kubectl('-n', NAMESPACE, 'get', 'endpointslices', '-l',
        'kubernetes.io/service-name=' + SERVICE, '-o', 'json'))['items']
    return sum(bool(endpoint.get('addresses')) and endpoint.get('conditions', {}).get('ready') is not False
               for item in slices for endpoint in (item.get('endpoints') or []))


def patch(operations: list[dict], nonce: str, suffix: str) -> None:
    assert re.fullmatch('[a-f0-9]{32}', nonce)
    path = ROOT / 'artifacts/runtime' / ('prom-fault-' + nonce + '-' + suffix + '.json')
    save(path, operations)
    kubectl('-n', NAMESPACE, 'patch', 'service', SERVICE, '--type=json', '--patch-file', str(path))


def restore(report: dict) -> None:
    original, current = report['service_before'], service()
    assert original['metadata']['name'] == SERVICE and original['metadata']['namespace'] == NAMESPACE
    assert original['metadata']['uid'] == current['metadata']['uid']
    assert original['spec']['selector']['operator.prometheus.io/name'] == SERVICE
    nonce = report['fault_id']
    marker = current['metadata'].get('annotations', {}).get(MARKER)
    if marker is None and current['spec']['selector'] == original['spec']['selector']:
        report['restore'] = 'already_original'
        return
    if marker != nonce or current['spec']['selector'] != report['fault_selector']:
        raise RuntimeError('Prometheus Service changed outside this fault; refusing blind restore')
    pointer = '/metadata/annotations/' + MARKER.replace('~', '~0').replace('/', '~1')
    patch([{'op': 'test', 'path': '/metadata/uid', 'value': original['metadata']['uid']},
           {'op': 'test', 'path': '/metadata/resourceVersion', 'value': current['metadata']['resourceVersion']},
           {'op': 'test', 'path': pointer, 'value': nonce},
           {'op': 'replace', 'path': '/spec/selector', 'value': original['spec']['selector']},
           {'op': 'remove', 'path': pointer}], nonce, 'restore')
    actual = service()
    assert actual['spec']['selector'] == original['spec']['selector']
    assert MARKER not in actual['metadata'].get('annotations', {})
    report.update({'restore': 'original_selector_restored', 'service_after_restore': actual, 'restored_at': time.time()})


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--job')
    parser.add_argument('--session')
    parser.add_argument('--trial', type=int)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--restore-only', action='store_true')
    args = parser.parse_args()
    if not args.output.resolve().is_relative_to(ROOT):
        raise ValueError('Fault backup/report must stay inside the workspace')
    if args.restore_only:
        report = json.loads(args.output.read_bytes())
        restore(report)
        report.update({'status_before_explicit_restore': report.get('status'), 'status': 'RESTORED',
                       'explicit_restore_at': time.time()})
        save(args.output, report)
        print('PASS guarded original Prometheus selector restored')
        return
    if args.output.exists():
        raise ValueError('Existing fault backup must never be overwritten by a new campaign')
    for name in (args.job, args.session):
        if not isinstance(name, str) or re.fullmatch('[a-z0-9](?:[-a-z0-9]{0,61}[a-z0-9])?', name) is None:
            raise ValueError('Owned Job and session names are required')
    assert args.job.startswith('jvm-optimizer-') and args.trial is not None and args.trial > 0
    report = {'status': 'STARTED', 'fault_id': uuid.uuid4().hex, 'started_at': time.time(),
        'job': args.job, 'session': args.session, 'trial': args.trial,
        'scope': 'Real Service no-backend transport outage; Prometheus process/collection remain running'}
    save(args.output, report)
    requested = False
    try:
        job = json.loads(kubectl('-n', 'jvm-opt', 'get', 'job', args.job, '-o', 'json'))
        assert job['metadata']['labels']['jvm-opt/session'] == args.session
        assert job['metadata']['labels']['app.kubernetes.io/name'] == 'jvm-optimizer'
        deadline = time.monotonic() + 150
        while True:
            pods = json.loads(kubectl('-n', 'jvm-opt', 'get', 'pods', '-l', 'job-name=' + args.job, '-o', 'json'))['items']
            assert len(pods) <= 1
            if pods and pods[0]['status']['phase'] in ('Succeeded', 'Failed'):
                raise RuntimeError('Optimizer exited before the transport outage')
            if pods and pods[0]['status']['phase'] == 'Running':
                pod = pods[0]
                observed = json.loads(kubectl('-n', 'jvm-opt', 'exec', pod['metadata']['name'], '-c', 'optimizer',
                    '--', 'python', '-c', OBSERVE, args.session, str(args.trial)))
                if observed['ready']:
                    break
                if observed.get('phase_event') in ('trial_decision', 'trial_complete'):
                    raise RuntimeError('Requested trial already finished; no outage injected')
            if time.monotonic() >= deadline:
                raise TimeoutError('Optimizer did not start physical trial traffic')
            time.sleep(0.5)
        assert pod['metadata']['ownerReferences'][0]['uid'] == job['metadata']['uid']
        assert pod['spec']['serviceAccountName'] == 'jvm-optimizer'
        container = pod['spec']['containers'][0]
        imported = json.loads((ROOT / 'docs/evidence/phase-6-oom-runner-import.json').read_bytes())
        assert container['name'] == 'optimizer' and container['image'] == imported['cluster_reference']
        assert container['args'][:2] == ['resume', '/config/run.json']
        assert container['args'][container['args'].index('--state-dir') + 1] == '/data/' + args.session
        assert int(container['args'][container['args'].index('--trials') + 1]) == args.trial
        original = service()
        assert MARKER not in original['metadata'].get('annotations', {})
        assert original['spec']['selector'] and endpoints() > 0
        selector = ','.join(key + '=' + value for key, value in original['spec']['selector'].items())
        prometheus = json.loads(kubectl('-n', NAMESPACE, 'get', 'pods', '-l', selector, '-o', 'json'))['items']
        assert prometheus and all(value['status']['phase'] == 'Running' for value in prometheus)
        fault_selector = original['spec']['selector'] | {LABEL: report['fault_id']}
        report.update({'service_before': original, 'fault_selector': fault_selector, 'optimizer_pod_uid': pod['metadata']['uid'],
            'optimizer_pod': pod['metadata']['name'], 'job_uid': job['metadata']['uid'], 'observation_before_fault': observed,
            'prometheus_pod_uids_before': [value['metadata']['uid'] for value in prometheus],
            'prometheus_processes_before': {value['metadata']['uid']: [(c['name'], c['containerID'], c['restartCount'])
                for c in value['status']['containerStatuses'] if c['name'] == 'prometheus'] for value in prometheus},
            'stage': 'backup_fsynced'})
        save(args.output, report)
        pointer = '/metadata/annotations/' + MARKER.replace('~', '~0').replace('/', '~1')
        change = [{'op': 'test', 'path': '/metadata/uid', 'value': original['metadata']['uid']},
                  {'op': 'test', 'path': '/metadata/resourceVersion', 'value': original['metadata']['resourceVersion']},
                  {'op': 'add', 'path': pointer, 'value': report['fault_id']},
                  {'op': 'replace', 'path': '/spec/selector', 'value': fault_selector}]
        requested = True
        report['stage'] = 'fault_requested'
        save(args.output, report)
        patch(change, report['fault_id'], 'inject')
        deadline = time.monotonic() + 20
        while endpoints():
            if time.monotonic() >= deadline:
                raise TimeoutError('Prometheus Service retained ready backends')
            time.sleep(0.25)
        probe = json.loads(kubectl('-n', 'jvm-opt', 'exec', pod['metadata']['name'], '-c', 'optimizer', '--', 'python', '-c', PROBE))
        assert probe['reachable'] is False
        report.update({'stage': 'outage_verified', 'empty_ready_endpoints': True, 'driver_http_probe': probe, 'outage_verified_at': time.time()})
        save(args.output, report)
        print('PASS actual driver Prometheus origin unreachable, no ready Service endpoints; bounded restore armed', flush=True)
        deadline = time.monotonic() + 240
        while True:
            actual = json.loads(kubectl('-n', 'jvm-opt', 'get', 'job', args.job, '-o', 'json'))
            assert actual['metadata']['uid'] == job['metadata']['uid']
            if any(value['type'] in ('Failed', 'Complete') and value['status'] == 'True' for value in actual['status'].get('conditions', [])):
                break
            if time.monotonic() >= deadline:
                raise TimeoutError('Optimizer did not finish during bounded Prometheus outage')
            time.sleep(1)
        report.update({'job_after_outage': actual, 'stage': 'controller_terminal', 'controller_terminal_at': time.time()})
        save(args.output, report)
    except BaseException as exc:
        report.update({'status': 'FAIL', 'error_type': type(exc).__name__, 'error': str(exc)})
        raise
    finally:
        try:
            if requested:
                restore(report)
            report['finished_at'] = time.time()
        except BaseException as restore_error:
            report.update({'status': 'RESTORE_REQUIRED', 'restore_error_type': type(restore_error).__name__,
                           'restore_error': str(restore_error)})
            raise
        finally:
            save(args.output, report)
    try:
        deadline = time.monotonic() + 45
        while not endpoints():
            if time.monotonic() >= deadline:
                raise TimeoutError('Original selector restored but ready Prometheus endpoints did not return')
            time.sleep(0.25)
        query = quote('up', safe='')
        ready = json.loads(kubectl('get', '--raw', '/api/v1/namespaces/monitoring/services/http:' + SERVICE + ':9090/proxy/api/v1/query?query=' + query))
        assert ready['status'] == 'success'
        after_pods = json.loads(kubectl('-n', NAMESPACE, 'get', 'pods', '-l', selector, '-o', 'json'))['items']
        assert {value['metadata']['uid'] for value in after_pods} == set(report['prometheus_pod_uids_before'])
        processes = {value['metadata']['uid']: [(c['name'], c['containerID'], c['restartCount'])
                     for c in value['status']['containerStatuses'] if c['name'] == 'prometheus'] for value in after_pods}
        assert processes == report['prometheus_processes_before']
        report.update({'status': 'PASS', 'prometheus_service_healthy_after': True,
                       'prometheus_processes_unchanged': True, 'finished_at': time.time()})
    except BaseException as exc:
        report.update({'status': 'FAIL', 'error_type': type(exc).__name__, 'error': str(exc)})
        raise
    finally:
        save(args.output, report)
    print('PASS original Prometheus Service selector restored, API healthy, same server Pods; inspect optimizer journals for learning/rollback', flush=True)


if __name__ == '__main__':
    main()
