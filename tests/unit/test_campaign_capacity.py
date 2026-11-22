from __future__ import annotations

import unittest

from research.campaign_capacity import CAMPAIGN_AUDIT_METADATA, GUEST_RESERVE, HOST_RESERVE, margin, retention


class CampaignCapacityTests(unittest.TestCase):
    def test_compact_peak_retains_archives_from_all_predecessors(self) -> None:
        raw, archives = [200, 10, 40], [20, 4, 100]
        result = retention(raw, archives)
        self.assertEqual(margin(660 + 3 * CAMPAIGN_AUDIT_METADATA) + HOST_RESERVE,
                         result['archive_only_host_bytes'])
        self.assertEqual(margin(4 * 250 + 3 * 124 + 3 * CAMPAIGN_AUDIT_METADATA) + HOST_RESERVE,
                         result['retained_host_bytes'])
        self.assertEqual(margin(200) + GUEST_RESERVE, result['archive_only_guest_bytes'])
        self.assertEqual(margin(250) + GUEST_RESERVE, result['retained_guest_bytes'])

    def test_margin_rounds_up_and_rejects_empty_layout(self) -> None:
        self.assertEqual(2, margin(1))
        self.assertEqual(5, margin(4))
        with self.assertRaises(ValueError):
            retention([], [])
