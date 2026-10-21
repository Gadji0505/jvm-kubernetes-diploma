from __future__ import annotations

import copy
import math
import os
import subprocess
import sys
import unittest
from dataclasses import asdict, replace
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src/optimizer-engine'))
from jvm_optimizer.direct import DirectBudgetExhausted, DirectOptimizer, DirectOptions, direct_fitness, project_global
from jvm_optimizer.domain import ChangeLimits, LoadContext, SearchSpace
from jvm_optimizer.journal import Journal
from jvm_optimizer.objective import assess
from jvm_optimizer.online import OnlineOptimizer
from jvm_optimizer.optimizer import TrialOptimizer
from jvm_optimizer.search import SearchOptions, search_batches
from test_domain import CONFIG, MEASUREMENT
from test_online import CONTEXT, scratch_directory

METHODS = ('static', 'random', 'pso', 'bfo', 'hybrid')


def synthetic_measurement(proposal):
    """Declared analytic test feedback, never a JVM benchmark result."""
    latency = 40 + 30 * sum(SearchSpace().encode(proposal.configuration))
    return replace(MEASUREMENT, started_at=1000 + 100 * proposal.trial_id,
        ended_at=1060 + 100 * proposal.trial_id, latency_p95_ms=latency,
        latency_p99_ms=max(150, latency))


def rewrite(path, events):
    with Journal(path) as journal:
        for event in events:
            journal.append(event)


