from __future__ import annotations

import hashlib
import json
import unittest
from unittest.mock import patch

from recovery.cpu_followup import BOUNDARY, INTERRUPTION, ORIGINAL, PREFIX_EVENTS, WAL
from recovery.cpu_followup import dependency_change, prefix_sha, provenance


class ContinuationTests(unittest.TestCase):
    def test_change_requires_only_host_dependency_digest(self) -> None:
        recorded = {'host_runtime': {'dependencies_sha256': 'a', 'numpy': '2.3.5'}, 'runner_runtime': 'old'}
        current = {'host_runtime': {'dependencies_sha256': 'b', 'numpy': '2.3.5'}, 'runner_runtime': 'old'}
        self.assertEqual(dependency_change(recorded, current), {'before': 'a', 'after': 'b'})
        self.assertEqual(recorded['host_runtime']['dependencies_sha256'], 'a')
        with self.assertRaisesRegex(ValueError, 'more than'):
            dependency_change(recorded, dict(current, runner_runtime='different'))
        with self.assertRaisesRegex(ValueError, 'specific new'):
            dependency_change(recorded, recorded)

    def test_actual_prefix_can_extend_but_cannot_be_replaced(self) -> None:
        raw = WAL.read_bytes()
        lines = raw.splitlines(keepends=True)
        prefix = b''.join(lines[:PREFIX_EVENTS])
        self.assertEqual(prefix_sha(raw + b'new record\n'), hashlib.sha256(prefix).hexdigest())
        self.assertNotEqual(prefix_sha(b'!' + raw), prefix_sha(raw))
        with self.assertRaisesRegex(ValueError, 'Missing original WAL prefix'):
            prefix_sha(prefix[:-1])

    def test_actual_seal_binds_observed_host_and_original_boundary(self) -> None:
        recipe = json.loads(ORIGINAL.read_bytes())['recipe']
        observed = json.loads(INTERRUPTION.read_bytes())['bundled_host_dependencies_sha256']
        recipe['host_runtime']['dependencies_sha256'] = observed
        with patch('recovery.cpu_followup.frozen.recipe', return_value=recipe):
            binding, static = provenance()
        self.assertEqual(static['original_binding'], binding)
        self.assertEqual(static['next_ordinal'], BOUNDARY + 1)
        self.assertEqual(static['wal_prefix_sha256'], prefix_sha(WAL.read_bytes()))
