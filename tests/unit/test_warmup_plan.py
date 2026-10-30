"""Offline real policy/config contracts, never fabricated JVM measurements."""
import copy
import hashlib
import json
import sys
import unittest
import zipfile
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
from prepare_warmup_plan import configuration, prepare, read_schedule
from jvm_optimizer.configuration import DirectRunConfiguration, load_configuration, parse_configuration
from test_online import scratch_directory

SCHEDULE = ROOT / 'docs/evidence/phase-7-warmup-schedule-v2.json'
PROTOCOL = ROOT / 'docs/warmup-repeat-protocol.md'
SOURCE = ROOT / 'infra/optimizer/pilot-allocation-1.json'


class WarmupPlanTests(unittest.TestCase):
    def test_all_real_policy_variants_match_slots(self):
        base = load_configuration(SOURCE)
        self.assertIsInstance(base, DirectRunConfiguration)
        for run in read_schedule(SCHEDULE.read_bytes()):
            config = configuration(base, run)
            self.assertEqual(run.warmup_s, config.execution.traffic.warmup_s)
            self.assertEqual(run.traffic_seed, config.execution.traffic.runner.seed)
            self.assertEqual(run.traffic_seed, config.strategy.seed)
            self.assertEqual(run.traffic_seed, config.execution.online.seed)
            self.assertEqual(run.arrival_rps, config.execution.traffic.stages[0].start_rps)
            self.assertEqual(1, config.strategy.total_trials)

    def test_schedule_changes_cannot_silently_reorder_or_relabel(self):
        original = json.loads(SCHEDULE.read_bytes())
        for mutation in ('order', 'seed', 'warmup', 'duplicate'):
            data = copy.deepcopy(original)
            if mutation == 'order':
                data['runs'][0], data['runs'][1] = data['runs'][1], data['runs'][0]
                data['runs'][0]['ordinal'], data['runs'][1]['ordinal'] = 1, 2
            elif mutation == 'duplicate':
                data['runs'][1] = data['runs'][0]
            else:
                data['runs'][0]['traffic_seed' if mutation == 'seed' else 'warmup_s'] += 1
            with self.subTest(mutation=mutation), self.assertRaises(AssertionError):
                read_schedule(json.dumps(data).encode())

    def test_weakened_slo_and_unscheduled_run_rejected(self):
        base = load_configuration(SOURCE)
        run = read_schedule(SCHEDULE.read_bytes())[0]
        with self.assertRaises(AssertionError):
            configuration(base, replace(run, warmup_s=90))
        content = json.loads(base.canonical_bytes)
        content['execution']['slo']['min_completion_fraction'] = .9
        with self.assertRaisesRegex(AssertionError, 'Do not weaken'):
            configuration(parse_configuration(json.dumps(content).encode()), run)

    def test_archive_roundtrip_all_hashes_and_jobs_no_overwrite(self):
        with scratch_directory() as temporary:
            output = Path(temporary) / 'plan.zip'
            result = prepare(SOURCE, SCHEDULE, PROTOCOL, output)
            self.assertEqual(30, len(result['runs']))
            with zipfile.ZipFile(output) as z:
                self.assertEqual(63, len(z.namelist()))
                index = json.loads(z.read('index.json'))
                for name, expected in index['files_sha256'].items():
                    self.assertEqual(expected, hashlib.sha256(z.read(name)).hexdigest())
                for row in index['runs']:
                    config = parse_configuration(z.read(row['config_file']))
                    self.assertEqual(row['canonical_config_sha256'], hashlib.sha256(config.canonical_bytes).hexdigest())
                    job = next(item for item in json.loads(z.read(row['job_file']))['items'] if item['kind'] == 'Job')
                    self.assertEqual(0, job['spec']['backoffLimit'])
                    self.assertEqual(row['session'], job['metadata']['labels']['jvm-opt/session'])
                    self.assertIn('/data/' + row['session'], job['spec']['template']['spec']['containers'][0]['args'])
            with self.assertRaises(FileExistsError):
                prepare(SOURCE, SCHEDULE, PROTOCOL, output)
