"""Reproduce illustrative 400 RPS, B97 storage scenarios from measured CPU calibration."""
from __future__ import annotations

import argparse
import hashlib
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from analysis.study_bundle import document
from analysis.warmup_statistics import ROOT, sha
from jvm_optimizer.configuration import execution_configuration, load_configuration
from jvm_optimizer.journal import canonical
from research.campaign_capacity import observed_storage, requirements
from research.prepare_campaign_plan import prepare

TEMPLATE = ROOT / 'docs/evidence/utc-final-restart-boundary/policy-20.json'


def run(snapshot: Path, output: Path) -> dict[str, object]:
    live = document(snapshot.read_bytes())
    samples = observed_storage()
    template = execution_configuration(load_configuration(TEMPLATE))
    scenarios = []
    for warmup in (160, 640):
        for blocks in (2, 5):
            case = f'cpu-w{warmup}-b{blocks}'
            base = replace(template, traffic=replace(template.traffic, warmup_s=float(warmup)))
            plan, configs = prepare(base, study=case, blocks=blocks, order_seed=173, trial_seed=179,
                                    scales=(1.0,) * 97)
            with TemporaryDirectory(prefix='capacity-plan-', dir=output.parent) as scratch:
                path = Path(scratch)
                plan_path = path / 'plan.json'
                plan_path.write_bytes(plan)
                for session, config in configs.items():
                    (path / f'{session}.json').write_bytes(config.canonical_bytes + b'\n')
                report = requirements(plan_path, hashlib.sha256(plan).hexdigest(), samples, live)
            scenarios.append(dict(study=case, warmup_s=warmup, blocks=blocks,
                                  plan=document(plan), projection=report))
    report = dict(status='ILLUSTRATIVE_CAPACITY_SCENARIOS', template_sha256=sha(TEMPLATE),
                  analysis_sha256=sha(Path(__file__)), scenarios=scenarios)
    with output.open('xb') as file:
        file.write(canonical(report) + b'\n')
    for scenario in scenarios:
        projection = scenario['projection']
        row = projection['rows'][0]
        storage = projection['retention']
        print(scenario['study'], projection['campaigns'], len(samples),
              projection['assumptions']['request_bytes_per_arrival'], row['raw_bytes'],
              row['exporter_default_fits'], storage['retained_host_bytes'], storage['archive_only_host_bytes'],
              projection['archive_only_forecast_fits'], round(projection['traffic_seconds'] / 3600, 3))
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('snapshot', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    run(args.snapshot, args.output)
