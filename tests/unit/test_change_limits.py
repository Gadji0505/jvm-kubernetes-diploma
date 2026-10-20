from __future__ import annotations

import random
import sys
import unittest
from dataclasses import replace
from itertools import product
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src/optimizer-engine'))
from jvm_optimizer.domain import Axis, ChangeLimits, Configuration, SearchSpace
from test_domain import CONFIG


class ChangeLimitsTests(unittest.TestCase):
    def test_frozen_axes_roundtrip_with_no_division_by_zero(self):
        global_space = SearchSpace()
        region = ChangeLimits((0, 0, 0, 0, 0, 0)).region(global_space, CONFIG)
        self.assertEqual((0.0,) * 6, region.encode(CONFIG))
        self.assertEqual(CONFIG, region.decode([0.9] * 6))
        self.assertEqual((CONFIG,), region.configurations(1))
        self.assertEqual(1, region.lattice_size)
        self.assertNotEqual(global_space.encode(CONFIG), region.encode(CONFIG))

    def test_floor_ceil_respect_aligned_and_frozen_boundaries(self):
        axis = Axis(100, 300, 50)
        self.assertEqual(150, axis.floor(174))
        self.assertEqual(200, axis.ceil(174))
        self.assertEqual(100, axis.ceil(-10))
        self.assertEqual(300, axis.floor(999))
        with self.assertRaises(ValueError):
            axis.floor(99)
        with self.assertRaises(ValueError):
            axis.ceil(301)
        self.assertEqual(256, Axis(256, 256, 64).ceil(255))
        self.assertFalse(Axis(1, 1, 1).contains(True))

    def test_discrete_enumeration_matches_an_independent_coupling_oracle(self):
        space = SearchSpace((Axis(64, 128, 64), Axis(128, 256, 64), Axis(100, 300, 100),
            Axis(100, 300, 100), Axis(256, 384, 64), Axis(256, 512, 64)), native_reserve_mib=64)
        grids = [range(a.low, a.high + 1, a.step) for a in space.axes]
        expected = {tuple(v) for v in product(*grids)
            if v[0] <= v[1] and v[2] <= v[3] and v[4] <= v[5] and v[1] + 64 <= v[5]}
        self.assertEqual(expected, {c.values() for c in space.configurations(1000)})
        with self.assertRaises(ValueError):
            space.configurations(100)

    def test_regions_contain_exactly_the_feasible_points_inside_each_step_box(self):
        space = SearchSpace((Axis(64, 128, 64), Axis(128, 256, 64), Axis(100, 300, 100),
            Axis(100, 300, 100), Axis(256, 384, 64), Axis(256, 512, 64)), native_reserve_mib=64)
        configs = space.configurations(1000)
        rng = random.Random(372)
        for current in rng.sample(configs, 30):
            for deltas in ((0, 0, 0, 0, 0, 0), (31, 65, 49, 111, 33, 76), (64, 128, 100, 100, 64, 128)):
                with self.subTest(current=current, deltas=deltas):
                    limits = ChangeLimits(deltas)
                    region = limits.region(space, current)
                    expected = {c for c in configs if all(abs(a - b) <= d for a, b, d in zip(c.values(), current.values(), deltas))}
                    self.assertEqual(expected, set(region.configurations(1000)))
                    region.validate(current)
                    space.validate_region(region)

    def test_step_box_repairs_only_impossible_coupled_lower_endpoints(self):
        current = Configuration(512, 512, 1000, 1000, 1024, 1024)
        region = ChangeLimits((0, 256, 0, 500, 0, 512)).region(SearchSpace(), current)
        self.assertGreaterEqual(region.axes[1].low, 512)
        self.assertGreaterEqual(region.axes[3].low, 1000)
        self.assertGreaterEqual(region.axes[5].low, 1024)
        region.validate(current)

    def test_invalid_caps_regions_and_outside_candidate_are_rejected(self):
        for deltas in ((1, 2), (0, 0, 0, 0, 0, -1), (0, 0, 0, 0, 0, True)):
            with self.assertRaises(ValueError):
                ChangeLimits(deltas)
        space = SearchSpace()
        with self.assertRaises(ValueError):
            ChangeLimits().region(space, replace(CONFIG, cpu_request_m=501))
        with self.assertRaises(ValueError):
            ChangeLimits((0,) * 6).validate_change(space, CONFIG, replace(CONFIG, cpu_request_m=550))
        for region in (SearchSpace(native_reserve_mib=256), replace(space, axes=(Axis(65, 129, 64),) + space.axes[1:])):
            with self.assertRaises(ValueError):
                space.validate_region(region)
