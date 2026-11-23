"""Initialize a fresh target cohort for a core pilot campaign."""
from __future__ import annotations

import argparse
from dataclasses import replace
from pathlib import Path

from analysis.study_bundle import document
from analysis.study_files import exact_file
from analysis.study_initialization import cohort, verify_initialization
from analysis.study_initialize import run_module
from analysis.warmup_statistics import require
from jvm_optimizer.configuration import DirectRunConfiguration, load_configuration
from jvm_optimizer.domain import Configuration, SearchSpace
from jvm_optimizer.journal import canonical


def detour_heap(space: SearchSpace, start: Configuration, target: Configuration) -> int:
    axis = space.axes[0]
    choices = (192, *range(axis.low, min(axis.high, target.xmx_mib) + 1, axis.step))
    for xms in choices:
        if xms not in (start.xms_mib, target.xms_mib) and space.contains(replace(target, xms_mib=xms)):
            return xms
    raise ValueError('No legal intermediate heap for a fresh JVM rollout')


def initialize(baseline_path: Path, current_path: Path, output: Path) -> None:
    baseline = load_configuration(baseline_path)
    current = load_configuration(current_path)
    require(isinstance(baseline, DirectRunConfiguration) and isinstance(current, DirectRunConfiguration),
            'Supply direct policies for the desired and current baselines')
    if not isinstance(baseline, DirectRunConfiguration) or not isinstance(current, DirectRunConfiguration):
        raise ValueError('Direct policy required')
    target = baseline.execution.controller.baseline
    start = current.execution.controller.baseline
    detour = detour_heap(baseline.execution.space, start, target)
    alternate = replace(target, xms_mib=detour)
    intermediate = replace(baseline, execution=replace(baseline.execution, controller=replace(
        baseline.execution.controller, baseline=alternate)))
    output.mkdir(exist_ok=False)
    expected = output / 'initial-config.json'
    first = output / f'operator-{detour}-config.json'
    second = output / f'operator-{target.xms_mib}-config.json'
    for path, config in ((expected, current), (first, intermediate), (second, baseline)):
        exact_file(path, config.canonical_bytes + b'\n')
    preflight = output / f'pre-{detour}-report.json'
    run_module('analysis.study_preflight', ['--policy', str(first), '--expected-policy', str(expected),
               '--maintenance', '--report', str(preflight)], output / f'pre-{detour}.log')
    reports, journals = [], []
    for xms, config, initial, desired in ((detour, first, expected, alternate), (target.xms_mib, second, first, target)):
        report = output / f'operator-{xms}-report.json'
        journal = output / f'operator-{xms}.jsonl'
        run_module('analysis.study_operator', ['--policy', str(config), '--expected-policy', str(initial),
                   '--preflight-policy', str(first), '--preflight', str(preflight), '--journal', str(journal),
                   '--report', str(report), '--study', 'core-pilot'], output / f'operator-{xms}.log')
        after = output / f'after-{xms}-report.json'
        run_module('analysis.study_preflight', ['--policy', str(config), '--report', str(after)],
                   output / f'after-{xms}.log')
        actual = document(report.read_bytes())
        snapshot = document(after.read_bytes())
        require(cohort(actual['after'], desired, clean=True) == cohort(snapshot['evidence']['after'], desired, clean=True),
                'After-preflight differs from the new target cohort')
        reports.append(report)
        journals.append(journal)
        preflight = after
    proof = verify_initialization(reports[0], reports[1], preflight, journals[0], journals[1],
                                  initial=start, desired=target, configuration_paths=(first, second),
                                  detour_xms_mib=detour)
    exact_file(output / 'initialization-proof.json', canonical(proof) + b'\n')
    print('Verified fresh JVM cohort at the pilot baseline')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('baseline', 'current', 'output'):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    initialize(args.baseline, args.current, args.output)
