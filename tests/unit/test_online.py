from __future__ import annotations

import shutil
import sys
import uuid
from contextlib import contextmanager
import unittest
from dataclasses import asdict, replace
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src/optimizer-engine"))
from jvm_optimizer.domain import LoadContext
from jvm_optimizer.journal import Journal
from jvm_optimizer.objective import SLO
from jvm_optimizer.online import DriftState, OnlineOptimizer, OnlineOptions, Proposal, ProposalWork
from jvm_optimizer.search import SearchOptions
from test_domain import CONFIG, MEASUREMENT

TEST_TEMP = Path(__file__).resolve().parents[2] / 'artifacts/test-runs'
TEST_TEMP.mkdir(parents=True, exist_ok=True)

@contextmanager
def scratch_directory():
    path = TEST_TEMP / str(uuid.uuid4())
    path.mkdir(mode=0o777)
    try:
        yield str(path)
    finally:
        if not path.resolve().is_relative_to(TEST_TEMP.resolve()):
            raise RuntimeError('Test directory escaped workspace')
        shutil.rmtree(path)

CONTEXT = LoadContext(100, 64, 1000)
OPTIONS = OnlineOptions(initial_points=3, history_size=8, repeat_every=7,
                        tune_every=3, search=SearchOptions(budget=64, population=8))


class JournalTests(unittest.TestCase):
    def test_real_file_chain_and_detached_events(self) -> None:
        with scratch_directory() as directory:
            path = Path(directory) / "журнал с пробелом.jsonl"
            event = {"kind": "данные", "nested": {"value": 3}}
            with Journal(path) as journal:
                journal.append(event)
                event["nested"]["value"] = 99
                self.assertEqual(3, journal.events[0]["nested"]["value"])
            with Journal(path) as journal:
                self.assertEqual("данные", journal.events[0]["kind"])
                journal.append({"kind": "next"})
            self.assertEqual(2, len(path.read_text(encoding="utf-8").splitlines()))

    def test_single_writer_real_lock(self) -> None:
        with scratch_directory() as directory:
            path = Path(directory) / "journal.jsonl"
            with Journal(path):
                with self.assertRaises(OSError):
                    Journal(path)
            with Journal(path) as reopened:
                reopened.append({"kind": "after_release"})

    def test_tamper_and_truncation_rejected(self) -> None:
        with scratch_directory() as directory:
            path = Path(directory) / "journal.jsonl"
            with Journal(path) as journal:
                journal.append({"kind": "original"})
            content = path.read_bytes()
            for corrupt in (content[:-1], content.replace(b"original", b"tampered"), b"{broken}\n"):
                path.write_bytes(corrupt)
                with self.assertRaises(ValueError):
                    Journal(path)
            path.write_bytes(content)
            with Journal(path) as journal:
                self.assertEqual(1, len(journal.events))