class DirectTests(unittest.TestCase):
    def test_population_rows_match_independent_batch_driver_with_actual_global_feedback(self):
        # Independent row driver checks that the durable adapter feeds actual
        # projected coordinates/ranks back into the intended numerical method.
        for method in ('pso', 'bfo', 'hybrid'):
            with self.subTest(method=method), scratch_directory() as directory:
                options = DirectOptions(method=method, total_trials=26, population=4, seed=31)
                with DirectOptimizer(Path(directory) / 'direct', options=options) as model:
                    baseline = model.ask(CONTEXT, baseline=CONFIG)
                    model.tell(baseline.trial_id, MEASUREMENT)
                    process = search_batches(6, SearchOptions(method=method, population=4,
                        budget=25, seed=31 + 1009))
                    batch = next(process)
                    trial = 2
                    try:
                        while True:
                            actual_points, scores = [], []
                            for row in batch:
                                region = ChangeLimits((64, 128, 100, 100, 128, 256)).region(model.space, CONFIG)
                                expected = project_global(model.space, region, row.tolist())
                                proposal = model.ask(CONTEXT, region=region)
                                self.assertEqual(trial, proposal.trial_id)
                                self.assertEqual(expected, proposal.configuration)
                                if trial % 7 == 0:
                                    model.fail(trial, 'declared analytic failure')
                                    assessment = None
                                else:
                                    measurement = synthetic_measurement(proposal)
                                    if trial % 5 == 0:
                                        measurement = replace(measurement, latency_p95_ms=400, latency_p99_ms=450)
                                    assessment = model.tell(trial, measurement)
                                actual_points.append(model.space.encode(expected))
                                scores.append(direct_fitness(assessment))
                                trial += 1
                            try:
                                batch = process.send((np.asarray(actual_points), np.asarray(scores)))
                            except StopIteration as finished:
                                self.assertEqual(25, finished.value.evaluations)
                                break
                    finally:
                        process.close()
                    self.assertEqual(27, trial)
                    with self.assertRaises(DirectBudgetExhausted):
                        model.ask(CONTEXT)

    def test_every_method_replays_pending_and_partial_batches_without_new_evaluations(self):
        def drive(path, method, reopen):
            options = DirectOptions(method=method, total_trials=17, population=4, seed=37)
            model = DirectOptimizer(path, options=options)
            proposals, calls = [], []
            safe, context = CONFIG, CONTEXT
            try:
                for trial in range(1, 18):
                    if trial == 11:
                        context = LoadContext(500, 64, 1000)
                    region = ChangeLimits((64, 128, 100, 100, 128, 256)).region(model.space, safe)
                    baseline = safe if trial in (1, 11, 16) else None
                    contract: TrialOptimizer = model
                    proposed = contract.ask(context, baseline=baseline, region=region)
                    self.assertEqual(trial, proposed.trial_id)
                    self.assertIsNone(proposed.predicted_mean)
                    self.assertIsNone(proposed.predicted_std)
                    if reopen:
                        model.close()
                        model = DirectOptimizer(path, options=options)
                        self.assertEqual(proposed, model.ask(context, baseline=baseline, region=region))
                    proposals.append(proposed)
                    calls.append(trial)
                    if trial in (4, 9, 13):
                        model.fail(trial, 'explicit analytic execution failure')
                    else:
                        measurement = synthetic_measurement(proposed)
                        if trial in (6, 14):
                            measurement = replace(measurement, latency_p95_ms=300, latency_p99_ms=350)
                        if trial == 8:
                            measurement = replace(measurement, coverage_fraction=.1)
                        assessment = model.tell(trial, measurement)
                        if assessment.feasible and (baseline is not None or assessment.objective < assess(safe, MEASUREMENT).objective):
                            safe = proposed.configuration
                    if reopen:
                        model.close()
                        model = DirectOptimizer(path, options=options)
                self.assertEqual(list(range(1, 18)), calls)
                self.assertEqual(14, len(model.observations))
                self.assertEqual(3, len(model.failed_trials))
                self.assertIsNone(model.pending)
                before = path.read_bytes()
                with self.assertRaises(DirectBudgetExhausted):
                    model.ask(context)
                self.assertEqual(before, path.read_bytes())
                return proposals, model.observations, model.failed_trials
            finally:
                model.close()

        for method in METHODS:
            with self.subTest(method=method), scratch_directory() as directory:
                left = drive(Path(directory) / 'continuous', method, False)
                right = drive(Path(directory) / 'reopened', method, True)
                self.assertEqual(left, right)

    def test_static_repeats_are_fresh_measurements_and_anchor_is_immutable(self):
        with scratch_directory() as directory, DirectOptimizer(Path(directory) / 'direct',
                options=DirectOptions(method='static', total_trials=4)) as model:
            first = model.ask(CONTEXT, baseline=CONFIG)
            model.tell(first.trial_id, synthetic_measurement(first))
            before = model._journal.path.read_bytes()
            with self.assertRaises(ValueError):
                model.ask(CONTEXT, baseline=replace(CONFIG, cpu_request_m=550))
            self.assertEqual(before, model._journal.path.read_bytes())
            for _ in range(3):
                proposal = model.ask(CONTEXT)
                self.assertEqual(CONFIG, proposal.configuration)
                self.assertEqual('static', proposal.mode)
                model.tell(proposal.trial_id, synthetic_measurement(proposal))
            self.assertEqual(4, len({o.measurement.started_at for o in model.observations}))

    def test_global_projection_respects_new_regions_and_frozen_axes(self):
        space = SearchSpace()
        region = ChangeLimits((64, 128, 100, 100, 128, 256)).region(space, CONFIG)
        projected = project_global(space, region, (.5,) * 6)
        self.assertEqual(320, projected.xms_mib)  # local .5 would incorrectly produce256.
        region.validate(projected)
        frozen = ChangeLimits((0,) * 6).region(space, CONFIG)
        for point in ((0,) * 6, (1,) * 6, (.17,) * 6):
            self.assertEqual(CONFIG, project_global(space, frozen, point))
        for point in ((-.1,) * 6, (1.1,) * 6, (math.nan,) * 6, (.5,) * 5):
            with self.assertRaises(ValueError):
                project_global(space, region, point)

    def test_feedback_category_order_and_overflow_without_imputed_measurements(self):
        feasible = assess(CONFIG, MEASUREMENT)
        infeasible = assess(CONFIG, replace(MEASUREMENT, latency_p95_ms=400, latency_p99_ms=450))
        invalid = assess(CONFIG, replace(MEASUREMENT, coverage_fraction=.1))
        self.assertGreater(direct_fitness(feasible), direct_fitness(infeasible))
        self.assertGreater(direct_fitness(infeasible), direct_fitness(invalid))
        self.assertEqual(-1, direct_fitness(None))
        self.assertEqual(-1, direct_fitness(invalid))
        for constraints in ((1e308, 1e308), (math.inf,), (1e308,)):
            score = direct_fitness(replace(infeasible, constraints=constraints))
            self.assertTrue(math.isfinite(score))
            self.assertGreater(score, -1)
            self.assertLess(score, 0)
        with self.assertRaises(ValueError):
            direct_fitness(replace(infeasible, constraints=(math.nan,)))

    def test_requires_valid_calibration_and_context_change_resets_population(self):
        with scratch_directory() as directory, DirectOptimizer(Path(directory) / 'direct',
                options=DirectOptions(method='hybrid', total_trials=15, population=4, seed=9)) as model:
            with self.assertRaises(ValueError):
                model.ask(CONTEXT)
            q = model.ask(CONTEXT, baseline=CONFIG)
            model.fail(q.trial_id, 'failed baseline execution')
            with self.assertRaises(ValueError):
                model.ask(CONTEXT)
            q = model.ask(CONTEXT, baseline=CONFIG)
            model.tell(q.trial_id, MEASUREMENT)
            q = model.ask(CONTEXT)
            model.tell(q.trial_id, synthetic_measurement(q))
            changed = LoadContext(1000, 64, 1000)
            with self.assertRaises(ValueError):
                model.ask(changed)
            q = model.ask(changed, baseline=CONFIG)
            self.assertEqual(1, q.epoch)
            model.tell(q.trial_id, MEASUREMENT)
            raw = np.random.default_rng(9 + q.trial_id * 1009).random(6)
            actual = model.ask(changed)
            self.assertEqual(model.space.decode(raw.tolist()), actual.configuration)

    def test_pending_is_immutable_and_failed_trials_consume_budget(self):
        with scratch_directory() as directory, DirectOptimizer(Path(directory) / 'direct',
                options=DirectOptions(total_trials=2)) as model:
            q = model.ask(CONTEXT, baseline=CONFIG)
            before = model._journal.path.read_bytes()
            with self.assertRaises(ValueError):
                model.ask(LoadContext(500, 64, 1000))
            self.assertEqual(q, model.ask(CONTEXT))
            self.assertEqual(before, model._journal.path.read_bytes())
            model.tell(q.trial_id, MEASUREMENT)
            q = model.ask(CONTEXT)
            self.assertEqual(q, model.ask(CONTEXT))
            model.fail(q.trial_id, 'physical API unavailable')
            with self.assertRaises(DirectBudgetExhausted):
                model.ask(CONTEXT)
            self.assertEqual(1, len(model.observations))
            self.assertEqual(1, len(model.failed_trials))

    def test_small_declared_context_change_requires_calibration_without_mixing_batch_scores(self):
        with scratch_directory() as directory, DirectOptimizer(Path(directory) / 'direct',
                options=DirectOptions(method='pso', total_trials=8, population=3)) as model:
            q = model.ask(CONTEXT, baseline=CONFIG)
            model.tell(q.trial_id, MEASUREMENT)
            q = model.ask(CONTEXT)
            model.tell(q.trial_id, synthetic_measurement(q))
            changed = replace(CONTEXT, arrival_rps=101)
            self.assertEqual(model.epoch, model.epoch_for(changed))
            before = model._journal.path.read_bytes()
            with self.assertRaises(ValueError):
                model.ask(changed)
            self.assertEqual(before, model._journal.path.read_bytes())
            q = model.ask(changed, baseline=CONFIG)
            model.tell(q.trial_id, MEASUREMENT)
            expected = np.random.default_rng(model.options.seed + q.trial_id * 1009).random(6)
            self.assertEqual(model.space.decode(expected.tolist()), model.ask(changed).configuration)

    def test_header_rejects_strategy_budget_policy_and_bo_journal_replacement(self):
        with scratch_directory() as directory:
            path = Path(directory) / 'direct'
            options = DirectOptions(method='pso', total_trials=7, population=3)
            with DirectOptimizer(path, options=options):
                original = path.read_bytes()
            for changed in (replace(options, method='bfo'), replace(options, total_trials=8),
                            replace(options, seed=18)):
                with self.assertRaises(ValueError):
                    DirectOptimizer(path, options=changed)
                self.assertEqual(original, path.read_bytes())
            with self.assertRaises(ValueError):
                OnlineOptimizer(path)
            other = Path(directory) / 'bo'
            with OnlineOptimizer(other):
                bo_bytes = other.read_bytes()
            with self.assertRaises(ValueError):
                DirectOptimizer(other)
            self.assertEqual(bo_bytes, other.read_bytes())
            with Journal(path) as reopened:
                self.assertEqual(1, len(reopened.events))

    def test_semantically_wrong_but_validly_hashed_journal_fails_closed(self):
        with scratch_directory() as directory:
            path = Path(directory) / 'original'
            options = DirectOptions(method='hybrid', total_trials=7, population=3)
            with DirectOptimizer(path, options=options) as model:
                q = model.ask(CONTEXT, baseline=CONFIG)
                model.tell(q.trial_id, MEASUREMENT)
                model.ask(CONTEXT)
                original = model._journal.events
            for index, defect in enumerate(('raw', 'epoch', 'trial', 'mode', 'region', 'missing', 'extra')):
                events = list(copy.deepcopy(original))
                last = events[-1]
                if defect == 'raw':
                    last['raw_point'][0] = 1 - last['raw_point'][0]
                elif defect == 'epoch':
                    last['proposal']['epoch'] += 1
                elif defect == 'trial':
                    last['proposal']['trial_id'] += 1
                elif defect == 'mode':
                    last['proposal']['mode'] = 'bayesian'
                elif defect == 'region':
                    last['region']['native_reserve_mib'] += 1
                elif defect == 'missing':
                    del last['proposal']['context']
                else:
                    last['unused'] = 0
                target = Path(directory) / ('invalid-' + str(index))
                rewrite(target, events)
                data = target.read_bytes()
                with self.subTest(defect=defect), self.assertRaises(ValueError):
                    DirectOptimizer(target, options=options)
                self.assertEqual(data, target.read_bytes())

    def test_bo_replay_rejects_direct_mode_even_with_a_bo_header(self):
        with scratch_directory() as directory:
            path = Path(directory) / 'bo'
            with OnlineOptimizer(path) as model:
                model.ask(CONTEXT)
                events = list(model._journal.events)
            events[-1]['proposal']['mode'] = 'random'
            target = Path(directory) / 'wrong-mode'
            rewrite(target, events)
            with self.assertRaisesRegex(ValueError, 'BO journal cannot contain'):
                OnlineOptimizer(target)

    def test_closed_journal_write_poison_requires_recovery_and_never_resolves_numeric_result(self):
        with scratch_directory() as directory:
            path = Path(directory) / 'direct'
            with DirectOptimizer(path) as model:
                q = model.ask(CONTEXT, baseline=CONFIG)
                before = path.read_bytes()
                model._journal.close()  # A genuine closed file/lock, not a mocked IO result.
                with self.assertRaises(RuntimeError):
                    model.tell(q.trial_id, MEASUREMENT)
                self.assertEqual(before, path.read_bytes())
                with self.assertRaises(RuntimeError):
                    model.ask(CONTEXT)
            with DirectOptimizer(path) as recovered:
                self.assertEqual(q, recovered.pending)
                self.assertEqual([], recovered.observations)
                recovered.fail(q.trial_id, 'recovered interrupted calibration')

    def test_real_child_crash_releases_lock_and_restores_pending_partial_population(self):
        with scratch_directory() as directory:
            path = Path(directory) / 'crashed'
            source = '''import os,sys
from pathlib import Path
from jvm_optimizer.direct import DirectOptimizer,DirectOptions
from test_direct import synthetic_measurement
from test_domain import CONFIG
from test_online import CONTEXT
m=DirectOptimizer(Path(sys.argv[1]),options=DirectOptions(method='hybrid',total_trials=9,population=4))
q=m.ask(CONTEXT,baseline=CONFIG);m.tell(q.trial_id,synthetic_measurement(q))
for _ in range(2):
 q=m.ask(CONTEXT);m.tell(q.trial_id,synthetic_measurement(q))
m.ask(CONTEXT)
os._exit(23)
'''
            env = dict(os.environ)
            env['OPENBLAS_NUM_THREADS'] = '1'
            env['PYTHONPATH'] = os.pathsep.join(str(ROOT / p) for p in ('src/optimizer-engine', 'tests/unit'))
            child = subprocess.run([sys.executable, '-c', source, str(path)], env=env,
                                   capture_output=True, text=True, timeout=20)
            self.assertEqual(23, child.returncode, child.stderr)
            options = DirectOptions(method='hybrid', total_trials=9, population=4)
            with DirectOptimizer(path, options=options) as recovered, DirectOptimizer(
                    Path(directory) / 'reference', options=options) as reference:
                for _ in range(3):
                    q = reference.ask(CONTEXT, baseline=CONFIG if not reference.observations else None)
                    reference.tell(q.trial_id, synthetic_measurement(q))
                self.assertEqual(reference.ask(CONTEXT), recovered.pending)
                self.assertEqual(3, len(recovered.observations))
                for _ in range(6):
                    left, right = recovered.ask(CONTEXT), reference.ask(CONTEXT)
                    self.assertEqual(left, right)
                    recovered.tell(left.trial_id, synthetic_measurement(left))
                    reference.tell(right.trial_id, synthetic_measurement(right))
                self.assertEqual(reference.observations, recovered.observations)

    def test_direct_options_reject_invalid_parameters(self):
        for kwargs in ({'method': 'unknown'}, {'total_trials': True}, {'population': 1},
                       {'method': 'pso', 'total_trials': 4}, {'seed': -1}, {'swim_steps': 0},
                       {'step_size': math.nan}, {'dispersal_probability': 1.1},
                       {'context_shift_threshold': 0}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                DirectOptions(**kwargs)


if __name__ == '__main__':
    unittest.main()
