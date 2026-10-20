"""Kill/terminate only an attested owned optimizer after real trial traffic starts."""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import time
from pathlib import Path

from smoke_kubernetes_writes import kubectl

ROOT = Path(__file__).resolve().parents[1]
NODES = {'jvm-opt-control-plane', 'jvm-opt-worker', 'jvm-opt-worker2'}

OBSERVE = r'''
import json,sys
from pathlib import Path
root=Path('/data')/sys.argv[1]; wanted=int(sys.argv[2]); events=[]
if not (root/'trials.jsonl').is_file():
 print(json.dumps({'trial':wanted,'ready':False})); sys.exit(0)
for line in (root/'trials.jsonl').read_text().splitlines():
 try: events.append(json.loads(line)['event'])
 except json.JSONDecodeError: break
begins=[e for e in events if e['kind']=='trial_begin' and e['proposal']['trial_id']==wanted]
result={'trial':wanted,'ready':False}
if begins:
 begin=begins[-1]; op=begin['operation_id']; own=[e for e in events if e.get('operation_id')==op]
 result.update({'operation_id':op,'safe_before':begin['safe_before'],'proposal':begin['proposal'],
  'route':begin['route'],'phase_event':own[-1]['kind']})
 raw=root/'requests'/f'trial-{wanted}-{op}.requests.jsonl'
 samples=[]; terminal=False
 if raw.exists():
  for line in raw.read_text().splitlines():
   try: value=json.loads(line)
   except json.JSONDecodeError: break
   if value['kind']=='request' and value['started_at'] is not None: samples.append(value)
   if value['kind'] in ('summary','interrupted'): terminal=True
 result.update({'started_request_records':len(samples),'raw_terminal':terminal,
  'last_request':samples[-1] if samples else None})
 result['ready']=own[-1]['kind']=='trial_measuring' and bool(samples) and not terminal
print(json.dumps(result))
'''


