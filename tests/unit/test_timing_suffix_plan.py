from __future__ import annotations

import copy
import unittest

from analysis.study_bundle import load_slots
from recovery.timing_suffix_plan import BUNDLE, PLAN, prepare, same_job_except_image


class TimingSuffixTests(unittest.TestCase):
    def test_actual_plan_preserves_global_order_and_excludes_retained_failure(self) -> None:
        from analysis.study_bundle import document
        with self.assertRaisesRegex(ValueError, "Candidate source or actual runner runtime differs"):
            prepare()
        plan = document(PLAN.read_bytes())
        self.assertEqual('PREPARED_NOT_EXECUTION_READY', plan['status'])
        self.assertEqual(6, plan['excluded_ordinal'])
        self.assertEqual(list(range(7, 21)), [row['ordinal'] for row in plan['slots']])
        self.assertEqual(len(set(plan['prior_job_uids'])), 6)
        original = load_slots(BUNDLE)[6]
        first = plan['slots'][0]
        self.assertEqual(original.config_map, first['config_map'])
        self.assertTrue(same_job_except_image(original.job, first['job'], plan['runner_image']))
        corrupted = copy.deepcopy(first['job'])
        corrupted['spec']['backoffLimit'] = 1
        self.assertFalse(same_job_except_image(original.job, corrupted, plan['runner_image']))
