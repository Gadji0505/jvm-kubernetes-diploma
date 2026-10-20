from __future__ import annotations

import json
import sys
import unittest
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src/optimizer-engine'))
from jvm_optimizer.memory_events import MemoryEvents

BASE = MemoryEvents('/', '/sys/fs/cgroup/memory.events.local', 2, 1, 4, 1000)


class MemoryEventsTests(unittest.TestCase):
    def test_saved_genuine_child_oom_is_one_kill_despite_unchanged_jvm(self):
        report = json.loads((ROOT / 'docs/evidence/phase-6-child-oom-aedccfb06f14.json').read_bytes())
        before = MemoryEvents.from_target(report['before']['memoryEvents'])
        after = MemoryEvents.from_target(report['after']['memoryEvents'])
        self.assertIsNotNone(before)
        self.assertEqual(1, before.delta(after))
        self.assertEqual(report['before']['jvmRunId'], report['after']['jvmRunId'])
        self.assertEqual(0, report['main_restart_count'])

    def test_monotonic_counters_allow_zero_only_after_actual_source_comparison(self):
        self.assertEqual(0, BASE.delta(replace(BASE, max_events=9, observed_at_epoch_millis=1001)))
        self.assertEqual(2, BASE.delta(replace(BASE, oom_events=5, oom_kills=3, max_events=9, observed_at_epoch_millis=1002)))

    def test_reset_moved_source_and_backwards_source_clock_are_not_zero(self):
        for changed in (replace(BASE, oom_kills=0), replace(BASE, oom_events=0), replace(BASE, max_events=3),
                        replace(BASE, observed_at_epoch_millis=999), replace(BASE, cgroup_path='/new'),
                        replace(BASE, events_file='/other/memory.events.local')):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                BASE.delta(changed)

    def test_exact_integer_schema_and_paths_are_required(self):
        for name in ('oom_events', 'oom_kills', 'max_events', 'observed_at_epoch_millis'):
            for invalid in (True, 1.0, -1, '1', 2**63):
                with self.subTest(name=name, invalid=invalid), self.assertRaises(ValueError):
                    replace(BASE, **{name: invalid})
        for name, invalid in (('cgroup_path', '/a/../b'), ('cgroup_path', '//group'),
                              ('events_file', '/sys/fs/cgroup/memory.events'), ('scope', 'cgroup_v1')):
            with self.subTest(name=name, invalid=invalid), self.assertRaises(ValueError):
                replace(BASE, **{name: invalid})

    def test_roundtrip_preserves_initial_counter_for_a_real_file_journal(self):
        self.assertEqual(BASE, MemoryEvents.from_dict(BASE.to_dict()))
        for invalid in (BASE.to_dict() | {'unknown': 1}, {'oom_kills': 0}, None):
            with self.assertRaises(ValueError):
                MemoryEvents.from_dict(invalid)

    def test_unavailable_or_malformed_target_data_never_invents_zero(self):
        proof = json.loads((ROOT / 'docs/evidence/phase-6-child-oom-aedccfb06f14.json').read_bytes())['before']['memoryEvents']
        for invalid in (None, {}, proof | {'available': False}, proof | {'available': 1},
                        proof | {'oomKills': None}, proof | {'oomKills': True}, proof | {'scope': 'events'},
                        proof | {'unavailableReason': 'io_error'}, proof | {'unknown': 1}):
            with self.subTest(invalid=invalid):
                self.assertIsNone(MemoryEvents.from_target(invalid))
