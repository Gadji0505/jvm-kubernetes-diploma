"""Explicit maintenance operator using production Lease, CAS, rollout and recovery.

It accepts a genuinely audited maintenance-only snapshot, never renames it PASS.
No workload traffic, optimizer observation or optimizer Job is produced here.
Existing journals/reports require explicit recovery outside this new-operation CLI.
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import json
import re
import time
import uuid
from dataclasses import asdict
from pathlib import Path
from typing import Any

from analysis.study_initialization import cohort
from analysis.study_preflight import audit, inventory, isolated
from analysis.warmup_statistics import ROOT, require, sha
from jvm_optimizer.configuration import DirectRunConfiguration, load_configuration
from jvm_optimizer.coordination import KubernetesLease
from jvm_optimizer.domain import Configuration
from jvm_optimizer.journal import Journal
from jvm_optimizer.kubernetes import KubernetesClient
from jvm_optimizer.rollout import RolloutActuator
from scripts.smoke_kubernetes_writes import kubectl
from scripts.warmup_initialization import check_lag


def validate_preflight(report: dict[str, Any], policy: DirectRunConfiguration, expected: Configuration,
                       *, policy_sha256: str, expected_policy_sha256: str) -> dict[str, Any]:
    """Recompute eligibility from raw captures; neither the status nor summary is trusted."""
    maintenance = report['maintenance']
    require(type(maintenance) is bool, 'Explicit captured preflight mode required')
    require(report['policy_sha256'] == policy_sha256
            and report['expected_policy_sha256'] == expected_policy_sha256, 'Preflight policy file binding differs')
    proof = audit(report['evidence'], policy, expected, maintenance=maintenance,
        jar_sha=sha(ROOT / 'src/target-service/target/target-service-0.1.0.jar'),
        image_import=json.loads((ROOT / 'docs/evidence/phase-6-oom-target-import.json').read_bytes()))
    require(all(report.get(key) == value for key, value in proof.items()), 'Preflight summary differs from raw evidence')
    return proof


async def initialize_checked(actor: RolloutActuator, journal: Journal, *, expected: Configuration,
                             desired: Configuration, snapshot: dict[str, Any],
                             preflight_at: float, maintenance: bool, policy_sha256: str,
                             preflight_sha256: str, study: str) -> dict[str, Any]:
    """Caller holds the production Lease and has audited the preflight/space/isolation.

    Recheck actual before state under that Lease; observe the same cohort again in
    apply's own snapshot. A later mismatch rolls back and cannot authorize traffic.
    """
    require(re.fullmatch('[a-z][a-z0-9-]{0,62}', study) is not None, 'Explicit study identifier required')
    require(all(re.fullmatch('[a-f0-9]{64}', digest) is not None
                for digest in (policy_sha256, preflight_sha256)), 'Source hashes required')
    require(type(maintenance) is bool and desired.xms_mib != expected.xms_mib, 'Fresh JVM heap change required')
    old = cohort(snapshot, expected, clean=not maintenance)
    before = await actor.recover()
    before_dict = asdict(before)
    check_lag(preflight_at, before.started_at)
    require(before.deployment_uid == snapshot['deployment_uid']
            and before.deployment_generation == snapshot['deployment_generation']
            and cohort(before_dict, expected, clean=not maintenance) == old, 'Under-Lease initial cohort differs from preflight')
    journal.append(dict(kind='research_baseline_initialization', before=before_dict, desired=desired.to_dict(),
        rationale='Predeclared fresh-cohort study maintenance; no measured objective used', study=study,
        configuration_sha256=policy_sha256, preflight_sha256=preflight_sha256))
    applied = await actor.apply(desired, 1)
    try:
        require(applied.before.deployment_uid == before.deployment_uid
                and applied.before.deployment_generation == before.deployment_generation
                and cohort(asdict(applied.before), expected, clean=not maintenance) == old, 'Cohort changed while preparing rollout')
        fresh = cohort(asdict(applied.after), desired, clean=True)
        require(applied.requires_new_pods
                and all({row[c] for row in old}.isdisjoint(row[c] for row in fresh) for c in range(3)), 'Rollout reused process identity')
        after = await actor.accept(applied.intent.operation_id)
        require(after.deployment_uid == before.deployment_uid
                and cohort(asdict(after), desired, clean=True) == fresh, 'Accepted cohort differs from applied cohort')
    except BaseException:
        await actor.rollback(applied.intent.operation_id)
        raise
    after_dict = asdict(after)
    journal.append(dict(kind='research_baseline_ready', actual=after_dict, no_traffic=True))
    return dict(status='PASS', before=before_dict, after=after_dict, desired=desired.to_dict(),
        operation_id=applied.intent.operation_id, new_pods=True, no_traffic=True)


async def operate(policy: DirectRunConfiguration, proof: dict[str, Any], capture: dict[str, Any],
                  journal: Journal, *, server: str, ca: Path, token: Path,
                  policy_sha256: str, preflight_sha256: str, study: str) -> dict[str, Any]:
    expected = Configuration.from_dict(proof['baseline'])
    policy.execution.space.validate(expected)
    async with KubernetesClient(server, policy.execution.kubernetes_options, token_file=token, ca_file=ca) as client:
        async with KubernetesLease(client, policy.execution.workload.namespace,
                policy=policy.execution.controller.lease, acquire_timeout_s=90) as lease:
            # The thread keeps Lease renewal responsive during bounded kubectl reads.
            isolated(await asyncio.to_thread(inventory))
            actor = RolloutActuator(client, policy.execution.workload, lease, journal, policy.execution.controller.rollout)
            return await initialize_checked(actor, journal, expected=expected, desired=policy.execution.controller.baseline,
                snapshot=capture['after'], preflight_at=proof['at'], maintenance=not proof['measurement_eligible'],
                policy_sha256=policy_sha256, preflight_sha256=preflight_sha256, study=study)


def run_operation(policy_path: Path, expected_policy_path: Path, preflight_path: Path,
                  journal_path: Path, report_path: Path, *, study: str,
                  preflight_policy_path: Path | None = None) -> dict[str, Any]:
    """New operation only. Failed/interrupted artifacts are retained, never replayed."""
    preflight_policy_path = preflight_policy_path or policy_path
    input_paths = (policy_path, expected_policy_path, preflight_path, preflight_policy_path)
    paths = (*input_paths, journal_path, report_path)
    require(all(p.resolve().is_relative_to(ROOT) for p in paths), 'Operator files must stay inside workspace')
    require(not journal_path.exists() and not report_path.exists(), 'Existing operator evidence requires explicit recovery')
    require(journal_path.resolve() != report_path.resolve()
            and all(p.resolve() not in (journal_path.resolve(), report_path.resolve()) for p in input_paths), 'Input/output paths overlap')
    require(re.fullmatch('[a-z][a-z0-9-]{0,62}', study) is not None, 'Explicit study identifier required')
    policy, expected_policy, preflight_policy = (load_configuration(p) for p in
        (policy_path, expected_policy_path, preflight_policy_path))
    if not isinstance(policy, DirectRunConfiguration) or not isinstance(expected_policy, DirectRunConfiguration) or not isinstance(preflight_policy, DirectRunConfiguration):
        raise ValueError('Direct maintenance policies required')
    inputs = {p.resolve().relative_to(ROOT).as_posix(): sha(p) for p in input_paths}
    policy_sha256, preflight_sha256 = sha(policy_path), sha(preflight_path)
    captured = json.loads(preflight_path.read_bytes())
    proof = validate_preflight(captured, preflight_policy, expected_policy.execution.controller.baseline,
        policy_sha256=sha(preflight_policy_path), expected_policy_sha256=sha(expected_policy_path))
    check_lag(proof['at'], time.time())
    runtime, identity = ROOT / 'artifacts/runtime', uuid.uuid4().hex
    ca, token = runtime / (identity + '.crt'), runtime / (identity + '.token')
    report: dict[str, Any] = dict(status='FAIL', started_at=time.time(), study=study, inputs_sha256=inputs,
        operator_sha256=sha(Path(__file__)), scope='Explicit fresh-cohort maintenance; not a measured trial')
    # Reserve the journal before any credential or mutation; interruption is visible.
    try:
        with Journal(journal_path) as journal:
            require(not journal.events, 'New empty operator journal required')
            journal.append(dict(kind='study_operator_bound', study=study, inputs_sha256=inputs,
                                operator_sha256=report['operator_sha256']))
            cluster = json.loads(kubectl('config', 'view', '--raw', '--minify', '-o', 'json'))['clusters'][0]['cluster']
            ca.write_bytes(base64.b64decode(cluster['certificate-authority-data'], validate=True))
            token.write_text(kubectl('-n', 'jvm-opt', 'create', 'token', 'jvm-optimizer', '--duration=10m').strip(), encoding='utf-8')
            require(all(sha(path) == inputs[path.resolve().relative_to(ROOT).as_posix()] for path in input_paths), 'Operator input changed before apply')
            report.update(asyncio.run(operate(policy, proof, captured['evidence'], journal, server=cluster['server'],
                ca=ca, token=token, policy_sha256=policy_sha256, preflight_sha256=preflight_sha256, study=study)))
    except BaseException as error:
        report.update(status='FAIL', error_type=type(error).__name__, error=str(error))
        raise
    finally:
        ca.unlink(missing_ok=True)
        token.unlink(missing_ok=True)
        report['finished_at'] = time.time()
        with report_path.open('x', encoding='utf-8', newline='\n') as output:
            json.dump(report, output, indent=2, allow_nan=False)
            output.write('\n')
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('policy', 'expected-policy', 'preflight', 'journal', 'report'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--study', required=True)
    parser.add_argument('--preflight-policy', type=Path, help='Policy actually used by the captured preflight')
    args = parser.parse_args()
    result = run_operation(args.policy, args.expected_policy, args.preflight, args.journal, args.report,
                           study=args.study, preflight_policy_path=args.preflight_policy)
    print(result['status'], 'fresh cohort maintenance; no traffic; credentials removed')


if __name__ == '__main__':
    main()
