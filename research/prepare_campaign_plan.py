"""Prepare an offline sealed block plan and equal-budget optimizer configurations."""
from __future__ import annotations

import argparse
import hashlib
from dataclasses import asdict, replace
from pathlib import Path
from typing import cast

from jvm_optimizer.campaign_schedule import (
    ABLATION_FROZEN_AXES, METHODS, PLAN_METHODS, CampaignArm, identity, order_key, parse_plan,
)
from jvm_optimizer.configuration import CampaignConfiguration, DirectRunConfiguration, RunConfiguration, load_configuration, parse_configuration
from jvm_optimizer.direct import DirectMethod, DirectOptions
from jvm_optimizer.domain import integer
from jvm_optimizer.journal import canonical
from jvm_optimizer.search import SearchMethod


def seed_for(study: str, master_seed: int, block: int, stream: str) -> int:
    return int.from_bytes(hashlib.sha256(canonical([study, master_seed, block, stream])).digest()[:6], 'big')


def prepare(template: RunConfiguration, *, study: str, blocks: int, order_seed: int, trial_seed: int,
            scales: tuple[float, ...], methods: tuple[str, ...] = METHODS
            ) -> tuple[bytes, dict[str, CampaignConfiguration]]:
    identity(study, 'study identifier')
    integer('number of blocks', blocks)
    integer('order seed', order_seed, 0)
    integer('trial seed', trial_seed, 0)
    normalized = parse_configuration(template.canonical_bytes)
    if not isinstance(normalized, RunConfiguration):
        raise ValueError('Baseline template must use configuration schema 1')
    template = normalized
    if len(methods) < 2 or len(set(methods)) != len(methods) or not set(methods) <= set(PLAN_METHODS):
        raise ValueError('Comparison requires distinct implemented methods')
    if not scales or blocks * len(methods) > 2000:
        raise ValueError('Comparison requires a trial schedule and at most 2000 campaigns')
    configs: dict[str, CampaignConfiguration] = {}
    rows: list[CampaignArm] = []
    for block in range(1, blocks + 1):
        traffic_seed = seed_for(study, trial_seed, block, 'traffic')
        shared_traffic = replace(template.traffic, runner=replace(template.traffic.runner, seed=traffic_seed))
        execution = replace(template, traffic=shared_traffic)
        ordered = sorted(methods, key=lambda method: order_key(study, order_seed, block, method))
        for order, method in enumerate(ordered, start=1):
            session = f'{study}-b{block:03d}-{method}'
            search_seed = seed_for(study, trial_seed, block, method)
            algorithm = 'bo-hybrid' if method in ABLATION_FROZEN_AXES else method
            family, variant = algorithm.split('-', 1)
            config: CampaignConfiguration
            if family == 'direct':
                direct = DirectOptions(method=cast(DirectMethod, variant), total_trials=len(scales), seed=search_seed)
                config = DirectRunConfiguration(2, execution, direct)
            else:
                options = replace(execution.online, seed=search_seed, search=replace(
                    execution.online.search, method=cast(SearchMethod, variant)))
                config = replace(execution, online=options)
                if method in ABLATION_FROZEN_AXES:
                    frozen = ABLATION_FROZEN_AXES[method]
                    limits = execution.controller.change_limits
                    limits = replace(limits, max_delta=tuple(0 if i in frozen else d
                                     for i, d in enumerate(limits.max_delta)))
                    config = replace(config, controller=replace(execution.controller, change_limits=limits))
            configs[session] = config
            rows.append(CampaignArm(session, block, order, method, hashlib.sha256(config.canonical_bytes).hexdigest(),
                                    search_seed, traffic_seed))
    plan = canonical(dict(schema=1, study=study, order_seed=order_seed, scales=list(scales),
                          arms=[asdict(row) for row in rows])) + b'\n'
    sha = hashlib.sha256(plan).hexdigest()
    for session, config in configs.items():
        parse_plan(plan, sha, session).validate_config(config)
    return plan, configs


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('template', type=Path, help='Chosen common schema-1 baseline and traffic policy')
    parser.add_argument('output', type=Path)
    parser.add_argument('--study', required=True)
    parser.add_argument('--blocks', required=True, type=int)
    parser.add_argument('--order-seed', required=True, type=int)
    parser.add_argument('--trial-seed', required=True, type=int)
    parser.add_argument('--methods', choices=PLAN_METHODS, nargs='+', default=METHODS)
    budget = parser.add_mutually_exclusive_group(required=True)
    budget.add_argument('--budget', type=int)
    budget.add_argument('--scales', nargs='+', type=float)
    args = parser.parse_args()
    config = load_configuration(args.template)
    if not isinstance(config, RunConfiguration):
        parser.error('Baseline template must use configuration schema 1')
    if args.budget is not None and not 1 <= args.budget <= 10000:
        parser.error('Physical budget must be between 1 and 10000')
    scales = (1.0,) * args.budget if args.budget is not None else tuple(args.scales)
    plan, configs = prepare(config, study=args.study, blocks=args.blocks, order_seed=args.order_seed,
                            trial_seed=args.trial_seed, scales=scales, methods=tuple(args.methods))
    args.output.mkdir(parents=True, exist_ok=False)
    (args.output / 'plan.json').write_bytes(plan)
    sha = hashlib.sha256(plan).hexdigest()
    (args.output / 'plan.sha256').write_bytes((sha + '\n').encode('ascii'))
    for session, config in configs.items():
        (args.output / f'{session}.json').write_bytes(config.canonical_bytes + b'\n')
    print(f'{len(configs)} campaigns prepared, {len(scales)} planned physical trials each, plan SHA-256 {sha}')


if __name__ == '__main__':
    main()
