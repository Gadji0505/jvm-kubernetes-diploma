"""Replay exported real journals and independently audit raw request/counter evidence."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from dataclasses import asdict
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
for directory in ('.tools/python', 'src/optimizer-engine', 'src/load-generator'):
    sys.path.insert(0, str(ROOT / directory))

from jvm_optimizer.campaign_schedule import load_plan
from jvm_optimizer.configuration import (DirectRunConfiguration, execution_configuration,
    load_configuration, make_optimizer)
from jvm_optimizer.journal import Journal
from jvm_optimizer.memory_events import MemoryEvents
from jvm_optimizer.online import OnlineOptimizer
from jvm_optimizer.telemetry import traffic_runtime_bounds
from jvm_optimizer.trials import TrialLedger
from jvm_load.clock_projection import MAX_SAMPLE_GAP_S, fit_projection
from jvm_load.runner import ClockSample


def quantile(values: list[float], probability: float) -> float:
    ordered = sorted(values)
    position = probability * (len(ordered) - 1)
    lower, upper = math.floor(position), math.ceil(position)
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    parser.add_argument('--attempts', type=int, required=True)
    parser.add_argument('--require-modes', nargs='+', default=['baseline'])
    parser.add_argument('--runtime-evidence', type=Path,
        help='Pinned runner check JSON containing runtime; required for direct campaigns')
    parser.add_argument('--campaign-plan', type=Path)
    parser.add_argument('--campaign-plan-sha256')
    args = parser.parse_args()
    if (args.campaign_plan is None) != (args.campaign_plan_sha256 is None):
        parser.error('Campaign plan and pinned SHA-256 must be supplied together')
    directory = args.directory.resolve()
    exported = json.loads((directory / 'export-manifest.json').read_bytes())
    assert exported['status'] == 'PASS' and exported['exporter_removed'] is True
    hashes: dict[str, str] = {}
    for row in exported['files']:
        path = directory / row['path']
        assert path.resolve().is_relative_to(directory)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        assert digest == row['sha256'] and path.stat().st_size == row['bytes']
        hashes[row['path']] = digest
    for required in ('configuration.json', 'model.jsonl', 'trials.jsonl', 'operations.jsonl'):
        assert required in hashes
    document = load_configuration(directory / 'configuration.json')
    config = execution_configuration(document)
    campaign = (load_plan(args.campaign_plan, args.campaign_plan_sha256, exported['session'])
                if args.campaign_plan is not None else None)
    if campaign is not None:
        campaign.validate_config(document)
    binding = TrialLedger.read_binding(directory / 'trials.jsonl')
    if isinstance(document, DirectRunConfiguration) and args.runtime_evidence is None:
        parser.error('Direct campaign audit requires explicit --runtime-evidence')
    runtime_evidence = args.runtime_evidence or ROOT / 'docs/evidence/phase-6-oom-runner-image-check.txt'
    expected_runtime = json.loads(runtime_evidence.read_bytes())['runtime']
    assert binding['engine_runtime'] == expected_runtime
    with Journal(directory / 'operations.jsonl') as operations, make_optimizer(directory / 'model.jsonl',
        document) as model, TrialLedger(directory / 'trials.jsonl',
        binding, space=config.space, slo=config.slo, policy=config.objective) as ledger:
        ledger.verify_model(model)
        starts = [event for event in operations.events if event.get('kind') == 'cli_session_started']
        if campaign is not None:
            campaign.verify_history(starts)
            campaign.verify_prefix(document, (record.proposal for record in ledger.records))
        elif any(event.get('campaign') is not None for event in starts):
            parser.error('Pinned campaign export requires its original plan and SHA-256')
        assert len(ledger.records) == args.attempts and ledger.pending is model.pending is None
        measured = {event['operation_id']: event for event in operations.events if event.get('kind') == 'controller_measurement'}
        clock_records = [event for event in operations.events if event['kind'] == 'controller_traffic_clock']
        clock_by_operation = {event['operation_id']: event for event in clock_records}
        assert len(clock_by_operation) == len(clock_records)
        trials_by_operation = {record.operation_id: record.proposal.trial_id for record in ledger.records}
        for operation, evidence in clock_by_operation.items():
            assert trials_by_operation[operation] == evidence['trial_id']
            clocks = evidence['traffic_clock']
            assert isinstance(clocks, dict) and set(clocks) == {'before', 'after'}
            start, end = (ClockSample(**clocks[key]) for key in ('before', 'after'))
            assert evidence['offset_change_bound_s'] == start.offset_change_bound(end)
            assert evidence['offset_budget_s'] == config.window.clock_offset_budget_s
            samples = [start, *(ClockSample(**sample) for sample in evidence.get('intermediate_clocks', [])), end]
            assert all(left.monotonic_after <= right.monotonic_before
                       for left, right in zip(samples[:-1], samples[1:], strict=True))
        finalized = {event['operation_id']: event for event in operations.events if event.get('kind') == 'controller_trial_finalized'}
        rows: list[dict[str, object]] = []
        for record in ledger.records:
            assert record.phase == 'complete' and record.decision is not None
            assert record.operation_id in finalized
            item: dict[str, object] = {'trial': record.proposal.trial_id, 'mode': record.proposal.mode,
                'route': record.route, 'configuration': record.proposal.configuration.to_dict(),
                'keep_candidate': record.keep_candidate, 'failure': record.decision.failure, 'revocation': record.revocation,
                'predicted_mean': record.proposal.predicted_mean, 'predicted_std': record.proposal.predicted_std,
                'reference_objective': record.reference_objective}
            if isinstance(model, OnlineOptimizer):
                work = model.work_for(record.proposal.trial_id)
                if work is not None:
                    item['proposal_work'] = asdict(work)
            if record.proposal.mode == 'bayesian':
                assert record.proposal.predicted_mean is not None and math.isfinite(record.proposal.predicted_mean)
                assert record.proposal.predicted_std is not None and math.isfinite(record.proposal.predicted_std)
                assert record.proposal.predicted_std >= 0
            if isinstance(document, DirectRunConfiguration):
                assert record.proposal.predicted_mean is record.proposal.predicted_std is None
                assert 'direct_options' in binding and 'gp' not in binding
            if record.operation_id in measured:
                event = measured[record.operation_id]
                measurement = event['report']['measurement']
                assert measurement == asdict(record.decision.measurement)
                cpu = config.objective.cpu_weight * record.proposal.configuration.cpu_request_m / config.objective.cpu_baseline_m
                memory = config.objective.memory_weight * record.proposal.configuration.memory_request_mib / config.objective.memory_baseline_mib
                latency = config.objective.latency_weight * measurement['latency_p95_ms'] / config.objective.latency_baseline_ms
                objective = cpu + memory + latency
                observation = next((value for value in model.observations if value.proposal.trial_id == record.proposal.trial_id), None)
                if record.decision.failure is None:
                    assert observation is not None
                    assert math.isclose(objective, observation.assessment.objective, rel_tol=1e-12, abs_tol=1e-12)
                item['objective'] = objective
                raw_path = PurePosixPath(event['raw_log']).relative_to('/data/' + exported['session'])
                assert str(raw_path) in hashes
                raw = [json.loads(line) for line in (directory / str(raw_path)).read_text(encoding='utf-8').splitlines()]
                assert raw[0]['kind'] == 'header' and raw[-1]['kind'] == 'summary'
                phases: dict[str, object] = {}
                for phase, summary in (('warmup', raw[-1]['warmup']), ('measure', raw[-1]['measured'])):
                    if summary is None:
                        continue
                    requests = [value for value in raw if value['kind'] == 'request' and value['phase'] == phase]
                    counts = {'scheduled': len(requests), 'started': sum(value['started_at'] is not None for value in requests),
                              'succeeded': sum(value['outcome'] == 'success' for value in requests),
                              'dropped': sum(value['started_at'] is None for value in requests)}
                    counts['failed'] = counts['started'] - counts['succeeded']
                    assert all(summary[name] == value for name, value in counts.items())
                    assert sorted(value['sequence'] for value in requests) == list(range(len(requests)))
                    latencies = [value['latency_ms'] for value in requests if value['started_at'] is not None]
                    for value in requests:
                        if value['started_at'] is not None:
                            assert abs((value['finished_at'] - value['scheduled_at']) * 1000 - value['latency_ms']) < 0.01
                        if value['outcome'] == 'success':
                            assert 200 <= value['status'] < 300
                    for probability, key in ((0.95, 'p95_ms'), (0.99, 'p99_ms')):
                        assert math.isclose(quantile(latencies, probability), summary[key], rel_tol=1e-10, abs_tol=1e-10)
                    phases[phase] = counts | {'p95_ms': summary['p95_ms'], 'p99_ms': summary['p99_ms']}
                assert raw[-1]['measured'] == event['load']
                assert measurement['latency_p95_ms'] == event['load']['p95_ms']
                before, after = event['runtime_before'], event['runtime_after']
                assert [value['identity'] for value in before['pods']] == [value['identity'] for value in after['pods']]
                kills = sum(MemoryEvents.from_dict(old['memory_events']).delta(MemoryEvents.from_dict(new['memory_events']))
                            for old, new in zip(before['pods'], after['pods'], strict=True))
                assert kills == measurement['oom_kills']
                assert record.memory_events == tuple(MemoryEvents.from_dict(value['memory_events']) for value in before['pods'])
                route_before, route_after = event['route_before'], event['route_after']
                assert set(route_before) == set(route_after) == {'service', 'slices', 'endpoints', 'loopback_proxy', 'observed_at'}
                assert all(route_before[key] == route_after[key] for key in route_before if key != 'observed_at')
                lower = max(before['completed_at'], route_before['observed_at'])
                upper = min(after['started_at'], route_after['observed_at'])
                if 'traffic_clock' in event:
                    clocks = event['traffic_clock']
                    if record.operation_id in clock_by_operation:
                        assert clocks == clock_by_operation[record.operation_id]['traffic_clock']
                    assert set(clocks) == {'before', 'after'}
                    start, end = (ClockSample(**clocks[key]) for key in ('before', 'after'))
                    assert lower <= start.wall == raw[0]['wall_anchor'] and end.wall <= upper
                    query_window = event['report'].get('query_window_utc')
                    if query_window is None:
                        lower, upper = traffic_runtime_bounds(start, end, config.window)
                    else:
                        evidence = clock_by_operation[record.operation_id]
                        samples = [start, *(ClockSample(**reading) for reading in evidence['intermediate_clocks']), end]
                        projection = fit_projection(samples, max_gap_s=MAX_SAMPLE_GAP_S,
                                                    residual_budget_s=config.window.clock_offset_budget_s)
                        project = projection.traffic_time_to_utc
                        assert query_window == [project(event['load'][key]) for key in ('started_at', 'offered_end_at')]
                        warmup = event['warmup']
                        assert event['warmup_window_utc'] == (
                            [project(warmup[key]) for key in ('started_at', 'offered_end_at')] if warmup else None)
                        lower, upper = start.wall, start.project(end.monotonic_before)
                    assert lower == event['report']['runtime']['observed_before']
                    assert upper == event['report']['runtime']['observed_after']
                assert lower <= event['load']['started_at']
                assert event['load']['drain_end_at'] <= upper
                assert route_before['loopback_proxy'] is False
                item.update({'measurement': measurement, 'traffic': phases,
                    'complete_steps': event['report']['complete_steps'], 'expected_steps': event['report']['expected_steps']})
            else:
                assert record.decision.measurement is None
            rows.append(item)
        assert set(args.require_modes).issubset({row['mode'] for row in rows})
        report = {'status': 'PASS', 'scope': 'Functional real-cluster trace audit; not an algorithm comparison or uniform per-Pod traffic proof',
            'session': exported['session'], 'binding': binding, 'attempts': len(ledger.records),
            'observations': len(model.observations), 'failed_trials': len(model.failed_trials), 'trials': rows}
        if campaign is not None:
            report.update(campaign=campaign.binding(), planned_attempts=len(campaign.scales),
                          unused_attempts=len(campaign.scales) - len(ledger.records))
    assert all(hashlib.sha256((directory / name).read_bytes()).hexdigest() == digest for name, digest in hashes.items())
    (directory / 'verification.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8', newline='\n')
    print('PASS three real journal hash chains/replay, independent raw traffic counts/quantiles, exact kernel delta, route bracket; source files unchanged')
    print(json.dumps({'attempts': report['attempts'], 'observations': report['observations'], 'failed_trials': report['failed_trials'],
                      'trials': [{key: row[key] for key in ('trial', 'mode', 'route', 'keep_candidate')} for row in rows]}))


if __name__ == '__main__':
    main()
