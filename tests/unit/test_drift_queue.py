import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from jvm_optimizer.configuration import DirectRunConfiguration, load_configuration
from research.run_drift_queue import advance, campaigns, inspect_queue, starting_policy, verify_start


class DriftQueueTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.items = campaigns(self.root)
        self.baseline = self.items[0].config.controller.baseline
        self.current = replace(self.baseline, cpu_request_m=300)
        self.first = self.items[0]

    def test_read_only_plan_and_separate_current_state(self) -> None:
        self.assertEqual((0, self.current), inspect_queue(self.root, self.items, self.current))
        self.assertFalse(list(self.root.iterdir()))
        self.assertEqual(8, len({i.name for i in self.items}))
        for item in self.items:
            self.assertEqual(self.baseline, item.config.controller.baseline)
            path = item.paths.initial_policy
            assert path is not None
            path.write_bytes(starting_policy(item, self.current))
            policy = load_configuration(path)
            self.assertIsInstance(policy, DirectRunConfiguration)
            self.assertEqual(self.current, policy.execution.controller.baseline)
            self.assertNotEqual(self.current, self.baseline)
        with self.assertRaisesRegex(ValueError, "Stale"):
            inspect_queue(self.root, self.items, self.current)

    def test_partial_session_and_gap_block_restart(self) -> None:
        folder = self.first.paths.search / self.items[1].name
        folder.mkdir(parents=True)
        with self.assertRaisesRegex(ValueError, "Gap"):
            inspect_queue(self.root, self.items, self.current)
        (self.first.paths.search / self.first.name).mkdir()
        with self.assertRaisesRegex(ValueError, "Predecessor audit unavailable"):
            inspect_queue(self.root, self.items, self.current)

    def test_staged_policy_must_match_last_state(self) -> None:
        path = self.first.paths.initial_policy
        assert path is not None
        path.write_bytes(starting_policy(self.first, self.current))
        self.assertEqual(0, inspect_queue(self.root, self.items, self.current)[0])
        with self.assertRaisesRegex(ValueError, "Stale"):
            inspect_queue(self.root, self.items, self.baseline)
        with self.assertRaisesRegex(ValueError, "digest"):
            advance(path, "0" * 64, None)

    def test_orphan_manifest_is_not_a_fresh_campaign(self) -> None:
        self.first.paths.search.mkdir()
        (self.first.paths.search / (self.first.name + ".job.json")).write_bytes(self.first.manifest)
        with self.assertRaisesRegex(ValueError, "Unreconciled"):
            inspect_queue(self.root, self.items, self.current)

    def test_receipt_alone_does_not_prove_a_fresh_start(self) -> None:
        (self.root / "initialization-proof.json").write_text('{"status":"PASS"}', encoding="utf-8")
        with self.assertRaises(FileNotFoundError):
            verify_start(self.root, self.current, self.first.config, set())
        self.assertEqual(1, len(list(self.root.iterdir())))