def docker(*args: str) -> str:
    result = subprocess.run(['docker', *args], capture_output=True, text=True, encoding='utf-8', timeout=30)
    if result.returncode:
        raise RuntimeError('Owned CRI fault command failed: ' + result.stderr[-1000:])
    return result.stdout


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--job', required=True)
    parser.add_argument('--session', required=True)
    parser.add_argument('--trial', type=int, required=True)
    parser.add_argument('--signal', choices=('kill', 'term'), required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    for name in (args.job, args.session):
        if re.fullmatch('[a-z0-9](?:[-a-z0-9]{0,61}[a-z0-9])?', name) is None:
            raise ValueError('Expected owned DNS-label name')
    if not args.job.startswith('jvm-optimizer-') or args.trial < 1:
        raise ValueError('Fault scope must be a dedicated optimizer Job and positive trial')
    report: dict[str, object] = {'status': 'STARTED', 'started_at': time.time(), 'job': args.job,
        'session': args.session, 'trial': args.trial, 'signal': args.signal, 'fault_injected': False}
    imported = json.loads((ROOT / 'docs/evidence/phase-6-oom-runner-import.json').read_bytes())
    try:
        job = json.loads(kubectl('-n', 'jvm-opt', 'get', 'job', args.job, '-o', 'json'))
        assert job['metadata']['labels']['app.kubernetes.io/name'] == 'jvm-optimizer'
        assert job['metadata']['labels']['jvm-opt/session'] == args.session
        report['job_uid'] = job['metadata']['uid']
        deadline = time.monotonic() + 150
        while True:
            pods = json.loads(kubectl('-n', 'jvm-opt', 'get', 'pods', '-l', 'job-name=' + args.job, '-o', 'json'))['items']
            assert len(pods) <= 1
            if pods and pods[0]['status']['phase'] in ('Succeeded', 'Failed'):
                raise RuntimeError('Optimizer exited before the requested physical fault')
            if pods and pods[0]['status']['phase'] == 'Running':
                pod = pods[0]
                observation = json.loads(kubectl('-n', 'jvm-opt', 'exec', pod['metadata']['name'], '-c', 'optimizer',
                    '--', 'python', '-c', OBSERVE, args.session, str(args.trial)))
                if observation['ready']:
                    break
                if observation.get('phase_event') in ('trial_decision', 'trial_complete'):
                    raise RuntimeError('Requested trial finished before the fault; no duplicate run is started')
            if time.monotonic() >= deadline:
                raise TimeoutError('Expected trial did not reach physical traffic under the bounded wait')
            time.sleep(0.5)
        metadata, spec = pod['metadata'], pod['spec']
        assert metadata['ownerReferences'][0]['uid'] == job['metadata']['uid']
        assert spec['serviceAccountName'] == 'jvm-optimizer' and spec['restartPolicy'] == 'Never'
        container = spec['containers'][0]
        assert len(spec['containers']) == 1 and container['name'] == 'optimizer'
        assert container['image'] == imported['cluster_reference'] and 'command' not in container
        assert container['args'][:2] == ['resume', '/config/run.json']
        assert container['args'][container['args'].index('--state-dir') + 1] == '/data/' + args.session
        assert int(container['args'][container['args'].index('--trials') + 1]) == args.trial
        node = spec['nodeName']
        assert node in NODES
        status = pod['status']['containerStatuses'][0]
        assert status['name'] == 'optimizer' and status['imageID'] in imported['nodes'][node]['repo_digests']
        identity = status['containerID']
        assert re.fullmatch('containerd://[a-f0-9]{64}', identity)
        cid = identity.removeprefix('containerd://')
        actual = json.loads(docker('exec', node, 'crictl', 'inspect', cid))['status']
        assert actual['state'] == 'CONTAINER_RUNNING'
        for key, expected in (('io.kubernetes.pod.uid', metadata['uid']), ('io.kubernetes.pod.namespace', 'jvm-opt'),
                              ('io.kubernetes.pod.name', metadata['name']), ('io.kubernetes.container.name', 'optimizer')):
            assert actual['labels'][key] == expected
        lease = json.loads(kubectl('-n', 'jvm-opt', 'get', 'lease', 'jvm-optimizer', '-o', 'json'))
        assert lease['spec']['holderIdentity']
        report.update({'pod': metadata['name'], 'pod_uid': metadata['uid'], 'node': node,
            'container_id': identity, 'observation_before_fault': observation, 'lease_before_fault': lease,
            'injected_at': time.time()})
        report['fault_requested'] = True
        if args.signal == 'kill':
            docker('exec', node, 'crictl', 'stop', '--timeout', '0', cid)
        else:
            kubectl('-n', 'jvm-opt', 'exec', metadata['name'], '-c', 'optimizer', '--', 'python', '-c',
                    'import os,signal; os.kill(1,signal.SIGTERM)')
        report['fault_injected'] = True
        deadline = time.monotonic() + 90
        while True:
            after = json.loads(docker('exec', node, 'crictl', 'inspect', cid))['status']
            if after['state'] == 'CONTAINER_EXITED':
                break
            if time.monotonic() >= deadline:
                raise TimeoutError('Main optimizer container did not actually exit after signal')
            time.sleep(0.5)
        report['main_container_exit'] = {key: after.get(key) for key in ('id', 'state', 'exitCode', 'reason', 'startedAt', 'finishedAt')}
        assert after['exitCode'] == (137 if args.signal == 'kill' else 0)
        deadline = time.monotonic() + 45
        while True:
            after_pod = json.loads(kubectl('-n', 'jvm-opt', 'get', 'pod', metadata['name'], '-o', 'json'))
            after_job = json.loads(kubectl('-n', 'jvm-opt', 'get', 'job', args.job, '-o', 'json'))
            assert after_pod['metadata']['uid'] == metadata['uid'] and after_job['metadata']['uid'] == job['metadata']['uid']
            expected = 'Failed' if args.signal == 'kill' else 'Complete'
            if any(value['type'] == expected and value['status'] == 'True' for value in after_job['status'].get('conditions', [])):
                break
            if time.monotonic() >= deadline:
                raise TimeoutError('Job did not publish the expected terminal condition')
            time.sleep(0.5)
        assert after_pod['status']['containerStatuses'][0]['restartCount'] == 0
        report.update({'status': 'PASS', 'pod_after': after_pod, 'job_after': after_job,
                       'lease_after_exit': json.loads(kubectl('-n', 'jvm-opt', 'get', 'lease', 'jvm-optimizer', '-o', 'json'))})
        print('PASS actual main optimizer exit' + str(after['exitCode']) + ' after real HTTP started; owned Job terminal, restart0', flush=True)
    except BaseException as exc:
        report.update({'status': 'FAIL', 'error_type': type(exc).__name__, 'error': str(exc)})
        raise
    finally:
        report['finished_at'] = time.time()
        args.output.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8', newline='\n')


if __name__ == '__main__':
    main()
