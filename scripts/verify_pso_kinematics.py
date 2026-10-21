"""Independent PSO equation check on a complete, feasible physical direct trace.

Does not call DirectOptimizer, search_batches, maximize, or a surrogate model.
Requires a single calibration/context segment and no failed/missing feedback.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np

AXES = ('xms_mib', 'xmx_mib', 'cpu_request_m', 'cpu_limit_m', 'memory_request_mib', 'memory_limit_mib')


def verify(directory: Path) -> dict[str, object]:
    config = json.loads((directory / 'configuration.json').read_bytes())
    audit = json.loads((directory / 'verification.json').read_bytes())
    physical = json.loads((directory / 'direct-physical-proof.json').read_bytes())
    manifest = json.loads((directory / 'export-manifest.json').read_bytes())
    assert audit['status'] == physical['status'] == manifest['status'] == 'PASS'
    assert config['schema'] == 2 and config['strategy']['method'] == 'pso'
    options, execution = config['strategy'], config['execution']
    events = [json.loads(line)['event'] for line in (directory / 'model.jsonl').read_bytes().splitlines()]
    proposals = [event for event in events if event['kind'] == 'direct_proposal']
    observations = {event['trial_id']: event['measurement'] for event in events if event['kind'] == 'direct_observation'}
    assert not any(event['kind'] == 'direct_failure' for event in events)
    assert len(proposals) == len(observations) == options['total_trials']
    baseline = proposals[0]['proposal']
    assert baseline['mode'] == 'baseline' and baseline['trial_id'] == 1
    assert all(event['proposal']['mode'] == 'direct_pso' and event['proposal']['epoch'] == baseline['epoch']
        and event['proposal']['context'] == baseline['context'] for event in proposals[1:])
    lookup = {trial['trial']: trial for trial in audit['trials']}
    glo = execution['space']['axes']
    population, budget = options['population'], options['total_trials'] - 1
    assert budget > population
    seed = options['seed'] + baseline['trial_id'] * 1009
    rng = np.random.default_rng(seed)
    position = np.zeros((population, 6))
    fitness = np.zeros(population)
    best_point, best_score = np.zeros(6), -float('inf')
    count, cursor = 0, 1
    batches: list[dict[str, object]] = []
    max_error = 0.0

    def consume(raw: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        nonlocal count, cursor, best_point, best_score, max_error
        points, scores = [], []
        slo = execution['slo']
        for point in raw:
            event = proposals[cursor]
            proposal = event['proposal']
            stored = np.asarray(event['raw_point'], dtype=np.float64)
            error = float(np.max(np.abs(point - stored)))
            max_error = max(max_error, error)
            assert error <= 1e-14, ('PSO raw coordinate mismatch', proposal['trial_id'], error)
            measured = observations[proposal['trial_id']]
            # This verifier explicitly covers valid feasible physical windows.
            assert measured['ended_at'] - measured['started_at'] >= slo['min_duration_s']
            assert measured['started'] >= slo['min_started']
            assert measured['coverage_fraction'] >= slo['min_coverage_fraction']
            assert measured['max_staleness_s'] <= slo['max_staleness_s']
            assert measured['latency_p95_ms'] <= slo['latency_p95_ms']
            assert measured['failed'] == measured['dropped'] == measured['oom_kills'] == measured['restarts'] == 0
            assert measured['succeeded'] / measured['scheduled'] >= slo['min_completion_fraction']
            actual = np.asarray([(proposal['configuration'][name] - axis['low']) / (axis['high'] - axis['low'])
                if axis['high'] != axis['low'] else 0.0 for name, axis in zip(AXES, glo, strict=True)])
            objective = lookup[proposal['trial_id']]['objective']  # Independently recomputed by upstream raw audit.
            score = 1.0 / (1.0 + objective)
            if score > best_score:
                best_point, best_score = actual.copy(), score
            points.append(actual)
            scores.append(score)
            count += 1
            cursor += 1
        return np.asarray(points), np.asarray(scores)

    initial = rng.random((population, 6))
    position, fitness = consume(initial)
    velocity = rng.uniform(-0.1, 0.1, size=position.shape)
    personal_points, personal_scores = position.copy(), fitness.copy()
    batches.append({'kind': 'initial_population', 'rows': population})
    while count < budget:
        inertia = 0.9 - 0.5 * count / budget
        cognitive_random = rng.random(position.shape)
        social_random = rng.random(position.shape)
        velocity = np.clip(inertia * velocity + 1.5 * cognitive_random * (personal_points - position)
            + 1.5 * social_random * (best_point - position), -0.25, 0.25)
        candidates = np.clip(position + velocity, 0, 1)[:budget - count]
        points, scores = consume(candidates)
        position[:len(points)], fitness[:len(scores)] = points, scores
        improved = fitness > personal_scores
        personal_points[improved], personal_scores[improved] = position[improved], fitness[improved]
        batches.append({'kind': 'velocity_update', 'inertia': inertia, 'rows': len(points)})
    assert count == budget and cursor == len(proposals)
    assert sum(batch['kind'] == 'velocity_update' for batch in batches) >= 1
    for file in manifest['files']:
        assert hashlib.sha256((directory / file['path']).read_bytes()).hexdigest() == file['sha256']
    return {'status': 'PASS', 'session': manifest['session'], 'physical_attempts': options['total_trials'],
        'population_evaluations': count, 'segment_seed': seed, 'batches': batches,
        'max_raw_coordinate_error': max_error, 'best_population_rank': best_score,
        'scope': 'Independent explicit PSO equations using actual globally encoded projected configurations and feasible measured feedback; no generator/model replay calls. Single-context no-failure trace only; no comparative claim.'}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    args = parser.parse_args()
    report = verify(args.directory)
    (args.directory / 'pso-kinematics-proof.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8', newline='\n')
    print('PASS independent PSO physical kinematics:', report['population_evaluations'], 'actual population evaluations;', report['batches'])


if __name__ == '__main__':
    main()
