from __future__ import annotations

import shutil
import sys
import unittest
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src/optimizer-engine'))
from jvm_optimizer.baselines import run_direct
from jvm_optimizer.domain import Axis, ChangeLimits, SearchSpace
from jvm_optimizer.online import OnlineOptimizer
from jvm_optimizer.search import SearchOptions
from test_domain import CONFIG, MEASUREMENT
from test_online import CONTEXT, OPTIONS, scratch_directory


class OnlineRegionTests(unittest.TestCase):
    def test_local_search_retains_global_features_and_remeasures_after_exhaustion(self):
        space = SearchSpace()
        region = ChangeLimits((0, 0, 50, 0, 0, 0)).region(space, CONFIG)
        with scratch_directory() as directory, OnlineOptimizer(Path(directory) / 'model', space, options=OPTIONS) as engine:
            first = engine.ask(CONTEXT, baseline=CONFIG, region=region)
            engine.tell(first.trial_id, MEASUREMENT)
            for i in range(7):
                proposal = engine.ask(CONTEXT, region=region)
                region.validate(proposal.configuration)
                self.assertEqual(space.encode(proposal.configuration), engine._features(proposal.configuration, CONTEXT)[:6])
                if i >= 2:
                    self.assertEqual('remeasure', proposal.mode)
                    self.assertIsNotNone(proposal.predicted_mean)
                    self.assertIsNotNone(proposal.predicted_std)
                engine.tell(proposal.trial_id, replace(MEASUREMENT, latency_p95_ms=100 + i))
            self.assertEqual(8, len(engine.observations))
            self.assertEqual(3, len({o.proposal.configuration for o in engine.observations}))
            self.assertEqual(list(range(1, 9)), [o.proposal.trial_id for o in engine.observations])

    def test_singleton_design_retries_failed_measurements_and_eventually_fits_a_real_gp(self):
        space = SearchSpace(tuple(Axis(value, value, 1) for value in CONFIG.values()))
        with scratch_directory() as directory, OnlineOptimizer(Path(directory) / 'model', space, options=OPTIONS) as engine:
            first = engine.ask(CONTEXT)
            engine.fail(first.trial_id, 'HTTP transport unavailable')
            for i in range(6):
                proposal = engine.ask(CONTEXT)
                self.assertEqual('remeasure', proposal.mode)
                self.assertEqual(CONFIG, proposal.configuration)
                if i >= OPTIONS.initial_points:
                    self.assertIsNotNone(proposal.predicted_mean)
                engine.tell(proposal.trial_id, replace(MEASUREMENT, latency_p95_ms=100 + i))
            self.assertEqual(1, len(engine.failed_trials))
            self.assertEqual(6, len(engine.observations))
            self.assertIsNotNone(engine._objective_model)

    def test_periodic_repeat_cannot_escape_the_current_region(self):
        options = replace(OPTIONS, repeat_every=2)
        space = SearchSpace()
        with scratch_directory() as directory, OnlineOptimizer(Path(directory) / 'model', space, options=options) as engine:
            first = engine.ask(CONTEXT, baseline=CONFIG)
            engine.tell(first.trial_id, MEASUREMENT)
            for cpu in (450, 550):
                config = replace(CONFIG, cpu_request_m=cpu)
                region = ChangeLimits((0,) * 6).region(space, config)
                proposal = engine.ask(CONTEXT, region=region)
                self.assertEqual(config, proposal.configuration)
                engine.tell(proposal.trial_id, MEASUREMENT)
            proposal = engine.ask(CONTEXT, region=region)
            self.assertEqual('remeasure', proposal.mode)
            self.assertEqual(550, proposal.configuration.cpu_request_m)

    def test_invalid_or_incompatible_pending_region_does_not_mutate_the_journal(self):
        space = SearchSpace()
        with scratch_directory() as directory, OnlineOptimizer(Path(directory) / 'model', space, options=OPTIONS) as engine:
            path = Path(directory) / 'model'
            before = path.read_bytes()
            with self.assertRaises(ValueError):
                engine.ask(CONTEXT, region=SearchSpace(native_reserve_mib=256))
            self.assertEqual(before, path.read_bytes())
            proposal = engine.ask(CONTEXT, baseline=CONFIG)
            before = path.read_bytes()
            other = ChangeLimits((0,) * 6).region(space, replace(CONFIG, cpu_request_m=550))
            with self.assertRaises(ValueError):
                engine.ask(CONTEXT, region=other)
            self.assertEqual(before, path.read_bytes())
            self.assertEqual(proposal, engine.pending)

    def test_region_pending_and_future_sampling_survive_actual_file_reopen(self):
        space = SearchSpace()
        region = ChangeLimits((0, 0, 50, 0, 64, 64)).region(space, CONFIG)
        with scratch_directory() as directory:
            path = Path(directory) / 'model'
            with OnlineOptimizer(path, space, options=OPTIONS) as engine:
                p = engine.ask(CONTEXT, baseline=CONFIG, region=region)
                engine.tell(p.trial_id, MEASUREMENT)
                pending = engine.ask(CONTEXT, region=region)
            copied = Path(directory) / 'copy'
            shutil.copyfile(path, copied)
            with OnlineOptimizer(path, space, options=OPTIONS) as a, OnlineOptimizer(copied, space, options=OPTIONS) as b:
                self.assertEqual(pending, a.ask(CONTEXT, region=region))
                self.assertEqual(a.pending, b.pending)
                a.tell(pending.trial_id, MEASUREMENT)
                b.tell(pending.trial_id, MEASUREMENT)
                self.assertEqual(a.ask(CONTEXT, region=region), b.ask(CONTEXT, region=region))

    def test_frozen_direct_baselines_still_perform_every_declared_evaluation(self):
        space = ChangeLimits((0,) * 6).region(SearchSpace(), CONFIG)
        for method in ('random', 'pso', 'bfo', 'hybrid'):
            calls = []
            def evaluate(config):
                calls.append(config)
                return replace(MEASUREMENT, latency_p95_ms=100 + len(calls))
            with self.subTest(method=method):
                result = run_direct(evaluate, SearchOptions(method=method, population=4, budget=16), space)
                self.assertEqual([CONFIG] * 16, calls)
                self.assertEqual(16, len(result.trials))
                self.assertEqual(16, len({t.measurement.latency_p95_ms for t in result.trials}))
