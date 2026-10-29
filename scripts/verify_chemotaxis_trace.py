"""Independent BFO/hybrid equations on a feasible, complete physical trace.

Uses validated domain records, never the production search/optimizer generator.
Reports only stages actually reached under the physical evaluation budget.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import cast

import numpy as np
from numpy.typing import NDArray

ROOT = Path(__file__).resolve().parents[1]
for directory in ('.tools/python', 'src/optimizer-engine', 'src/load-generator'):
    sys.path.insert(0, str(ROOT / directory))

from jvm_optimizer.configuration import DirectRunConfiguration, load_configuration
from jvm_optimizer.domain import Measurement, finite, integer
from jvm_optimizer.journal import mapping
from jvm_optimizer.online import Proposal

FloatArray = NDArray[np.float64]


def objects(value: object) -> list[dict[str, object]]:
    if not isinstance(value, list):
        raise ValueError('Expected a JSON array of objects')
    return [mapping(item, 'trace object') for item in cast(list[object], value)]


def read(path: Path) -> dict[str, object]:
    return mapping(json.loads(path.read_bytes()), 'trace document')


def verify(directory: Path) -> dict[str, object]:
    document = load_configuration(directory / 'configuration.json')
    if not isinstance(document, DirectRunConfiguration) or document.strategy.method not in ('bfo', 'hybrid'):
        raise ValueError('An explicit BFO or hybrid direct campaign is required')
    options, execution = document.strategy, document.execution
    audit, physical, manifest = (read(directory / name) for name in
        ('verification.json', 'direct-physical-proof.json', 'export-manifest.json'))
    assert audit['status'] == physical['status'] == manifest['status'] == 'PASS'
    events = [mapping(read_event, 'event') for read_event in
        (mapping(json.loads(line), 'journal row')['event'] for line in (directory / 'model.jsonl').read_bytes().splitlines())]
    proposals: list[tuple[Proposal, FloatArray | None]] = []
    observations: dict[int, Measurement] = {}
    for event in events:
        if event['kind'] == 'direct_proposal':
            proposal = Proposal.from_dict(mapping(event['proposal'], 'proposal'))
            raw = event['raw_point']
            if raw is None:
                point = None
            else:
                if not isinstance(raw, list) or len(cast(list[object], raw)) != 6:
                    raise ValueError('Six raw coordinates are required')
                coordinates = cast(list[object], raw)
                for coordinate in coordinates:
                    finite('raw coordinate', coordinate)
                point = np.asarray(coordinates, dtype=np.float64)
            proposals.append((proposal, point))
        elif event['kind'] == 'direct_observation':
            trial_id = event['trial_id']
            integer('trial id', cast(int, trial_id))
            observations[cast(int, trial_id)] = Measurement.from_dict(mapping(event['measurement'], 'measurement'))
        elif event['kind'] == 'direct_failure':
            raise ValueError('This equation audit requires a trace without failed feedback')
    assert len(proposals) == len(observations) == options.total_trials
    baseline = proposals[0][0]
    assert baseline.trial_id == 1 and baseline.mode == 'baseline'
    assert all(proposal.mode == 'direct_' + options.method and proposal.epoch == baseline.epoch
        and proposal.context == baseline.context for proposal, _ in proposals[1:])
    objective: dict[int, float] = {}
    for row in objects(audit['trials']):
        integer('audited trial', cast(int, row['trial']))
        finite('audited objective', row['objective'])
        objective[cast(int, row['trial'])] = float(cast(float, row['objective']))
    population, budget = options.population, options.total_trials - 1
    assert budget > population
    rng = np.random.default_rng(options.seed + 1009)
    best_point, best_score = np.zeros(6, dtype=np.float64), -float('inf')
    count, cursor, cycle, max_error = 0, 1, 0, 0.0
    stages: list[dict[str, object]] = []
    reproduction_cycles: list[int] = []

    def consume(raw: FloatArray, stage: str, details: dict[str, object]) -> tuple[FloatArray, FloatArray]:
        nonlocal count, cursor, best_point, best_score, max_error
        requested = np.clip(raw[:budget - count], 0, 1)
        points: list[tuple[float, ...]] = []
        scores: list[float] = []
        trials: list[int] = []
        for expected in requested:
            proposal, stored = proposals[cursor]
            assert stored is not None
            error = float(np.max(np.abs(expected - stored)))
            max_error = max(error, max_error)
            assert error <= 1e-14, ('Chemotaxis raw coordinate mismatch', proposal.trial_id, stage, error)
            measured = observations[proposal.trial_id]
            slo = execution.slo
            assert measured.duration_s >= slo.min_duration_s and measured.started >= slo.min_started
            assert measured.coverage_fraction >= slo.min_coverage_fraction and measured.max_staleness_s <= slo.max_staleness_s
            assert measured.latency_p95_ms <= slo.latency_p95_ms
            assert measured.failed == measured.dropped == measured.oom_kills == measured.restarts == 0
            assert measured.completion_fraction >= slo.min_completion_fraction
            actual = execution.space.encode(proposal.configuration)
            score = 1.0 / (1.0 + objective[proposal.trial_id])
            if score > best_score:
                best_point, best_score = np.asarray(actual, dtype=np.float64), score
            points.append(actual)
            scores.append(score)
            trials.append(proposal.trial_id)
            count, cursor = count + 1, cursor + 1
        stages.append({'kind': stage, 'cycle': cycle, 'rows': len(points), 'trials': trials, **details})
        return np.asarray(points, dtype=np.float64), np.asarray(scores, dtype=np.float64)

    position, fitness = consume(rng.random((population, 6)), 'initial_population', {})
    # The declared implementation consumes this draw for BFO as well, even
    # though velocity is only used by the hybrid PSO branch.
    velocity = rng.uniform(-0.1, 0.1, size=position.shape)
    personal_points, personal_scores = position.copy(), fitness.copy()

    def update_personal() -> None:
        improved = fitness > personal_scores
        personal_points[improved], personal_scores[improved] = position[improved], fitness[improved]

    while count < budget:
        cycle += 1
        if options.method == 'hybrid':
            inertia = 0.9 - 0.5 * count / budget
            first, second = rng.random(position.shape), rng.random(position.shape)
            velocity = np.clip(inertia * velocity + 1.5 * first * (personal_points - position)
                + 1.5 * second * (best_point - position), -0.25, 0.25)
            points, scores = consume(position + velocity, 'pso_velocity', {'inertia': inertia})
            position[:len(points)], fitness[:len(scores)] = points, scores
            update_personal()
        if count >= budget:
            break
        direction = rng.normal(size=position.shape)
        direction /= np.maximum(np.linalg.norm(direction, axis=1, keepdims=True), 1e-15)
        step = options.step_size * (1 - 0.8 * count / budget)
        active = np.arange(population)
        for swim in range(options.swim_steps):
            if not len(active) or count >= budget:
                break
            points, scores = consume(position[active] + step * direction[active], 'chemotaxis',
                {'step': step, 'swim_index': swim, 'active_particles': active.tolist()})
            selected = active[:len(points)]
            improved = scores > fitness[selected]
            indices = selected[improved]
            position[indices], fitness[indices] = points[improved], scores[improved]
            stages[-1]['improved_particles'] = indices.tolist()
            active = indices
            update_personal()
        if cycle % 4 == 0:
            parents = np.argsort(fitness)[::-1][:(population + 1) // 2]
            survivors = np.resize(parents, population)
            position, fitness = position[survivors].copy(), fitness[survivors].copy()
            personal_points, personal_scores = position.copy(), fitness.copy()
            velocity = np.zeros_like(position)
            reproduction_cycles.append(cycle)
        dispersed = np.flatnonzero(rng.random(population) < options.dispersal_probability)
        if len(dispersed) and count < budget:
            points, scores = consume(rng.random((len(dispersed), 6)), 'dispersal', {'particles': dispersed.tolist()})
            indices = dispersed[:len(points)]
            position[indices], fitness[indices] = points, scores
            personal_points[indices], personal_scores[indices] = points, scores
            velocity[indices] = 0
    assert count == budget and cursor == len(proposals)
    for row in objects(manifest['files']):
        assert isinstance(row['path'], str)
        assert hashlib.sha256((directory / row['path']).read_bytes()).hexdigest() == row['sha256']
    return {'status': 'PASS', 'session': manifest['session'], 'method': options.method,
        'physical_attempts': options.total_trials, 'population_evaluations': count, 'segment_seed': options.seed + 1009,
        'max_raw_coordinate_error': max_error, 'stages': stages, 'reproduction_cycles': reproduction_cycles,
        'scope': 'Independent equations for the declared greedy BFO/hybrid variant using actual feasible feedback. Reports only executed stages; no optimizer/search generator calls, no comparative performance claim.'}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    args = parser.parse_args()
    report = verify(args.directory)
    (args.directory / 'chemotaxis-equations-proof.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8', newline='\n')
    print('PASS independent', report['method'], 'equations;', report['population_evaluations'], 'actual population evaluations;', report['stages'])


if __name__ == '__main__':
    main()
