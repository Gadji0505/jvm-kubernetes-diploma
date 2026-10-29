"""Explicit operator initialization using the production Lease/rollout/recovery path.

No traffic, optimizer observation, measured objective or efficacy claim is produced.
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import json
import sys
import time
import uuid
from dataclasses import asdict
from pathlib import Path
from typing import cast

ROOT = Path(__file__).resolve().parents[1]
for path in ('.tools/python', 'src/optimizer-engine', 'src/load-generator'):
    sys.path.insert(0, str(ROOT / path))
from smoke_kubernetes_writes import kubectl
from jvm_optimizer.actuation import configuration_of
from jvm_optimizer.configuration import execution_configuration, load_configuration
from jvm_optimizer.coordination import KubernetesLease
from jvm_optimizer.domain import Configuration
from jvm_optimizer.journal import Journal, mapping
from jvm_optimizer.kubernetes import KubernetesClient
from jvm_optimizer.rollout import RolloutActuator


async def initialize(config_path: Path, preflight: dict[str, object], journal_path: Path,
                     server: str, ca: Path, token: Path, recover: bool) -> dict[str, object]:
    configuration = execution_configuration(load_configuration(config_path))
    desired = configuration.controller.baseline
    configuration.space.validate(desired)
    expected = Configuration.from_dict(cast(dict[str, int], mapping(preflight['baseline'], 'preflight baseline')))
    async with KubernetesClient(server, configuration.kubernetes_options, token_file=token, ca_file=ca) as client:
        with Journal(journal_path) as journal:
            async with KubernetesLease(client, configuration.workload.namespace,
                    policy=configuration.controller.lease, acquire_timeout_s=90) as lease:
                actor = RolloutActuator(client, configuration.workload, lease, journal, configuration.controller.rollout)
                before = await actor.recover()
                if recover:
                    journal.append({'kind': 'research_baseline_recovered', 'actual': asdict(before)})
                    return {'status': 'PASS_RECOVERY', 'actual': asdict(before),
                        'desired_ready': configuration_of(before) == desired}
                if configuration_of(before) != expected or before.deployment_uid != preflight['deployment_uid']:
                    raise ValueError('Actual initial state differs from preflight')
                journal.append({'kind': 'research_baseline_initialization', 'before': asdict(before),
                    'desired': desired.to_dict(), 'rationale': 'Pre-existing functional.json baseline, not selected by measured objective',
                    'configuration_sha256': hashlib.sha256(config_path.read_bytes()).hexdigest()})
                applied = await actor.apply(desired, 1)
                try:
                    if configuration_of(applied.after) != desired or any(p.restarts for p in applied.after.pods):
                        raise ValueError('Desired actual configuration/restart guard failed')
                    if any(e.oom_kills for e in applied.after.memory_events):
                        raise ValueError('Initialization cgroup already suffered OOM kill')
                    after = await actor.accept(applied.intent.operation_id)
                except BaseException:
                    await actor.rollback(applied.intent.operation_id)
                    raise
                journal.append({'kind': 'research_baseline_ready', 'actual': asdict(after), 'no_traffic': True})
                return {'status': 'PASS', 'before': asdict(before), 'after': asdict(after),
                    'desired': desired.to_dict(), 'operation_id': applied.intent.operation_id,
                    'new_pods': applied.requires_new_pods, 'no_traffic': True}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', required=True, type=Path)
    parser.add_argument('--preflight', required=True, type=Path)
    parser.add_argument('--journal', required=True, type=Path)
    parser.add_argument('--report', required=True, type=Path)
    parser.add_argument('--recover', action='store_true')
    args = parser.parse_args()
    for path in (args.journal, args.report):
        if not path.resolve().is_relative_to(ROOT):
            raise ValueError('Operator artifacts must stay inside workspace')
    if args.report.exists() or args.journal.exists() != args.recover:
        raise ValueError('New report and explicit apply/recover journal mode required')
    preflight = json.loads(args.preflight.read_bytes())
    if preflight['status'] != 'PASS':
        raise ValueError('Verified preflight required')
    # Recheck terminal controllers; actual mutation also requires the same Lease.
    for kind in ('pods', 'jobs'):
        objects = json.loads(kubectl('-n', 'jvm-opt', 'get', kind, '-l', 'app.kubernetes.io/name=jvm-optimizer', '-o', 'json'))['items']
        for obj in objects:
            terminal = obj['status']['phase'] in ('Succeeded', 'Failed') if kind == 'pods' else any(
                c['type'] in ('Complete', 'Failed') and c['status'] == 'True' for c in obj['status'].get('conditions', []))
            if not terminal:
                raise ValueError('Nonterminal optimizer exists')
    runtime = ROOT / 'artifacts/runtime'
    identity = uuid.uuid4().hex
    ca, token = runtime / (identity + '.crt'), runtime / (identity + '.token')
    report: dict[str, object] = {'status': 'STARTED', 'started_at': time.time(),
        'scope': 'Explicit operator baseline initialization, not an optimizer observation or measured trial'}
    try:
        cluster = json.loads(kubectl('config', 'view', '--raw', '--minify', '-o', 'json'))['clusters'][0]['cluster']
        ca.write_bytes(base64.b64decode(cluster['certificate-authority-data'], validate=True))
        token.write_text(kubectl('-n', 'jvm-opt', 'create', 'token', 'jvm-optimizer', '--duration=10m').strip(), encoding='utf-8')
        report.update(asyncio.run(initialize(args.config, preflight, args.journal, cluster['server'], ca, token, args.recover)))
    except BaseException as error:
        report.update({'status': 'FAIL', 'error_type': type(error).__name__, 'error': str(error)})
        raise
    finally:
        ca.unlink(missing_ok=True)
        token.unlink(missing_ok=True)
        report['finished_at'] = time.time()
        with args.report.open('x', encoding='utf-8') as file:
            json.dump(report, file, indent=2)
            file.write('\n')
    print(report['status'], 'operator initial configuration; credentials removed; journal retained')


if __name__ == '__main__':
    main()
