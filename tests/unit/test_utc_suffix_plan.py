from __future__ import annotations

import unittest
from unittest.mock import patch

from analysis.study_bundle import document
from analysis.warmup_statistics import sha
from recovery.utc_suffix_plan import DRY_RUN, PLAN, WAL, prepare


class UtcSuffixPlanTests(unittest.TestCase):
    def test_actual_plan_replays_frozen_slots_and_server_admission(self) -> None:
        with self.assertRaisesRegex(ValueError, "Candidate functional/archive audit differs"):
            prepare()
        plan = document(PLAN.read_bytes())
        self.assertEqual(list(range(8, 21)), [row['ordinal'] for row in plan['slots']])
        self.assertEqual(7, len(set(plan['prior_job_uids'])))
        dry = document(DRY_RUN.read_bytes())
        self.assertEqual(dry['plan_sha256'], sha(PLAN))
        self.assertEqual([(row['ordinal'], row[key]['kind'].lower(), row[key]['metadata']['name'])
                          for row in plan['slots'] for key in ('config_map', 'job')],
                         [(obj['ordinal'], obj['kind'], obj['name']) for obj in dry['objects']])

    def test_changed_original_journal_stops_plan_preparation(self) -> None:
        def altered(path):
            return '0' * 64 if path == WAL else sha(path)

        with patch('recovery.utc_suffix_plan.sha', side_effect=altered):
            with self.assertRaisesRegex(ValueError, 'Historical WAL or fault differs'):
                prepare()
