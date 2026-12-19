"""Persist an audited in-place baseline in the Deployment before fresh-JVM validation."""
from __future__ import annotations

import argparse
import asyncio
import base64
import json
import uuid
from dataclasses import asdict, replace
from pathlib import Path

from analysis.study_initialization import target_container, verify_container
from analysis.study_preflight import inventory, isolated
from analysis.warmup_statistics import ROOT, require
from jvm_optimizer.actuation import INTENT_ANNOTATION, ResourceIntent, configuration_of
from jvm_optimizer.domain import Configuration
from jvm_optimizer.configuration import execution_configuration, load_configuration
from jvm_optimizer.coordination import KubernetesLease
from jvm_optimizer.journal import Journal, canonical
from jvm_optimizer.kubernetes import ContainerResources, KubernetesClient
from jvm_optimizer.rollout import RolloutActuator, spec_hash
from research.continue_comparison import SeriesPaths, add_series_arguments, predecessor, series_lock, series_paths
from scripts.smoke_kubernetes_writes import kubectl


def audited_boundary(paths: SeriesPaths, requested: str | None) -> tuple[str, Configuration, str]:
    """Only the last contiguous audited search may authorize a resource promotion."""
    sessions = [arm["session"] for arm in json.loads(paths.plan.read_bytes())["arms"]]
    name = requested if requested is not None else sessions[-1]
    require(name in sessions, "Unknown predecessor")
    index = sessions.index(name)
    for earlier in sessions[:index]:
        predecessor(paths, earlier, 0)
    for later in sessions[index + 1:]:
        require(not (paths.search / later).exists() and not (paths.exports / later).exists(),
                "Later campaign already has state")
    require(not any(paths.validation.glob("*/window-*/execution")), "Validation already has state")
    desired, source_sha = predecessor(paths, name, 0)
    return name, desired, source_sha


def verify_resource_change(deployment: dict, desired: Configuration) -> str:
    """Reject unexplained template drift, JVM changes, and redundant writes."""
    metadata = deployment["metadata"]
    spec = deployment["spec"]
    raw = metadata["annotations"].get(INTENT_ANNOTATION)
    require(isinstance(raw, str), "Missing recorded resource change")
    intent = ResourceIntent.decode(raw)
    require(intent.state in ("accepted", "rolled_back") and intent.deployment_uid == metadata["uid"]
            and intent.spec_fingerprint == spec_hash(spec), "Unresolved or foreign resource change")
    safe = intent.candidate if intent.state == "accepted" else intent.previous
    require(safe == desired, "Resource change differs from audit")
    container = target_container(spec["template"]["spec"])
    actual = ContainerResources.parse(container["resources"])
    template = replace(desired, cpu_request_m=actual.cpu_request_m, cpu_limit_m=actual.cpu_limit_m,
                       memory_request_mib=actual.memory_request_bytes // 2**20,
                       memory_limit_mib=actual.memory_limit_bytes // 2**20)
    verify_container(container, template)
    require(template != desired, "Template already matches")
    return intent.operation_id


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    add_series_arguments(parser)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--after-session', help='Last fully audited search before any later campaign starts')
    args = parser.parse_args()
    paths = series_paths(args)
    name, desired, source_sha = audited_boundary(paths, args.after_session)
    policy = execution_configuration(load_configuration(paths.plan.with_name(name + '.json')))
    output = args.output.resolve()
    require(output.is_relative_to(ROOT) and not output.exists(), 'New workspace evidence directory required')
    ca, token = output / 'ca.crt', output / 'token.txt'

    async def apply(server: str) -> dict:
        async with KubernetesClient(server, policy.kubernetes_options, ca_file=ca, token_file=token) as client:
            async with KubernetesLease(client, policy.workload.namespace) as lease:
                observed = inventory()
                isolated(observed)
                resource_id = verify_resource_change(observed['deployment'], desired)
                with Journal(output / 'operations.jsonl') as journal:
                    actor = RolloutActuator(client, policy.workload, lease, journal, policy.controller.rollout)
                    before = await actor.reader.snapshot()
                    require(configuration_of(before) == desired, 'Current Pod configuration differs from audited safe state')
                    result = await actor.apply(desired, 1, operation_id=str(uuid.uuid4()))
                    require(result.intent.previous == desired and configuration_of(result.after) == desired,
                            'Promotion changed the audited configuration')
                    await actor.accept(result.intent.operation_id)
                    return dict(status='PASS_MAINTENANCE_ONLY', source_audit_sha256=source_sha,
                                source_session=name, resource_operation_id=resource_id,
                                configuration=desired.to_dict(), before=asdict(before), after=asdict(result.after),
                                operation_id=result.intent.operation_id, no_traffic=True)

    with series_lock():
        require(audited_boundary(paths, name) == (name, desired, source_sha), 'Search changed before lock')
        observed = inventory()
        isolated(observed)
        verify_resource_change(observed['deployment'], desired)
        output.mkdir()
        try:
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
