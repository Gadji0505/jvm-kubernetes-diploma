from __future__ import annotations

import sys
import unittest
import uuid
from dataclasses import asdict, replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src/optimizer-engine"))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src/load-generator"))
from jvm_optimizer.memory_events import MemoryEvents
from jvm_optimizer.journal import Journal
from jvm_optimizer.online import OnlineOptimizer, Proposal
from jvm_optimizer.telemetry import PodIdentity
from jvm_optimizer.trials import TrialLedger
from test_domain import CONFIG, MEASUREMENT
from test_online import CONTEXT, OPTIONS, scratch_directory

BINDING = {"deployment_uid": "owned-deployment", "image_digest": "fixed-test-image", "traffic_shape": "constant"}
COHORT = (PodIdentity("target-a", "00000000-0000-0000-0000-000000000001", "process-1", "containerd://" + "1" * 64),)

MEMORY = (MemoryEvents('/', '/sys/fs/cgroup/memory.events.local', 0, 0, 0, 1),)

class TrialLedgerTests(unittest.TestCase):
    def test_binding_is_durable_detached_and_read_under_the_real_lock(self):
        with scratch_directory() as directory:
            path = Path(directory) / 'trials'
            with TrialLedger(path, BINDING) as ledger:
                copy = ledger.binding
                copy['image_digest'] = 'changed-outside'
                self.assertEqual(BINDING, ledger.binding)
                with self.assertRaises(OSError):
                    TrialLedger.read_binding(path)
            recovered = TrialLedger.read_binding(path)
            self.assertEqual(BINDING, recovered)
            recovered['image_digest'] = 'changed-outside'
            with TrialLedger(path, BINDING) as ledger:
                self.assertEqual(BINDING, ledger.binding)
            data = path.read_bytes()
            path.write_bytes(data[:-1])
            with self.assertRaises(ValueError):
                TrialLedger.read_binding(path)

    def test_missing_and_older_descriptor_do_not_get_silently_migrated(self):
        with scratch_directory() as directory:
            path = Path(directory) / 'trials'
            with self.assertRaises(ValueError):
                TrialLedger.read_binding(path)
            self.assertFalse(path.exists())
            with Journal(path) as journal:
                journal.append({'kind': 'trial_header', 'schema': 2, 'fingerprint': 'older-policy'})
            original = path.read_bytes()
            with self.assertRaises(ValueError):
                TrialLedger.read_binding(path)
            self.assertEqual(original, path.read_bytes())

    def test_schema3_without_durable_kernel_counters_requires_explicit_migration(self):
        with scratch_directory() as directory:
            path = Path(directory) / 'trials'
            with Journal(path) as journal:
                journal.append({'kind': 'trial_header', 'schema': 3, 'binding': BINDING, 'fingerprint': 'a' * 64})
            original = path.read_bytes()
            with self.assertRaisesRegex(ValueError, 'migration'):
                TrialLedger.read_binding(path)
            self.assertEqual(original, path.read_bytes())

    def test_revoked_accept_rolls_back_but_keeps_the_valid_observation(self):
        with scratch_directory() as directory, OnlineOptimizer(Path(directory) / "model", options=OPTIONS) as model:
            path = Path(directory) / "trials"
            with TrialLedger(path, BINDING) as ledger:
                proposal = model.ask(CONTEXT)
                op = str(uuid.uuid4())
                ledger.begin(proposal, CONFIG, "rollout", operation_id=op, reference_objective=1000)
                self.measure(ledger, op)
                self.assertTrue(ledger.decide(op, MEASUREMENT).accept)
                ledger.revoke(op, "cohort_changed_before_accept", model)
            with TrialLedger(path, BINDING) as ledger:
                self.assertFalse(ledger.pending.keep_candidate)
                self.assertTrue(ledger.pending.decision.accept)
                ledger.complete(op, model, CONFIG)
                self.assertEqual(MEASUREMENT, model.observations[0].measurement)
                self.assertEqual([], model.failed_trials)

    def test_accept_cannot_be_revoked_after_learning(self):
        with scratch_directory() as directory, OnlineOptimizer(Path(directory) / "model", options=OPTIONS) as model, TrialLedger(Path(directory) / "trials", BINDING) as ledger:
            op = self.baseline(ledger, model)
            self.measure(ledger, op)
            ledger.decide(op, MEASUREMENT)
            model.tell(ledger.pending.proposal.trial_id, MEASUREMENT)
            with self.assertRaises(ValueError):
                ledger.revoke(op, "too_late", model)
            ledger.complete(op, model, CONFIG)

    def baseline(self, ledger, model):
        proposal = model.ask(CONTEXT, baseline=CONFIG)
        record = ledger.begin(proposal, CONFIG, "baseline", operation_id=str(uuid.uuid4()))
        return record.operation_id

    def measure(self, ledger, operation_id):
        ledger.applied(operation_id, COHORT, (0,), MEMORY)
        ledger.measuring(operation_id)

    def test_real_files_reopen_at_each_stage_and_learn_only_at_completion(self):
        with scratch_directory() as directory:
            path, model_path = Path(directory) / "trials.jsonl", Path(directory) / "model.jsonl"
            with OnlineOptimizer(model_path, options=OPTIONS) as model:
                with TrialLedger(path, BINDING) as ledger:
                    op = self.baseline(ledger, model)
                    self.assertEqual("begun", ledger.pending.phase)
                with TrialLedger(path, BINDING) as ledger:
                    ledger.verify_model(model)
                    ledger.applied(op, COHORT, (0,), MEMORY)
                with TrialLedger(path, BINDING) as ledger:
                    self.assertEqual(COHORT, ledger.pending.cohort)
                    self.assertEqual(MEMORY, ledger.pending.memory_events)
                    ledger.measuring(op)
                    decision = ledger.decide(op, MEASUREMENT)
                    self.assertTrue(decision.accept)
                    self.assertEqual([], model.observations)
                with TrialLedger(path, BINDING) as ledger:
                    ledger.verify_model(model)
                    record = ledger.complete(op, model, CONFIG)
                    self.assertEqual("complete", record.phase)
                    self.assertIsNone(ledger.pending)
                    self.assertEqual(1, len(model.observations))
            with OnlineOptimizer(model_path, options=OPTIONS) as model, TrialLedger(path, BINDING) as ledger:
                ledger.verify_model(model)
                self.assertEqual(1, len(ledger.records))
                self.assertEqual(MEASUREMENT, ledger.records[0].decision.measurement)

    def test_wrong_actual_state_cannot_train_or_complete(self):
        with scratch_directory() as directory, OnlineOptimizer(Path(directory) / "model", options=OPTIONS) as model, TrialLedger(Path(directory) / "trials", BINDING) as ledger:
            op = self.baseline(ledger, model)
            self.measure(ledger, op)
            ledger.decide(op, MEASUREMENT)
            with self.assertRaises(ValueError):
                ledger.complete(op, model, replace(CONFIG, cpu_request_m=600))
            self.assertEqual([], model.observations)
            self.assertEqual("decided", ledger.pending.phase)
            ledger.complete(op, model, CONFIG)

    def test_valid_slo_breach_and_worse_objective_are_observations_after_rollback(self):
        with scratch_directory() as directory, OnlineOptimizer(Path(directory) / "model", options=OPTIONS) as model, TrialLedger(Path(directory) / "trials", BINDING) as ledger:
            op = self.baseline(ledger, model)
            self.measure(ledger, op)
            ledger.decide(op, MEASUREMENT)
            ledger.complete(op, model, CONFIG)
            for measurement, reference in ((replace(MEASUREMENT, latency_p95_ms=300, latency_p99_ms=400), 1000), (MEASUREMENT, 0)):
                proposal = model.ask(CONTEXT)
                op = str(uuid.uuid4())
                ledger.begin(proposal, CONFIG, "rollout", operation_id=op, reference_objective=reference)
                self.measure(ledger, op)
                decision = ledger.decide(op, measurement)
                self.assertFalse(decision.accept)
                self.assertIsNone(decision.failure)
                ledger.complete(op, model, CONFIG)
            self.assertEqual(3, len(model.observations))
            self.assertEqual([], model.failed_trials)

    def test_incomplete_metrics_are_retained_but_not_numeric_model_observations(self):
        with scratch_directory() as directory, OnlineOptimizer(Path(directory) / "model", options=OPTIONS) as model, TrialLedger(Path(directory) / "trials", BINDING) as ledger:
            op = self.baseline(ledger, model)
            self.measure(ledger, op)
            invalid = replace(MEASUREMENT, coverage_fraction=0.5)
            decision = ledger.decide(op, invalid)
            self.assertFalse(decision.accept)
            self.assertIn("incomplete_telemetry", decision.failure)
            ledger.complete(op, model, CONFIG)
            self.assertEqual(invalid, ledger.records[0].decision.measurement)
            self.assertEqual([], model.observations)
            self.assertEqual(decision.failure, model.failed_trials[0][1])

    def test_interrupted_begin_and_orphan_ask_have_explicit_failure_records(self):
        with scratch_directory() as directory, OnlineOptimizer(Path(directory) / "model", options=OPTIONS) as model, TrialLedger(Path(directory) / "trials", BINDING) as ledger:
            orphan = model.ask(CONTEXT)
            ledger.verify_model(model)
            op = str(uuid.uuid4())
            ledger.begin(orphan, CONFIG, "unapplied", operation_id=op)
            with self.assertRaises(ValueError):
                ledger.applied(op, COHORT, (0,), MEMORY)
            ledger.decide(op, failure="interrupted_before_begin")
            ledger.complete(op, model, CONFIG)
            op = self.baseline(ledger, model)
            ledger.decide(op, failure="interrupted_before_durable_decision")
            ledger.complete(op, model, CONFIG)
            self.assertEqual(2, len(model.failed_trials))
            self.assertEqual([], model.observations)
            ledger.verify_model(model)

    def test_model_tell_gap_is_recovered_without_duplicate_learning(self):
        with scratch_directory() as directory:
            path, model_path = Path(directory) / "trials", Path(directory) / "model"
            with OnlineOptimizer(model_path, options=OPTIONS) as model, TrialLedger(path, BINDING) as ledger:
                op = self.baseline(ledger, model)
                self.measure(ledger, op)
                ledger.decide(op, MEASUREMENT)
                # This is the real on-disk prefix between model fsync and terminal fsync.
                model.tell(ledger.pending.proposal.trial_id, MEASUREMENT)
            with OnlineOptimizer(model_path, options=OPTIONS) as model, TrialLedger(path, BINDING) as ledger:
                ledger.verify_model(model)
                ledger.complete(op, model, CONFIG)
                self.assertEqual(1, len(model.observations))
                with self.assertRaises(ValueError):
                    ledger.complete(op, model, CONFIG)

    def test_model_failure_gap_is_recovered_without_duplicate_failure(self):
        with scratch_directory() as directory, OnlineOptimizer(Path(directory) / "model", options=OPTIONS) as model, TrialLedger(Path(directory) / "trials", BINDING) as ledger:
            op = self.baseline(ledger, model)
            ledger.decide(op, failure="transport_unavailable")
            model.fail(ledger.pending.proposal.trial_id, "transport_unavailable")
            ledger.verify_model(model)
            ledger.complete(op, model, CONFIG)
            self.assertEqual(1, len(model.failed_trials))

    def test_divergent_or_premature_model_resolution_blocks_recovery(self):
        for premature in (False, True):
            with self.subTest(premature=premature), scratch_directory() as directory, OnlineOptimizer(Path(directory) / "model", options=OPTIONS) as model, TrialLedger(Path(directory) / "trials", BINDING) as ledger:
                op = self.baseline(ledger, model)
                if not premature:
                    self.measure(ledger, op)
                    ledger.decide(op, MEASUREMENT)
                model.tell(ledger.pending.proposal.trial_id, replace(MEASUREMENT, latency_p95_ms=120))
                with self.assertRaises(ValueError):
                    ledger.verify_model(model)
                if not premature:
                    with self.assertRaises(ValueError):
                        ledger.complete(op, model, CONFIG)

    def test_illegal_transitions_preserve_file_and_state(self):
        with scratch_directory() as directory, OnlineOptimizer(Path(directory) / "model", options=OPTIONS) as model, TrialLedger(Path(directory) / "trials", BINDING) as ledger:
            op = self.baseline(ledger, model)
            path = Path(directory) / "trials"
            before = path.read_bytes()
            actions = (
                lambda: ledger.measuring(op), lambda: ledger.decide(op, MEASUREMENT),
                lambda: ledger.decide(op), lambda: ledger.decide(op, failure=""),
                lambda: ledger.applied(str(uuid.uuid4()), COHORT, (0,), MEMORY), lambda: ledger.applied(op, (), (), ()),
                lambda: ledger.applied(op, COHORT, (), MEMORY), lambda: ledger.applied(op, COHORT, (True,), MEMORY),
                lambda: ledger.applied(op, COHORT, (0,), ()),
                lambda: ledger.applied(op, COHORT + COHORT, (0, 0), MEMORY + MEMORY), lambda: ledger.complete(op, model, CONFIG),
                lambda: ledger.begin(model.pending, CONFIG, "baseline", operation_id=str(uuid.uuid4())),
            )
            for action in actions:
                with self.assertRaises(ValueError):
                    action()
                self.assertEqual(before, path.read_bytes())
                self.assertEqual("begun", ledger.pending.phase)
            self.measure(ledger, op)
            ledger.decide(op, MEASUREMENT)
            before = path.read_bytes()
            with self.assertRaises(ValueError):
                ledger.decide(op, failure="replacement")
            self.assertEqual(before, path.read_bytes())

    def test_same_policy_and_environment_required_and_lock_released_on_rejection(self):
        with scratch_directory() as directory:
            path = Path(directory) / "trials"
            with TrialLedger(path, BINDING):
                original = path.read_bytes()
            with self.assertRaises(ValueError):
                TrialLedger(path, {**BINDING, "image_digest": "different"})
            with self.assertRaises(ValueError):
                TrialLedger(path, BINDING, acceptance_tolerance=0.1)
            self.assertEqual(original, path.read_bytes())
            with TrialLedger(path, BINDING) as ledger:
                self.assertEqual((), ledger.records)

    def test_valid_hash_chain_cannot_hide_forged_accept_decision(self):
        with scratch_directory() as directory, OnlineOptimizer(Path(directory) / "model", options=OPTIONS) as model:
            path = Path(directory) / "trials"
            with TrialLedger(path, BINDING) as ledger:
                op = self.baseline(ledger, model)
                self.measure(ledger, op)
            with Journal(path) as journal:
                journal.append({"kind": "trial_decision", "operation_id": op,
                    "measurement": asdict(replace(MEASUREMENT, latency_p95_ms=300, latency_p99_ms=400)),
                    "accept": True, "failure": None})
            with self.assertRaises(ValueError):
                TrialLedger(path, BINDING)

    def test_reference_mode_sequence_and_uuid_invariants(self):
        with scratch_directory() as directory, TrialLedger(Path(directory) / "trials", BINDING) as ledger:
            proposal = Proposal(1, CONFIG, CONTEXT, 0, "initial")
            before = (Path(directory) / "trials").read_bytes()
            for p, route, reference, operation in (
                (proposal, "rollout", None, str(uuid.uuid4())),
                (proposal, "baseline", None, str(uuid.uuid4())),
                (replace(proposal, trial_id=2), "rollout", 1.0, str(uuid.uuid4())),
                (proposal, "rollout", 1.0, "not-uuid"),
                (replace(proposal, mode="baseline"), "rollout", 1.0, str(uuid.uuid4())),
            ):
                with self.assertRaises(ValueError):
                    ledger.begin(p, CONFIG, route, operation_id=operation, reference_objective=reference)
                self.assertEqual(before, (Path(directory) / "trials").read_bytes())


if __name__ == "__main__":
    unittest.main()
