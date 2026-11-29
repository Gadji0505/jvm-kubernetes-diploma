"""Recompute the prespecified comparison from the frozen plans and audited sessions."""
from __future__ import annotations

import argparse
import statistics
from pathlib import Path

from analysis.study_bundle import document
from analysis.warmup_statistics import ROOT, require, sha
from jvm_optimizer.campaign_schedule import load_plan
from jvm_optimizer.configuration import execution_configuration, load_configuration
from jvm_optimizer.domain import Configuration, Measurement
from jvm_optimizer.journal import canonical
from jvm_optimizer.objective import assess

EVIDENCE = ROOT / 'docs/evidence'


def read(path: Path) -> dict:
    return document(path.read_bytes())


def audited(folder: Path, session: str, expected: int, binding: dict) -> tuple[dict, dict]:
    audit = read(folder / 'verification.json')
    export = read(folder / 'export-manifest.json')
    start = read(folder / 'job-created.json')
    end = read(folder / 'job-terminal.json')
    require(start['metadata']['uid'] == end['metadata']['uid']
            and start['metadata']['name'] == 'jvm-' + session, 'Job identity differs')
    states = {c['type'] for c in end['status']['conditions'] if c['status'] == 'True'}
    require(states.intersection({'Complete', 'Failed'}), 'Job must be terminal')
    require(audit['status'] == export['status'] == 'PASS' and audit['session'] == export['session'] == session
            and audit['attempts'] == expected and audit['campaign'] == binding and audit['unused_attempts'] == 0
            and [row['trial'] for row in audit['trials']] == list(range(1, expected + 1)), 'Audited binding differs')
    return audit, dict(job_uid=end['metadata']['uid'], state='Complete' if 'Complete' in states else 'Failed',
                       audit_sha256=sha(folder / 'verification.json'), archive_sha256=export['archive_sha256'],
                       export_manifest_sha256=sha(folder / 'export-manifest.json'))


def summarize() -> dict:
    plan = EVIDENCE / 'core-comparison-plan/plan.json'
    digest = plan.with_suffix('.sha256').read_text(encoding='ascii').strip()
    arms = read(plan)['arms']
    require(len(arms) == 9, 'Expected nine campaigns')
    results = []
    for arm in arms:
        session = arm['session']
        bound = load_plan(plan, digest, session)
        policy = load_configuration(plan.with_name(session + '.json'))
        bound.validate_config(policy)
        execution = execution_configuration(policy)
        search_path = EVIDENCE / 'core-comparison-runtime' / session
        search, search_evidence = audited(search_path, session, len(bound.scales), bound.binding())
        require(search_evidence['state'] == 'Complete' and search['trials'][0]['keep_candidate'],
                'A complete search with an admissible baseline is required')
        chosen = next(row for row in reversed(search['trials']) if row['keep_candidate'])
        selected = Configuration.from_dict(chosen['configuration'])
        root = EVIDENCE / 'core-validation-runtime' / session
        selection = read(root / 'selection.json')
        require(selection['status'] == 'VALIDATION_PREPARED' and selection['source_plan_sha256'] == digest
                and selection['search_audit_sha256'] == search_evidence['audit_sha256']
                and selection['source_session'] == session and selection['selected_trial'] == chosen['trial']
                and selection['configuration'] == selected.to_dict()
                and [w['window'] for w in selection['windows']] == [1, 2], 'Frozen selection differs')
        validation = []
        for item in selection['windows']:
            ordinal, name = item['window'], item['session']
            folder = root / f'window-{ordinal}'
            window = load_plan(folder / 'plan.json', item['plan_sha256'], name)
            validation_policy = load_configuration(folder / (name + '.json'))
            window.validate_config(validation_policy)
            cfg = execution_configuration(validation_policy)
            seed = 880000 + 2 * arm['block'] + ordinal - 1
            require(cfg.traffic.runner.seed == seed == item['traffic_seed'] and seed != bound.arm.traffic_seed
                    and cfg.controller.baseline == selected and cfg.slo == execution.slo
                    and cfg.objective == execution.objective, 'Validation conditions differ')
            audit, evidence = audited(folder / 'execution', name, 1, window.binding())
            row, = audit['trials']
            value = Measurement.from_dict(row['measurement'])
            assessment = assess(selected, value, execution.slo, execution.objective)
            require(row['mode'] == 'baseline' and row['configuration'] == selected.to_dict()
                    and row['keep_candidate'] == assessment.feasible
                    and (evidence['state'] == 'Complete') == assessment.feasible, 'Recomputed SLO differs')
            validation.append(dict(window=ordinal, seed=seed, p95_ms=value.latency_p95_ms,
                scheduled=value.scheduled, succeeded=value.succeeded, errors=value.failed, dropped=value.dropped,
                feasible=assessment.feasible, reasons=list(assessment.reasons), **evidence))
        objective = execution.objective
        resource = (objective.cpu_weight * selected.cpu_request_m / objective.cpu_baseline_m
                    + objective.memory_weight * selected.memory_request_mib / objective.memory_baseline_mib)
        results.append(dict(block=arm['block'], method=arm['method'], session=session, selected_trial=chosen['trial'],
            requests=selected.to_dict(), resource=resource, validation_pass=all(w['feasible'] for w in validation),
            search_attempts=search['attempts'], search_observations=search['observations'],
            search_failures=search['failed_trials'], search=search_evidence, windows=validation))
    lookup = {(r['block'], r['method']): r for r in results}
    comparisons = {}
    for control in ('direct-static', 'direct-random'):
        pairs = []
        for block in (1, 2, 3):
            a, b = (lookup[block, method] for method in ('bo-hybrid', control))
            passed = a['validation_pass'] and b['validation_pass']
            pairs.append(dict(block=block, both_pass=passed,
                resource_difference=a['resource'] - b['resource'] if passed else None,
                resource_reduction_pct=100 * (1 - a['resource'] / b['resource']) if passed else None))
        values = [p['resource_reduction_pct'] for p in pairs if p['both_pass']]
        comparisons[control] = dict(pairs=pairs, median_reduction_pct=statistics.median(values) if values else None)
    return dict(plan_sha256=digest, campaigns=results, paired_comparisons=comparisons,
                attempts=sum(r['search_attempts'] for r in results),
                failed_search_attempts=sum(r['search_failures'] for r in results),
                validation_windows=sum(len(r['windows']) for r in results))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    payload = summarize()
    args.output.write_bytes(canonical(payload) + b'\n')
    print(payload['attempts'], payload['failed_search_attempts'], payload['validation_windows'])
    print(payload['paired_comparisons'])
