"""Validate the finite design and real production configuration/manifest parsing."""
import hashlib
import json
import sys
import unittest
import zipfile
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from analysis.prepare_cpu_followup import ARRIVAL_RPS, MEASUREMENT_S, configuration, prepare, schedule
from jvm_optimizer.configuration import load_configuration, parse_configuration, DirectRunConfiguration
from jvm_optimizer.objective import SLO
from test_online import scratch_directory


def base_policy():
    base = load_configuration(ROOT / 'infra/optimizer/pilot-allocation-1.json')
    if not isinstance(base, DirectRunConfiguration):
        raise TypeError('Expected DirectRunConfiguration')
    return base


class CpuFollowupPlanTests(unittest.TestCase):
    def test_balanced_blocks_seeds_and_no_replica_pseudoreplication(self):
        runs = schedule()
        self.assertEqual(20, len(runs))
        self.assertEqual(20, len({r.session for r in runs}))
        self.assertEqual(list(range(1, 21)), [r.ordinal for r in runs])
        for block in range(1, 6):
            members = [r for r in runs if r.block == block]
            self.assertEqual({(w, c) for w in (160, 640) for c in (1000, 2000)}, {(r.warmup_s, r.cpu_limit_m) for r in members})
            self.assertEqual({3000 + block}, {r.traffic_seed for r in members})
        self.assertEqual(10400, sum(r.warmup_s + MEASUREMENT_S for r in runs))
        self.assertEqual(4160000, sum((r.warmup_s + MEASUREMENT_S) * ARRIVAL_RPS for r in runs))

    def test_seed_is_deterministic_and_invalid_values_rejected(self):
        self.assertEqual(schedule(), schedule())
        self.assertNotEqual(schedule(), schedule(79033))
        for seed in (True, -1, 2**32, 1.5):
            with self.subTest(seed=seed), self.assertRaises(ValueError):
                schedule(seed)

    def test_all_twenty_policies_use_real_parser_and_preserve_contract(self):
        base = base_policy()
        before = base.canonical_bytes
        for run in schedule():
            policy = configuration(base, run)
            raw = json.loads(policy.canonical_bytes)
            e = raw['execution']
            self.assertEqual(SLO(), policy.execution.slo)
            self.assertEqual(run.cpu_limit_m, e['controller']['baseline']['cpu_limit_m'])
            self.assertEqual(2000, e['space']['axes'][3]['high'])
            self.assertEqual(1000, e['controller']['change_limits']['max_delta'][3])
            self.assertEqual(run.warmup_s, e['traffic']['warmup_s'])
            self.assertEqual(120, e['traffic']['stages'][0]['duration_s'])
            self.assertEqual(2000000, e['traffic']['stages'][0]['cpu_iterations'])
            self.assertEqual(0, e['traffic']['stages'][0]['allocation_kib'])
            self.assertEqual(run.traffic_seed, e['traffic']['runner']['seed'])
            self.assertEqual(1, raw['strategy']['total_trials'])
        self.assertEqual(before, base.canonical_bytes)

    def test_altered_or_boolean_schedule_fields_fail_closed(self):
        base, first = base_policy(), schedule()[0]
        for changed in (replace(first, ordinal=True), replace(first, warmup_s=320),
                        replace(first, cpu_limit_m=1500), replace(first, traffic_seed=999),
                        replace(first, session='unscheduled-session')):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                configuration(base, changed)

    def test_weakened_slo_and_changed_runner_rejected(self):
        for damage in ('slo', 'runner', 'axis'):
            raw = json.loads(base_policy().canonical_bytes)
            if damage == 'slo':
                raw['execution']['slo']['latency_p95_ms'] = 201
            elif damage == 'runner':
                raw['execution']['traffic']['runner']['concurrency'] = 64
            else:
                raw['execution']['space']['axes'][3]['high'] = 1600
            changed = parse_configuration(json.dumps(raw).encode())
            self.assertIsInstance(changed, DirectRunConfiguration)
            with self.subTest(damage=damage), self.assertRaises(ValueError):
                configuration(changed, schedule()[0])

    def test_exclusive_bundle_and_source_hashes_and_job_no_retry(self):
        with scratch_directory() as directory:
            path = Path(directory) / 'prepared.zip'
            proof = prepare(path)
            self.assertEqual(20, proof['configurations'])
            self.assertEqual('PREPARED_NOT_EXECUTION_READY', proof['status'])
            with zipfile.ZipFile(path) as archive:
                self.assertEqual(44, len(archive.namelist()))
                index = json.loads(archive.read('index.json'))
                for name, digest in index['files_sha256'].items():
                    self.assertEqual(digest, hashlib.sha256(archive.read(name)).hexdigest())
                plan = json.loads(archive.read('schedule.json'))
                self.assertEqual(4160000, plan['scheduled_arrivals'])
                for run in index['runs']:
                    parsed = parse_configuration(archive.read(run['config_file']))
                    self.assertIsInstance(parsed, DirectRunConfiguration)
                    self.assertGreaterEqual(parsed.execution.traffic.runner.max_requests,
                                            (run['warmup_s'] + MEASUREMENT_S) * ARRIVAL_RPS)
                    manifest = json.loads(archive.read(run['job_file']))
                    job = next(o for o in manifest['items'] if o['kind'] == 'Job')
                    self.assertEqual(0, job['spec']['backoffLimit'])
                    self.assertGreaterEqual(job['spec']['activeDeadlineSeconds'], run['warmup_s'] + MEASUREMENT_S + 240)
                    self.assertEqual('Never', job['spec']['template']['spec']['restartPolicy'])
            with self.assertRaises(ValueError):
                prepare(path)


if __name__ == '__main__':
    unittest.main()