class OnlineTests(unittest.TestCase):
    def test_baseline_is_physical_pending_trial_and_replays(self) -> None:
        with scratch_directory() as directory:
            path = Path(directory) / "baseline.jsonl"
            with OnlineOptimizer(path, options=OPTIONS) as engine:
                proposal = engine.ask(CONTEXT, baseline=CONFIG)
                self.assertEqual("baseline", proposal.mode)
                self.assertEqual(CONFIG, proposal.configuration)
                self.assertEqual([], engine.observations)
                self.assertEqual(proposal, engine.ask(CONTEXT, baseline=CONFIG))
                self.assertEqual(proposal, engine.ask(CONTEXT))
                with self.assertRaises(ValueError):
                    engine.ask(CONTEXT, baseline=replace(CONFIG, xmx_mib=640))
            with OnlineOptimizer(path, options=OPTIONS) as restored:
                self.assertEqual(proposal, restored.pending)
                assessment = restored.tell(proposal.trial_id, MEASUREMENT)
                self.assertTrue(assessment.feasible)
                self.assertEqual(1, len(restored.observations))
                self.assertEqual("initial", restored.ask(CONTEXT).mode)

    def test_invalid_baseline_does_not_change_journal_or_pending(self) -> None:
        with scratch_directory() as directory:
            path = Path(directory) / "baseline.jsonl"
            with OnlineOptimizer(path, options=OPTIONS) as engine:
                original = path.read_bytes()
                with self.assertRaises(ValueError):
                    engine.ask(CONTEXT, baseline=replace(CONFIG, cpu_request_m=501))
                self.assertEqual(original, path.read_bytes())
                self.assertIsNone(engine.pending)
                random_proposal = engine.ask(CONTEXT)
                with self.assertRaises(ValueError):
                    engine.ask(CONTEXT, baseline=random_proposal.configuration)
                self.assertEqual(random_proposal, engine.pending)

    def test_initial_design_to_real_model_update(self) -> None:
        with scratch_directory() as directory, OnlineOptimizer(Path(directory) / "history.jsonl", options=OPTIONS) as engine:
            for index in range(3):
                proposal = engine.ask(CONTEXT)
                self.assertEqual("initial", proposal.mode)
                latency = 50 + proposal.configuration.xmx_mib / 32
                engine.tell(proposal.trial_id, replace(MEASUREMENT, latency_p95_ms=latency,
                                                       latency_p99_ms=latency * 1.2))
            proposal = engine.ask(CONTEXT)
            self.assertEqual("bayesian", proposal.mode)
            self.assertIsNotNone(proposal.predicted_mean)
            self.assertIsNotNone(proposal.predicted_std)
            old_prediction = proposal.predicted_mean
            old_features = [engine._features(proposal.configuration, CONTEXT)]
            engine.tell(proposal.trial_id, replace(MEASUREMENT, latency_p95_ms=190, latency_p99_ms=200))
            next_trial = engine.ask(CONTEXT)
            self.assertEqual("bayesian", next_trial.mode)
            self.assertEqual(4, len(engine.observations))
            self.assertNotEqual(old_prediction, next_trial.predicted_mean)
            updated = engine._objective_model.predict(old_features).mean[0]
            self.assertNotAlmostEqual(old_prediction, updated, places=4)
            self.assertEqual(4, engine._objective_model._x.shape[0])

    def test_work_is_bound_to_durable_proposals_and_survives_replay(self) -> None:
        options = replace(OPTIONS, initial_points=2, repeat_every=4)
        with scratch_directory() as directory:
            path = Path(directory) / "work.jsonl"
            with OnlineOptimizer(path, options=options) as engine:
                for baseline, expected_mode in ((CONFIG, "baseline"), (None, "initial"), (None, "bayesian")):
                    proposal = engine.ask(CONTEXT, baseline=baseline)
                    self.assertEqual(expected_mode, proposal.mode)
                    work = engine.work_for(proposal.trial_id)
                    assert work is not None
                    self.assertEqual(options.search.budget if expected_mode == "bayesian" else 0,
                                     work.acquisition_evaluations)
                    self.assertEqual(int(expected_mode == "bayesian"), work.proposal_prediction_rows)
                    self.assertGreaterEqual(work.elapsed_ns, 0)
                    self.assertEqual(proposal, engine.ask(CONTEXT))
                    self.assertIs(work, engine.work_for(proposal.trial_id))
                    engine.tell(proposal.trial_id, MEASUREMENT)
                repeat = engine.ask(CONTEXT)
                self.assertEqual("remeasure", repeat.mode)
                repeat_work = engine.work_for(repeat.trial_id)
                assert repeat_work is not None
                self.assertEqual((0, 1), (repeat_work.acquisition_evaluations, repeat_work.proposal_prediction_rows))
            with OnlineOptimizer(path, options=options) as restored:
                self.assertEqual(repeat, restored.pending)
                self.assertEqual(work, restored.work_for(proposal.trial_id))
                self.assertEqual(repeat_work, restored.work_for(repeat.trial_id))
            with Journal(path) as journal:
                self.assertEqual(4, sum(event.get("kind") == "proposal" for event in journal.events))

    def test_legacy_work_is_unknown_and_over_budget_record_is_rejected(self) -> None:
        with scratch_directory() as directory:
            path = Path(directory) / "old.jsonl"
            with OnlineOptimizer(path, options=OPTIONS):
                pass
            with Journal(path) as journal:
                proposal = Proposal(1, CONFIG, CONTEXT, 0, "baseline")
                journal.append({"kind": "proposal", "proposal": asdict(proposal)})
            with OnlineOptimizer(path, options=OPTIONS) as restored:
                self.assertEqual(proposal, restored.pending)
                self.assertIsNone(restored.work_for(1))
                restored.tell(1, MEASUREMENT)
            with Journal(path) as journal:
                proposal = Proposal(2, CONFIG, CONTEXT, 0, "bayesian", 1.0, 0.5)
                work = ProposalWork(OPTIONS.search.budget + 1, 1, 10)
                journal.append({"kind": "proposal", "proposal": asdict(proposal), "work": asdict(work)})
            with self.assertRaisesRegex(ValueError, "exceeds the configured budget"):
                OnlineOptimizer(path, options=OPTIONS)

    def test_pending_ask_is_idempotent_and_context_bound(self) -> None:
        with scratch_directory() as directory, OnlineOptimizer(Path(directory) / "history.jsonl", options=OPTIONS) as engine:
            proposal = engine.ask(CONTEXT)
            self.assertEqual(proposal, engine.ask(CONTEXT))
            with self.assertRaises(ValueError):
                engine.ask(replace(CONTEXT, arrival_rps=200))
            with self.assertRaises(ValueError):
                engine.tell(proposal.trial_id + 1, MEASUREMENT)
            engine.tell(proposal.trial_id, MEASUREMENT)
            with self.assertRaises(ValueError):
                engine.tell(proposal.trial_id, MEASUREMENT)

    def test_closed_engine_cannot_return_pending_or_accept_results(self) -> None:
        with scratch_directory() as directory:
            engine = OnlineOptimizer(Path(directory) / "history.jsonl", options=OPTIONS)
            proposal = engine.ask(CONTEXT)
            engine.close()
            with self.assertRaises(RuntimeError):
                engine.ask(CONTEXT)
            with self.assertRaises(RuntimeError):
                engine.tell(proposal.trial_id, MEASUREMENT)

    def test_pending_trial_and_future_seed_survive_restart(self) -> None:
        with scratch_directory() as directory:
            path = Path(directory) / "history.jsonl"
            with OnlineOptimizer(path, options=OPTIONS) as engine:
                for _ in range(3):
                    p = engine.ask(CONTEXT)
                    engine.tell(p.trial_id, MEASUREMENT)
                pending = engine.ask(CONTEXT)
            copy_path = Path(directory) / "copy.jsonl"
            shutil.copyfile(path, copy_path)
            with OnlineOptimizer(path, options=OPTIONS) as a, OnlineOptimizer(copy_path, options=OPTIONS) as b:
                self.assertEqual(pending, a.ask(CONTEXT))
                self.assertEqual(a.pending, b.pending)
                a.tell(pending.trial_id, MEASUREMENT)
                b.tell(pending.trial_id, MEASUREMENT)
                self.assertEqual(a.ask(CONTEXT), b.ask(CONTEXT))

    def test_remeasurement_is_new_observation_not_cache(self) -> None:
        options = replace(OPTIONS, initial_points=2, repeat_every=3)
        with scratch_directory() as directory, OnlineOptimizer(Path(directory) / "history.jsonl", options=options) as engine:
            for _ in range(2):
                p = engine.ask(CONTEXT)
                engine.tell(p.trial_id, MEASUREMENT)
            p = engine.ask(CONTEXT)
            self.assertEqual("remeasure", p.mode)
            engine.tell(p.trial_id, replace(MEASUREMENT, latency_p95_ms=120))
            matched = [o for o in engine.observations if o.proposal.configuration == p.configuration]
            self.assertEqual(2, len(matched))
            self.assertNotEqual(matched[0].assessment.objective, matched[1].assessment.objective)

    def test_missing_telemetry_is_recorded_but_excluded_from_training(self) -> None:
        with scratch_directory() as directory, OnlineOptimizer(Path(directory) / "history.jsonl", options=OPTIONS) as engine:
            for _ in range(5):
                p = engine.ask(CONTEXT)
                self.assertEqual("initial", p.mode)
                result = engine.tell(p.trial_id, replace(MEASUREMENT, coverage_fraction=0.2))
                self.assertFalse(result.data_valid)
            self.assertEqual(5, len(engine.observations))
            self.assertEqual([], engine._recent())

    def test_large_context_change_starts_new_epoch(self) -> None:
        with scratch_directory() as directory:
            path = Path(directory) / "history.jsonl"
            with OnlineOptimizer(path, options=OPTIONS) as engine:
                p = engine.ask(CONTEXT)
                engine.tell(p.trial_id, MEASUREMENT)
                changed = replace(CONTEXT, arrival_rps=1000)
                engine._drift = DriftState(count=4, mean=2)
                p = engine.ask(changed)
                self.assertEqual(1, p.epoch)
                self.assertEqual("initial", p.mode)
                self.assertEqual(0, engine._drift.count)
            with OnlineOptimizer(path, options=OPTIONS) as engine:
                self.assertEqual(p, engine.ask(changed))
                self.assertEqual(1, engine.epoch)

    def test_policy_fingerprint_and_failure_recovery(self) -> None:
        with scratch_directory() as directory:
            path = Path(directory) / "history.jsonl"
            with OnlineOptimizer(path, options=OPTIONS) as engine:
                p = engine.ask(CONTEXT)
                engine.fail(p.trial_id, "rollout timed out")
            with self.assertRaises(ValueError):
                OnlineOptimizer(path, options=OPTIONS, slo=SLO(latency_p95_ms=300))
            with OnlineOptimizer(path, options=OPTIONS) as engine:
                self.assertEqual(1, len(engine.failed_trials))
                self.assertEqual(2, engine.ask(CONTEXT).trial_id)

    def test_lcb_mode_and_window_bound(self) -> None:
        options = replace(OPTIONS, acquisition="lcb", history_size=3)
        with scratch_directory() as directory, OnlineOptimizer(Path(directory) / "history.jsonl", options=options) as engine:
            for _ in range(6):
                p = engine.ask(CONTEXT)
                engine.tell(p.trial_id, MEASUREMENT)
            self.assertEqual(3, len(engine._recent()))
            self.assertEqual("bayesian", p.mode)


class DriftTests(unittest.TestCase):
    def test_stationary_then_positive_or_negative_shift(self) -> None:
        for sign in (-1, 1):
            state = DriftState()
            for _ in range(20):
                state, changed = state.push(0, threshold=5)
                self.assertFalse(changed)
            detected = False
            for _ in range(10):
                state, changed = state.push(sign * 3, threshold=5)
                detected |= changed
            self.assertTrue(detected)

    def test_small_stationary_noise_does_not_trigger(self) -> None:
        state = DriftState()
        for value in np.random.default_rng(5).normal(0, 0.01, size=200):
            state, changed = state.push(float(value), threshold=8)
            self.assertFalse(changed)


if __name__ == "__main__":
    unittest.main()
