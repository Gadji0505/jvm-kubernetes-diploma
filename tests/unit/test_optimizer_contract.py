from __future__ import annotations

import sys
import unittest
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src/optimizer-engine'))
from jvm_optimizer.online import OnlineOptimizer
from jvm_optimizer.optimizer import TrialOptimizer
from test_online import CONTEXT, OPTIONS, scratch_directory


class OptimizerContractTests(unittest.TestCase):
    def test_detached_legacy_binding_cannot_mutate_concrete_bo_policy(self) -> None:
        with scratch_directory() as directory:
            path = Path(directory) / 'model'
            with OnlineOptimizer(path, options=OPTIONS) as model:
                contract: TrialOptimizer = model
                header = path.read_bytes()
                descriptor = contract.binding_options
                self.assertEqual({'online_options': asdict(OPTIONS), 'gp': asdict(model.gp_parameters)}, descriptor)
                descriptor['online_options']['seed'] = 999
                descriptor['online_options']['search']['budget'] = 999
                descriptor['gp'].clear()
                descriptor['deployment_uid'] = 'foreign'
                self.assertEqual(header, path.read_bytes())
                self.assertEqual(OPTIONS, model.options)
                self.assertNotIn('deployment_uid', contract.binding_options)
                actual = contract.ask(CONTEXT)
            with OnlineOptimizer(Path(directory) / 'reference', options=OPTIONS) as reference:
                self.assertEqual(reference.ask(CONTEXT), actual)
            with OnlineOptimizer(path, options=OPTIONS) as recovered:
                self.assertEqual(actual, recovered.pending)


if __name__ == '__main__':
    unittest.main()
