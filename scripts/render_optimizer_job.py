"""Render an isolated optimizer Job/config/PVC; never mutate Kubernetes here."""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for directory in ('.tools/python', 'src/optimizer-engine', 'src/load-generator'):
    sys.path.insert(0, str(ROOT / directory))

from jvm_optimizer.campaign_schedule import BoundCampaign, load_plan
from jvm_optimizer.configuration import (CampaignConfiguration, execution_configuration,
    load_configuration, validate_trial_budget)
from jvm_optimizer.telemetry import validate_dns


def render(config: CampaignConfiguration, *, image: str, job: str, session: str,
           mode: str, claim: str = 'jvm-optimizer-state', create_claim: bool = False,
           trials: int | None = None, scales: tuple[float, ...] | None = None,
           reset_failure_budget: bool = False, campaign: BoundCampaign | None = None,
           active_deadline_seconds: int = 7200) -> dict[str, object]:
    """Each Job is a single attempt, never an automatic destructive retry.

    A session identifies the same durable subdirectory across new/resume/recover;
    job names identify individual processes. PVC and config objects are explicit.
    """
    for name in (job, session, claim):
        validate_dns(name)
    if len(job) > 52:
        raise ValueError('Job name must leave room for controller-generated Pod names')
    if not re.fullmatch(r'[a-z0-9][a-z0-9./:_-]*@sha256:[a-f0-9]{64}', image):
        raise ValueError('Runner image must use an immutable manifest digest')
    if mode not in ('check', 'new', 'resume', 'recover'):
        raise ValueError('Unknown execution mode')
    if mode in ('check', 'recover') and (trials is not None or scales is not None):
        raise ValueError('check/recover cannot schedule traffic')
    if mode == 'check' and reset_failure_budget:
        raise ValueError('check cannot reset a failure budget')
    if trials is not None and (type(trials) is not int or trials < 1):
        raise ValueError('Positive total trial budget required')
    execution = execution_configuration(config)
    if trials is not None:
        validate_trial_budget(config, trials)
    if scales is not None:
        if not scales or (trials is not None and trials != len(scales)):
            raise ValueError('Scale schedule must match the total budget')
        validate_trial_budget(config, len(scales))
        for scale in scales:
            execution.traffic.scaled(scale)
    if type(active_deadline_seconds) is not int or active_deadline_seconds < 1:
        raise ValueError('Positive Job deadline required')
    if campaign is not None:
        if session != campaign.arm.session or trials is not None or scales is not None or reset_failure_budget:
            raise ValueError('Campaign Job session and execution options must match the pinned plan')
        campaign.validate_config(config)
        if mode in ('new', 'resume'):
            traffic_s = execution.traffic.warmup_s + sum(stage.duration_s for stage in execution.traffic.stages)
            if active_deadline_seconds <= len(campaign.scales) * traffic_s:
                raise ValueError('Campaign deadline must exceed the traffic time for the full budget')
    namespace = execution.workload.namespace
    labels = {'app.kubernetes.io/name': 'jvm-optimizer', 'jvm-opt/session': session}
    metadata: dict[str, object] = {'name': job, 'namespace': namespace, 'labels': labels}
    config_name = job + '-config'
    args = [mode, '/config/run.json']
    if mode != 'check':
        args += ['--state-dir', '/data/' + session]
    if trials is not None:
        args += ['--trials', str(trials)]
    if scales is not None:
        args += ['--scales', *(str(scale) for scale in scales)]
    if reset_failure_budget:
        args += ['--reset-failure-budget']
    data = {'run.json': config.canonical_bytes.decode('utf-8')}
    if campaign is not None:
        data['campaign-plan.json'] = campaign.source.decode('utf-8')
        if sum(len(value.encode('utf-8')) for value in data.values()) > 1024 * 1024:
            raise ValueError('Configuration and plan exceed the ConfigMap data limit')
        args += ['--campaign-plan', '/config/campaign-plan.json', '--campaign-plan-sha256',
                 campaign.plan_sha256, '--campaign-arm', session]
    items: list[dict[str, object]] = []
    if create_claim:
        items.append({'apiVersion': 'v1', 'kind': 'PersistentVolumeClaim',
            'metadata': {'name': claim, 'namespace': namespace, 'labels': {'app.kubernetes.io/name': 'jvm-optimizer'}},
            'spec': {'accessModes': ['ReadWriteOnce'], 'storageClassName': 'standard',
                     'resources': {'requests': {'storage': '1Gi'}}}})
    items += [
        {'apiVersion': 'v1', 'kind': 'ConfigMap',
         'metadata': {'name': config_name, 'namespace': namespace, 'labels': labels}, 'immutable': True,
         'data': data},
        {'apiVersion': 'batch/v1', 'kind': 'Job', 'metadata': metadata,
         'spec': {'backoffLimit': 0, 'activeDeadlineSeconds': active_deadline_seconds,
            'template': {'metadata': {'labels': labels}, 'spec': {
                'serviceAccountName': 'jvm-optimizer', 'automountServiceAccountToken': True,
                'nodeSelector': {'kubernetes.io/arch': 'amd64'},
                'restartPolicy': 'Never', 'terminationGracePeriodSeconds': 300,
                'securityContext': {'runAsNonRoot': True, 'runAsUser': 10001, 'runAsGroup': 10001,
                                    'fsGroup': 10001, 'seccompProfile': {'type': 'RuntimeDefault'}},
                'containers': [{'name': 'optimizer', 'image': image, 'imagePullPolicy': 'Never', 'args': args,
                    'securityContext': {'allowPrivilegeEscalation': False, 'readOnlyRootFilesystem': True,
                                        'capabilities': {'drop': ['ALL']}},
                    'resources': {'requests': {'cpu': '250m', 'memory': '256Mi'},
                                  'limits': {'cpu': '2', 'memory': '768Mi'}},
                    'volumeMounts': [{'name': 'state', 'mountPath': '/data'},
                                     {'name': 'config', 'mountPath': '/config', 'readOnly': True}]}],
                'volumes': [{'name': 'state', 'persistentVolumeClaim': {'claimName': claim}},
                            {'name': 'config', 'configMap': {'name': config_name}}]}}}}]
    return {'apiVersion': 'v1', 'kind': 'List', 'items': items}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('check', 'new', 'resume', 'recover'))
    parser.add_argument('--config', type=Path, default=ROOT / 'infra/optimizer/example.json')
    parser.add_argument('--image', required=True)
    parser.add_argument('--job', required=True)
    parser.add_argument('--session', required=True)
    parser.add_argument('--claim', default='jvm-optimizer-state')
    parser.add_argument('--create-claim', action='store_true')
    parser.add_argument('--trials', type=int)
    parser.add_argument('--scales', type=float, nargs='+')
    parser.add_argument('--reset-failure-budget', action='store_true')
    parser.add_argument('--campaign-plan', type=Path)
    parser.add_argument('--campaign-plan-sha256')
    parser.add_argument('--active-deadline-seconds', type=int, default=7200)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    if (args.campaign_plan is None) != (args.campaign_plan_sha256 is None):
        parser.error('Campaign plan and pinned SHA-256 must be supplied together')
    campaign = (load_plan(args.campaign_plan, args.campaign_plan_sha256, args.session)
                if args.campaign_plan is not None else None)
    manifest = render(load_configuration(args.config), image=args.image, job=args.job, session=args.session,
        mode=args.mode, claim=args.claim, create_claim=args.create_claim, trials=args.trials,
        scales=tuple(args.scales) if args.scales is not None else None, reset_failure_budget=args.reset_failure_budget,
        campaign=campaign, active_deadline_seconds=args.active_deadline_seconds)
    content = json.dumps(manifest, indent=2, ensure_ascii=False, allow_nan=False) + '\n'
    if args.output is None:
        print(content, end='')
    else:
        args.output.write_text(content, encoding='utf-8')


if __name__ == '__main__':
    main()
