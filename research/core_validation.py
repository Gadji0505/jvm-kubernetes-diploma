"""Freeze two independent fixed-configuration windows from a verified search audit."""
from __future__ import annotations

import argparse
import hashlib
from dataclasses import asdict, replace
from pathlib import Path

from analysis.study_bundle import document
from analysis.study_files import exact_file
from analysis.warmup_statistics import ROOT, require, sha
from jvm_optimizer.campaign_schedule import ABLATION_FROZEN_AXES, CampaignArm, load_plan, parse_plan
from jvm_optimizer.configuration import DirectRunConfiguration, execution_configuration, load_configuration
from jvm_optimizer.direct import DirectOptions
from jvm_optimizer.domain import Configuration
from jvm_optimizer.journal import canonical
from research.prepare_campaign_plan import seed_for


def prepare(plan: Path, plan_sha: str, audit: Path, output: Path) -> dict[str, object]:
    """Use the last configuration accepted by the controller, without refitting."""
    audit_bytes = audit.read_bytes()
    result = document(audit_bytes)
    session = result['session']
    bound = load_plan(plan, plan_sha, session)
    config_path = plan.with_name(session + '.json')
    config = load_configuration(config_path)
    bound.validate_config(config)
    require(result['status'] == 'PASS' and result['campaign'] == bound.binding(),
            'A verified audit bound to the original campaign is required')
    attempts, unused = result['attempts'], result['unused_attempts']
    rows = result['trials']
    require(type(attempts) is int and type(unused) is int and 0 < attempts <= len(bound.scales)
            and unused == len(bound.scales) - attempts and attempts == len(rows)
            and [row['trial'] for row in rows] == list(range(1, attempts + 1))
            and all(type(row['keep_candidate']) is bool for row in rows)
            and rows[0]['mode'] == 'baseline', 'Search audit must contain the audited attempt prefix')
    require(output.resolve().is_relative_to(ROOT) and not output.exists(), 'Use a new workspace directory')
    search = execution_configuration(config)
    ablation = bound.arm.method in ABLATION_FROZEN_AXES
    if ablation:
        for row in rows:
            bound.verify_ablation_candidate(config, Configuration.from_dict(row['configuration']))
    accepted = [row for row in rows if row['keep_candidate']]
    selection: dict[str, object] = dict(schema=1, source_session=session,
        source_plan_sha256=plan_sha, search_audit_sha256=hashlib.sha256(audit_bytes).hexdigest(),
        search_config_sha256=bound.arm.config_sha256, assembler_sha256=sha(Path(__file__)),
        block=bound.arm.block, method=bound.arm.method, search_attempts=attempts, windows=[])
    if not rows[0]['keep_candidate']:
        require(not accepted, 'Unexpected exploration after the initial baseline was rejected')
        selection['status'] = 'NO_ADMISSIBLE_BASELINE'
    elif unused:
        selection['status'] = 'INCOMPLETE_SEARCH'
    else:
        chosen = accepted[-1]
        selected = Configuration.from_dict(chosen['configuration'])
        search.space.validate(selected)
        if bound.arm.method == 'direct-static':
            require(selected == search.controller.baseline, 'Static controller changed the baseline')
        block = bound.arm.block
        windows: list[dict[str, object]] = []
        for window in (1, 2):
            if ablation or bound.study == 'bo-search':
                traffic_seed = seed_for(bound.study, 0, block, f'validation-{window}-{plan_sha}')
                axis_mode = bound.arm.method.removeprefix('bo-hybrid-')
                if ablation:
                    name = f'ax-{plan_sha[:12]}-b{block:03d}-{axis_mode}-w{window}'
                else:
                    name = f'bs-{plan_sha[:12]}-b{block:03d}-{bound.arm.method}-w{window}'
            else:
                traffic_seed = 880000 + 2 * block + window - 1
                name = f'core-val-b{block:03d}-{bound.arm.method}-w{window}'
            require(traffic_seed != bound.arm.traffic_seed, 'Validation seed collides with search')
            execution = replace(search,
                traffic=replace(search.traffic, runner=replace(search.traffic.runner, seed=traffic_seed)),
                controller=replace(search.controller, baseline=selected))
            fixed = DirectRunConfiguration(2, execution,
                DirectOptions(method='static', total_trials=1, seed=traffic_seed + 100000))
            arm = CampaignArm(name, 1, 1, 'direct-static', hashlib.sha256(fixed.canonical_bytes).hexdigest(),
                fixed.strategy.seed, traffic_seed)
            encoded = canonical(dict(schema=1, study=name, order_seed=0, scales=[1.0], arms=[asdict(arm)])) + b'\n'
            digest = hashlib.sha256(encoded).hexdigest()
            parse_plan(encoded, digest, name).validate_config(fixed)
            windows.append(dict(window=window, session=name, traffic_seed=traffic_seed, plan_sha256=digest,
                                config_sha256=arm.config_sha256))
            directory = output / f'window-{window}'
            directory.mkdir(parents=True, exist_ok=False)
            exact_file(directory / 'plan.json', encoded)
            exact_file(directory / 'plan.sha256', (digest + '\n').encode('ascii'))
            exact_file(directory / (name + '.json'), fixed.canonical_bytes + b'\n')
        selection.update(status='VALIDATION_PREPARED', selected_trial=chosen['trial'],
                         configuration=selected.to_dict(), windows=windows)
    output.mkdir(exist_ok=True)
    exact_file(output / 'selection.json', canonical(selection) + b'\n')
    return selection


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('plan', type=Path)
    parser.add_argument('plan_sha256')
    parser.add_argument('search_audit', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    result = prepare(args.plan, args.plan_sha256, args.search_audit, args.output)
    print(result['status'], result['source_session'])


if __name__ == '__main__':
    main()
