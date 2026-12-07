"""Persist an audited in-place baseline in the Deployment before fresh-JVM validation."""
from __future__ import annotations

import argparse
import asyncio
import base64
import json
import uuid
from dataclasses import asdict
from pathlib import Path

from analysis.study_preflight import inventory, isolated
from analysis.warmup_statistics import ROOT, require
from jvm_optimizer.actuation import configuration_of
from jvm_optimizer.configuration import execution_configuration, load_configuration
from jvm_optimizer.coordination import KubernetesLease
from jvm_optimizer.journal import Journal, canonical
from jvm_optimizer.kubernetes import KubernetesClient
from jvm_optimizer.rollout import RolloutActuator
from research.continue_comparison import add_series_arguments, predecessor, series_lock, series_paths
from scripts.smoke_kubernetes_writes import kubectl


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    add_series_arguments(parser)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    paths = series_paths(args)
    arms = json.loads(paths.plan.read_bytes())['arms']
    name = arms[-1]['session']
    desired, source_sha = predecessor(paths, name, 0)
    policy = execution_configuration(load_configuration(paths.plan.with_name(name + '.json')))
    output = args.output.resolve()
    require(output.is_relative_to(ROOT) and not output.exists(), 'New workspace evidence directory required')
    output.mkdir()
    ca, token = output / 'ca.crt', output / 'token.txt'

    async def apply(server: str) -> dict:
        async with KubernetesClient(server, policy.kubernetes_options, ca_file=ca, token_file=token) as client:
            async with KubernetesLease(client, policy.workload.namespace) as lease:
                isolated(inventory())
                with Journal(output / 'operations.jsonl') as journal:
                    actor = RolloutActuator(client, policy.workload, lease, journal, policy.controller.rollout)
                    before = await actor.reader.snapshot()
                    require(configuration_of(before) == desired, 'Current Pod configuration differs from audited safe state')
                    result = await actor.apply(desired, 1, operation_id=str(uuid.uuid4()))
                    require(result.intent.previous == desired and configuration_of(result.after) == desired,
                            'Promotion changed the audited configuration')
                    await actor.accept(result.intent.operation_id)
                    return dict(status='PASS_MAINTENANCE_ONLY', source_audit_sha256=source_sha,
                                configuration=desired.to_dict(), before=asdict(before), after=asdict(result.after),
                                operation_id=result.intent.operation_id, no_traffic=True)

    with series_lock():
        try:
            isolated(inventory())
            cluster = json.loads(kubectl('config', 'view', '--raw', '--minify', '-o', 'json'))['clusters'][0]['cluster']
            ca.write_bytes(base64.b64decode(cluster['certificate-authority-data'], validate=True))
            token.write_text(kubectl('-n', policy.workload.namespace, 'create', 'token', 'jvm-optimizer',
                                     '--duration=10m').strip(), encoding='utf-8')
            report = asyncio.run(apply(cluster['server']))
            (output / 'proof.json').write_bytes(canonical(report) + b'\n')
            print(report['status'], report['operation_id'], flush=True)
        finally:
            ca.unlink(missing_ok=True)
            token.unlink(missing_ok=True)


if __name__ == '__main__':
    main()
